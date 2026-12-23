"""Patches laid over the station's files: kept on the data partition, applied at boot."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive, default_host_agent

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"


class Station:
    """A folder standing in for the read-only root, with what survives a reboot beside it."""

    def __init__(self, folder: Path, agent: Path) -> None:
        self.agent = agent
        self.root = folder / "root"
        self.store = folder / "data/overlay"
        self.run_dir = folder / "volatile/overlay"
        self.gui = self.root / "gui"
        # The display script's pages: the only files a patch may add.
        self.pages = folder / "data/agent/qml"
        (self.gui / "icons").mkdir(parents=True)
        self.hook = self.root / "hook.sh"
        self.hook.write_text("stock\n")
        self.hook.chmod(0o775)
        for name in ("Home.qml", "Old.qml", "icons/a.png"):
            (self.gui / name).write_text(f"stock {name}\n")
        self.env = {**os.environ, "C300X_OVERLAY_EMULATE": "1", "C300X_OVERLAY_RUN": str(self.run_dir),
                    "C300X_OVERLAY_STORE": str(self.store), "C300X_AGENT_DIR": str(folder / "data/agent")}

    def overlay(self, *args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(self.agent), "--overlay", *map(str, args)], env=self.env,
                              capture_output=True, text=True, timeout=30, check=False)

    def ok(self, *args: object) -> str:
        result = self.overlay(*args)
        assert result.returncode == 0, result.stderr
        return result.stdout

    def put(self, target: Path, text: str) -> subprocess.CompletedProcess[str]:
        source = self.root.parent / "source"
        source.write_text(text)
        return self.overlay("put", target, source)

    def put_tree(self, files: dict[str, str], *, ours: bool = True) -> subprocess.CompletedProcess[str]:
        """ours: every file is also one of the agent's pages, as the display script copies them."""
        source = self.root.parent / "patch"
        shutil.rmtree(source, ignore_errors=True)
        for name, text in files.items():
            for folder in (source, self.pages) if ours else (source,):
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_text(text)
        source.mkdir(exist_ok=True)
        return self.overlay("put-tree", self.gui, source)

    def kept(self) -> bytes:
        return b"".join(path.read_bytes() for path in self.store.glob("*.overlay"))

    def status(self) -> dict[str, object]:
        return json.loads(self.ok("status"))

    def reboot(self) -> subprocess.CompletedProcess[str]:
        """The mounts and the tmpfs are gone, the start script's step runs again."""
        self.power_off()
        return self.overlay("boot")

    def power_off(self) -> None:
        for target in (self.hook, self.gui):
            original = Path(self.ok("stock", target).strip())
            if original != target:
                shutil.rmtree(target) if target.is_dir() else target.unlink()
                original.rename(target)
        shutil.rmtree(self.run_dir, ignore_errors=True)


@pytest.fixture
def station(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Station:
    return Station(tmp_path, default_host_agent(tmp_path_factory))


def test_a_patched_file_keeps_its_mode_and_shows_the_original(station: Station) -> None:
    assert station.put(station.hook, "patched\n").returncode == 0
    assert station.hook.read_text() == "patched\n"
    assert station.hook.stat().st_mode & 0o777 == 0o775
    assert Path(station.ok("stock", station.hook).strip()).read_text() == "stock\n"
    assert station.status() == {"ok": True, "kept": 1, "active": 1, "held": False}
    assert station.put(station.hook, "patched again\n").returncode == 0
    assert Path(station.ok("stock", station.hook).strip()).read_text() == "stock\n"


@pytest.mark.parametrize("back", ["drop", "original content"])
def test_taking_a_patch_off_brings_the_original_back(station: Station, back: str) -> None:
    station.put(station.hook, "patched\n")
    result = station.overlay("drop", station.hook) if back == "drop" else station.put(station.hook, "stock\n")
    assert result.returncode == 0, result.stderr
    assert station.hook.read_text() == "stock\n"
    assert station.status()["kept"] == 0
    station.ok("drop", station.hook)


def test_drop_removes_a_dangling_store_link(station: Station) -> None:
    assert station.put(station.hook, "patched\n").returncode == 0
    saved, = station.store.glob("*.overlay")
    saved.unlink()
    saved.symlink_to("missing")
    station.ok("drop", station.hook)
    assert not saved.is_symlink()
    assert station.hook.read_text() == "stock\n"


def test_tree_preserves_nested_directory_modes(station: Station) -> None:
    station.gui.chmod(0o751)
    (station.gui / "icons").chmod(0o750)
    assert station.put_tree({"Home.qml": "patched\n"}).returncode == 0
    assert station.gui.stat().st_mode & 0o777 == 0o751
    assert (station.gui / "icons").stat().st_mode & 0o777 == 0o750


def test_the_boot_step_lays_every_patch_over_again(station: Station) -> None:
    station.put(station.hook, "patched\n")
    assert station.put_tree({"Home.qml": "new home\n", "pages/Added.qml": "added\n"}).returncode == 0
    station.power_off()
    assert station.hook.read_text() == "stock\n"
    assert (station.gui / "Home.qml").read_text() == "stock Home.qml\n" and not (station.gui / "pages").exists()

    assert station.reboot().returncode == 0
    assert station.hook.read_text() == "patched\n"
    assert (station.gui / "Home.qml").read_text() == "new home\n"
    assert (station.gui / "pages/Added.qml").read_text() == "added\n"
    assert (station.gui / "icons/a.png").read_text() == "stock icons/a.png\n"


def test_the_patch_of_a_folder_is_exactly_what_was_given(station: Station) -> None:
    """The next one replaces it as a whole; a file equal to the original is no patch."""
    (station.gui / "Home.qml").chmod(0o640)
    station.put_tree({"Home.qml": "new home\n", "Added.qml": "added\n"})
    assert (station.gui / "Home.qml").stat().st_mode & 0o777 == 0o640
    assert (station.gui / "Added.qml").stat().st_mode & 0o777 == 0o644
    station.put_tree({"Old.qml": "new old\n", "Home.qml": "stock Home.qml\n"})
    assert sorted(path.name for path in station.gui.iterdir()) == ["Home.qml", "Old.qml", "icons"]
    assert (station.gui / "Home.qml").read_text() == "stock Home.qml\n"
    assert (station.gui / "Old.qml").read_text() == "new old\n"
    assert station.put_tree({"Old.qml": "stock Old.qml\n"}).returncode == 0
    assert station.status() == {"ok": True, "kept": 0, "active": 0, "held": False}
    assert (station.gui / "Old.qml").read_text() == "stock Old.qml\n"


def test_a_folder_patch_keeps_only_its_changes_in_ram(station: Station) -> None:
    """The files it leaves as they are stay the originals, reached by a link the
    RAM count passes over; the real mounts are tests/test_overlay_real_mounts.py."""
    (station.gui / "Big.qml").write_bytes(b"x" * 65536)
    assert station.put_tree({"Home.qml": "new home\n"}).returncode == 0
    original = Path(station.ok("stock", station.gui).strip())
    for name in ("Old.qml", "icons/a.png", "Big.qml"):
        link = station.gui / name
        assert link.is_symlink() and Path(os.readlink(link)) == original / name
        assert link.read_bytes() == (original / name).read_bytes()
    assert not (station.gui / "Home.qml").is_symlink() and not (station.gui / "icons").is_symlink()
    assert (station.gui / "Home.qml").read_text() == "new home\n"
    # A changed file takes the place of its link; the original stays as it was.
    assert station.put_tree({"Old.qml": "new old\n"}).returncode == 0
    assert (original / "Old.qml").read_text() == "stock Old.qml\n"
    assert station.reboot().returncode == 0
    assert (station.gui / "Old.qml").read_text() == "new old\n" and (station.gui / "Home.qml").is_symlink()


def test_background_picker_sees_original_files_across_patch_boot_and_removal(station: Station) -> None:
    folder = station.gui / "images/background"
    folder.mkdir(parents=True)
    names = {"home.jpg", "rain.png"}
    for name in names:
        (folder / name).write_text(name)

    def check() -> None:
        original = Path(station.ok("stock", station.gui).strip()) / "images/background"
        assert {f.name for f in os.scandir(folder) if f.is_file(follow_symlinks=False)} == names
        for name in names:
            assert (folder / name).samefile(original / name)
            assert (folder / name).read_text() == name

    assert station.put_tree({"Home.qml": "patched"}).returncode == 0
    check()
    assert station.put_tree({"Home.qml": "updated"}).returncode == 0
    check()
    assert station.reboot().returncode == 0
    check()
    station.ok("drop", station.gui)
    assert not folder.is_symlink()
    check()


def test_the_ram_count_passes_over_the_links_to_originals(tmp_path: Path) -> None:
    """Emulated, the folder lies where the original was; this is the folder in RAM as mounted."""
    live = tmp_path / "run/live/gui"
    (live / "icons").mkdir(parents=True)
    (tmp_path / "original.qml").write_bytes(b"x" * 65536)
    (live / "Big.qml").symlink_to(tmp_path / "original.qml")
    (live / "icons/a.png").symlink_to(tmp_path / "original.qml")
    (live / "Home.qml").write_bytes(b"y" * 100)
    source = tmp_path / "ram.c"
    source.write_text('#include <stdio.h>\n#include "overlay_mount.h"\n'
                      'int main(void) { printf("%lld\\n", c300x_overlay_ram_bytes()); return 0; }\n')
    program = tmp_path / "ram"
    subprocess.run(["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Werror", f"-I{NATIVE / 'src'}", str(source),
                    str(agent_archive()), "-pthread", "-ldl", "-o", str(program)], check=True, timeout=60)
    ram = int(subprocess.run([str(program)], env={**os.environ, "C300X_OVERLAY_RUN": str(tmp_path / "run")},
                             capture_output=True, text=True, timeout=10, check=True).stdout)
    assert ram == (live / "Home.qml").stat().st_blocks * 512


def test_a_folder_patch_that_cannot_be_read_changes_nothing(station: Station) -> None:
    station.put_tree({"Home.qml": "new home\n"})
    (station.root.parent / "patch/link.qml").symlink_to("Home.qml")
    (station.root.parent / "patch/Home.qml").write_text("other\n")
    result = station.overlay("put-tree", station.gui, station.root.parent / "patch")
    assert result.returncode == 1 and "overlay_read_failed" in result.stderr
    assert (station.gui / "Home.qml").read_text() == "new home\n"


def test_a_patch_for_another_original_stays_off(station: Station) -> None:
    station.put(station.hook, "patched\n")
    station.put_tree({"Home.qml": "new home\n"})
    station.power_off()
    station.hook.write_text("another firmware\n")
    result = station.reboot()
    assert result.returncode == 1 and "another original" in result.stderr
    assert station.hook.read_text() == "another firmware\n"
    # The other patch is not held back by it.
    assert (station.gui / "Home.qml").read_text() == "new home\n"


def test_a_damaged_patch_stays_off(station: Station) -> None:
    station.put(station.hook, "patched\n")
    station.power_off()
    kept = next(station.store.glob("*.overlay"))
    kept.write_bytes(kept.read_bytes().replace(b"patched", b"pAtched"))
    result = station.reboot()
    assert result.returncode == 1 and "damaged" in result.stderr
    assert station.hook.read_text() == "stock\n"
    # Taking it off needs nothing from the damaged file.
    station.ok("drop", station.hook)
    assert station.status()["kept"] == 0


def test_three_boots_that_never_get_ready_keep_the_patches_off(station: Station) -> None:
    station.put(station.hook, "patched\n")
    for _ in range(3):
        assert station.reboot().returncode == 0
        assert station.hook.read_text() == "patched\n"
        # The agent starting again is not another boot of the station.
        assert station.overlay("boot").returncode == 0
    for _ in range(2):
        assert station.reboot().returncode == 1
        assert station.hook.read_text() == "stock\n"
        assert station.status() == {"ok": True, "kept": 1, "active": 0, "held": True}
    refused = station.put(station.hook, "other\n")
    assert refused.returncode == 1 and "overlay_held" in refused.stderr
    assert station.put_tree({"Home.qml": "new home\n"}).returncode == 1

    # Lifted for the next start only: the running station stays as it is.
    station.ok("release")
    assert station.hook.read_text() == "stock\n"
    assert station.status()["held"] is False
    assert station.reboot().returncode == 0
    assert station.hook.read_text() == "patched\n"


# Logs each rename and each sync of a directory of the program it is loaded into.
FILE_LOG = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

static void note(const char *what, const char *a, const char *b)
{
    FILE *log = fopen(getenv("C300X_TEST_FILE_LOG"), "ae");
    if (log != NULL) {
        fprintf(log, "%s %s %s\n", what, a, b);
        fclose(log);
    }
}

int rename(const char *from, const char *to)
{
    int (*real)(const char *, const char *) = (int (*)(const char *, const char *))dlsym(RTLD_NEXT, "rename");
    int result = real(from, to);
    if (result == 0) note("rename", from, to);
    return result;
}

int fsync(int fd)
{
    int (*real)(int) = (int (*)(int))dlsym(RTLD_NEXT, "fsync");
    char link[64], dir[PATH_MAX];
    struct stat info;
    ssize_t len;
    snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
    if (fstat(fd, &info) == 0 && S_ISDIR(info.st_mode) && (len = readlink(link, dir, sizeof(dir) - 1)) > 0) {
        dir[len] = '\0';
        note("dirsync", dir, "");
    }
    return real(fd);
}
"""


def test_the_boot_count_is_replaced_whole_and_its_directory_synced(station: Station, tmp_path: Path) -> None:
    source = tmp_path / "file_log.c"
    source.write_text(FILE_LOG)
    library = tmp_path / "file_log.so"
    subprocess.run(["cc", "-shared", "-fPIC", str(source), "-o", str(library), "-ldl"], check=True, timeout=60)
    station.put(station.hook, "patched\n")
    station.power_off()
    log = tmp_path / "file.log"
    station.env.update(LD_PRELOAD=str(library), C300X_TEST_FILE_LOG=str(log))
    assert station.overlay("boot").returncode == 0
    store = station.store.resolve()
    lines = log.read_text().splitlines()
    # A power loss leaves the old count or the new one, never an empty file.
    count = f"rename {store}/boot-attempts.tmp {store}/boot-attempts"
    assert count in lines
    assert f"dirsync {store} " in lines[lines.index(count) + 1:]
    assert (station.store / "boot-attempts").read_text() == "1\n"


def test_a_failed_store_leaves_the_patch_that_was_there(station: Station) -> None:
    station.put(station.hook, "patched\n")
    kept = next(station.store.glob("*.overlay"))
    (station.store / f"{kept.name}.new.tmp").mkdir()
    assert station.put(station.hook, "other\n").returncode == 1
    assert station.hook.read_text() == "patched\n"
    assert station.reboot().returncode == 0
    assert station.hook.read_text() == "patched\n"


def test_the_count_is_cleared_once_one_display_program_has_run_long_enough(tmp_path: Path) -> None:
    source = tmp_path / "watch.c"
    source.write_text(
        '#include <assert.h>\n#include "overlay_guard.h"\n'
        "int main(void) {\n"
        "    struct c300x_overlay_watch w = {0, 0};\n"
        "    const long long t = C300X_OVERLAY_READY_MS;\n"
        "    assert(!c300x_overlay_watch_step(&w, 0, 0) && !c300x_overlay_watch_step(&w, 0, 2 * t));\n"
        "    assert(!c300x_overlay_watch_step(&w, 7, 2 * t) && !c300x_overlay_watch_step(&w, 7, 3 * t - 1));\n"
        "    /* Started again meanwhile: from the beginning. */\n"
        "    assert(!c300x_overlay_watch_step(&w, 8, 3 * t) && !c300x_overlay_watch_step(&w, 8, 4 * t - 1));\n"
        "    assert(c300x_overlay_watch_step(&w, 8, 4 * t));\n"
        "    return 0;\n}\n"
    )
    program = tmp_path / "watch"
    subprocess.run(["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Werror", f"-I{NATIVE / 'src'}", str(source),
                    str(agent_archive()), "-pthread", "-ldl", "-o", str(program)], check=True, timeout=60)
    subprocess.run([str(program)], check=True, timeout=10)


REAL_MOUNTS = """
set -e
cp -r "$1" /run/station && mount --bind /run/station/root "$1/root"
hook="$1/root/hook.sh"
"$2" --overlay put "$hook" "$1/source"
grep -q patched "$hook"
grep -q stock "$("$2" --overlay stock "$hook")"
exec 3< "$hook"
"$2" --overlay put "$hook" "$1/source2"
grep -q other "$hook"
grep -q patched <&3
"$2" --overlay drop "$hook"
grep -q stock "$hook"
"""


def test_real_mounts(station: Station) -> None:
    """The same with bind mounts, where this machine allows them (CI does)."""
    (station.root.parent / "source").write_text("patched\n")
    (station.root.parent / "source2").write_text("other\n")
    command = ["sudo", "-n", "unshare", "-m", "sh", "-c", "mount -t tmpfs tmpfs /run; " + REAL_MOUNTS, "sh",
               str(station.root.parent), str(station.agent)]
    if subprocess.run(["sudo", "-n", "unshare", "-m", "true"], capture_output=True, check=False).returncode != 0:
        pytest.skip("needs mount rights")
    env = ["env", "C300X_OVERLAY_RUN=/run/overlay", f"C300X_OVERLAY_STORE={station.store}"]
    result = subprocess.run([*command[:2], *env, *command[2:]], capture_output=True, text=True, timeout=60,
                            check=False)
    assert result.returncode == 0, result.stdout + result.stderr


DATA_PARTITION = """
set -e
mkdir /run/data && echo stock > /run/data/tone.wav
echo hidden > "$1/data/tone.wav"
mount --bind /run/data "$1/data"
"$2" --overlay put "$1/data/tone.wav" "$1/source"
grep -q patched "$1/data/tone.wav"
grep -q stock "$("$2" --overlay stock "$1/data/tone.wav")"
"$2" --overlay drop "$1/data/tone.wav"
grep -q stock "$1/data/tone.wav"
"""


def test_real_mounts_read_the_original_on_the_data_partition(station: Station) -> None:
    """The data partition is a mount of its own; under a cover its original file is still read."""
    if subprocess.run(["sudo", "-n", "unshare", "-m", "true"], capture_output=True, check=False).returncode != 0:
        pytest.skip("needs mount rights")
    folder = station.root.parent
    (folder / "source").write_text("patched\n")
    (folder / "data").mkdir()
    env = ["env", "C300X_OVERLAY_RUN=/run/overlay", f"C300X_OVERLAY_STORE={station.store}",
           f"C300X_OVERLAY_DATA={folder / 'data'}"]
    result = subprocess.run(["sudo", "-n", *env, "unshare", "-m", "sh", "-c", "mount -t tmpfs tmpfs /run; "
                             + DATA_PARTITION, "sh", str(folder), str(station.agent)],
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_only_the_changes_to_the_original_are_kept(station: Station) -> None:
    """No line of the station's own file goes to the data partition; the boot builds the patch from it."""
    stock = "".join(f"vendor line {index}\n" for index in range(5000))
    station.hook.write_text(stock)
    patched = stock.replace("vendor line 2500\n", "vendor line 2500\nour line\n")
    assert station.put(station.hook, patched).returncode == 0
    kept = b"".join(path.read_bytes() for path in station.store.glob("*.overlay"))
    assert b"our line" in kept and b"vendor line" not in kept
    assert len(kept) < 1024

    assert station.reboot().returncode == 0
    assert station.hook.read_text() == patched
    assert station.status() == {"ok": True, "kept": 1, "active": 1, "held": False}


def test_a_file_the_station_has_not_is_kept_as_the_agents_own_page(station: Station) -> None:
    """Nothing of it goes to the store: the boot reads it from the agent's folder."""
    page = "".join(f"    our line {index}\n" for index in range(2000))
    assert station.put_tree({"Home.qml": "new home\n", "pages/Added.qml": page}).returncode == 0
    assert b"our line" not in station.kept() and len(station.kept()) < 1024

    assert station.reboot().returncode == 0
    assert (station.gui / "pages/Added.qml").read_text() == page


def test_a_file_that_is_not_the_agents_is_never_kept(station: Station) -> None:
    station.put_tree({"Home.qml": "new home\n"})
    result = station.put_tree({"Home.qml": "other home\n", "Added.qml": "foreign\n"}, ours=False)
    assert result.returncode == 1 and "Added.qml is no file of the agent" in result.stderr
    assert (station.gui / "Home.qml").read_text() == "new home\n" and not (station.gui / "Added.qml").exists()
    assert b"foreign" not in station.kept()


def test_a_page_the_agent_has_changed_since_stays_off_with_its_folder(station: Station) -> None:
    station.put_tree({"Home.qml": "new home\n", "Added.qml": "added\n"})
    (station.pages / "Added.qml").write_text("added, next version\n")
    result = station.reboot()
    assert result.returncode == 1 and "stays off" in result.stderr
    assert (station.gui / "Home.qml").read_text() == "stock Home.qml\n" and not (station.gui / "Added.qml").exists()


def test_a_change_no_smaller_than_the_file_keeps_no_original_line(station: Station) -> None:
    station.hook.write_text("vendor a\nvendor b\n")
    assert station.put(station.hook, "vendor a\nours\n").returncode == 0
    assert b"vendor" not in station.kept()
    assert station.reboot().returncode == 0
    assert station.hook.read_text() == "vendor a\nours\n"

"""The patches a 3.7.0 agent wrote to the root file system move into the overlay once."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import NATIVE, agent_archive, custom_host_agent
from overlay_lab import kept, overlay_env, power_off, snapshot

RULES = "#!/bin/sh\niptables -P INPUT DROP\n"
BLOCK = "# c300x-native-agent firewall begin\niptables -A INPUT -j ACCEPT\n# c300x-native-agent firewall end\n"
STACK = ("<enable_speex>1</enable_speex>\n"
         "<crop><left>16</left><top>48</top><width>688</width><height>480</height></crop>\n")
CROPPED = ("<enable_speex>1</enable_speex>\n"
           "<crop><left>8</left><top>0</top><width>704</width><height>576</height></crop>\n")
CAMERA = ("[Answering Machine]\nBitrateRtpH=500\nFpsRtpH=15\nWidth=800\nHeight=480\n"
          "BitrateRtpL=400\nFpsRtpL=10\nWidthLow=400\nHeightLow=288\n")
LOW_CHANGED = CAMERA.replace("WidthLow=400", "WidthLow=480")
SPEEX = ("[sound]\nrtp_ptnum=110\nrtp_map=speex/8000/1\n"
         "[audio_codec_0]\nmime=PCMU\nrate=8000\nenabled=0\n"
         "[audio_codec_1]\nmime=speex\nrate=8000\nenabled=1\n")
PCMU = ("[sound]\nrtp_ptnum=0\nrtp_map=PCMU/8000/1\n"
        "[audio_codec_0]\nmime=PCMU\nrate=8000\nenabled=1\n"
        "[audio_codec_1]\nmime=speex\nrate=8000\nenabled=0\n")
# The agent's v3.7.0 hook, never executed.
HOOK = """#!/bin/sh
# c300x-agent audio hook v1
V=12
A=${C300X_AMIXER:-/usr/bin/amixer}
M=${C300X_SOUT_MARK:-/run/c300x-sout-raised}
put() { "$A" -q -c 0 cset "name='ZL0 Sout Gain Volume'" "$1" >/dev/null 2>&1; }
case "$1" in
EN_AUDIO_IP_EU) echo "$V" > "$M.new" && mv -f "$M.new" "$M" && put "$V" || rm -f "$M" "$M.new";;
EN_AUDIO_BEEP|EN_AUDIO_PASSTHR|EN_AUDIO_PASSTHR_INT|EN_AUDIO_IP|EN_AUDIO_RINGING|EN_AUDIO_RINGING_LOC|EN_AUDIO_PLAY_LOC|EN_AUDIO_PLAY_LOC_SCS|EN_AUDIO_REC_SCS|EN_AUDIO_REC_MIC) rm -f "$M";;
*) [ ! -e "$M" ] || put 11; rm -f "$M";;
esac
exit 1
"""
PATCHED = {"stack.xml": CROPPED.replace("speex>1", "speex>0"), "camera": CAMERA.replace("500", "700"),
           "linphone.conf": PCMU, "hook.sh": HOOK}


class OldStation:
    """The root as 3.7.0 left it, with the originals it kept on the data partition."""

    def __init__(self, folder: Path) -> None:
        self.root = folder / "root"
        self.backups = folder / "backups"
        self.gui = self.root / "gui"
        self.files = {name: self.root / name for name in ("stack.xml", "camera", "linphone.conf", "hook.sh", "rules")}
        self.env = {
            **os.environ, **overlay_env(folder), "C300X_BACKUP_ROOT": str(self.backups), "C300X_AGENT_DIR": str(folder / "agent"),
            "C300X_AUDIO_STACK_OPEN": str(self.files["stack.xml"]), "C300X_CAMERA_QUALITY_FILE": str(self.files["camera"]),
            "C300X_AUDIO_LINPHONE_CONF": str(self.files["linphone.conf"]), "C300X_AUDIO_STATE_HOOK": str(self.files["hook.sh"]),
            "C300X_IPTABLES": str(self.files["rules"]), "C300X_IPTABLES6": str(self.root / "no-rules6"),
            "C300X_ROUTING_TARGET_DIR": str(self.root / "bin"), "C300X_QML_GUI_DIR": str(self.gui),
            "C300X_DISPLAY_TOUCH_TARGET_DIR": str(self.root / "lib"), "C100X_GUI_DIR": str(self.root / "gui100"),
        }
        original = {
            "stack.xml": STACK, "camera": CAMERA, "linphone.conf": SPEEX, "hook.sh": "hook", "rules": RULES,
            "bin/program": "program", "lib/libQtGuiE.so.4.8.7": "library", "gui/Home.qml": "home", "gui/Other.qml": "other",
            "gui/js/vendor.js": "vendor", "gui100/main.qml": "main", "gui100/Other.qml": "other",
        }
        for name, text in original.items():
            self.write(self.root / name, text)
        (self.files["hook.sh"]).chmod(0o775)
        self.original = snapshot(self.root)
        for name, copy in {"stack.xml": "stack_open.xml", "camera": "bt_answering_machine",
                           "linphone.conf": "linphone.conf", "hook.sh": "Audio_State.sh",
                           "bin/program": "home/bticino/bin/program",
                           "lib/libQtGuiE.so.4.8.7": "usr/lib/libQtGuiE.so.4.8.7",
                           "gui/Home.qml": "gui/skins/default/Home.qml"}.items():
            self.write(self.backups / "original" / copy, original[name])
            self.change(self.root / name, PATCHED.get(name, "patched " + original[name]))
        self.write(self.backups / "c100x-display/main.qml", "main")
        self.change(self.root / "gui100/main.qml", "patched main")
        self.change(self.files["rules"], RULES + BLOCK)
        for name in ("gui/C300XPage.qml", "gui/Alarm.qml", "gui/js/c300x_ha.js", "gui/images/c300x_icon.svg",
                     "gui100/.c100x-12ab/C100XBridge.qml", "gui100/.c100x-12ab/js/key.js"):
            self.write(self.root / name, "added")
        self.write(self.backups / "legacy-mqtt/bridge-mode", "755")
        self.patched = snapshot(self.root)
        self.env["C300X_QML_AGENT_BIN"] = _touch_agent(b"library", b"patched library")
        self.running = {**self.patched, "lib/libQtGuiE.so.4.8.7": self.original["lib/libQtGuiE.so.4.8.7"]}

    @staticmethod
    def write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    @staticmethod
    def change(path: Path, text: str) -> None:
        path.write_text(text)

    def boot(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run([self.env["C300X_QML_AGENT_BIN"], "--overlay", "boot"], env=self.env,
                              capture_output=True, text=True, timeout=30, check=False)

    def flash(self) -> dict[str, tuple[bytes, int]]:
        power_off(self.env, *self.files.values(), self.root / "bin/program", self.root / "lib/libQtGuiE.so.4.8.7", self.gui,
                  self.root / "gui100")
        return snapshot(self.root)


@pytest.fixture
def old(tmp_path: Path) -> OldStation:
    return OldStation(tmp_path)


def test_the_running_state_stays_and_the_root_gets_its_originals(old: OldStation) -> None:
    result = old.boot()
    assert result.returncode == 0 and result.stderr == ""
    assert snapshot(old.root) == old.running
    assert old.flash() == old.original
    assert not (old.gui / "images").exists() and not (old.root / "gui100/.c100x-12ab").exists()
    # Every later boot lays the same state over.
    assert old.boot().returncode == 0
    assert snapshot(old.root) == old.running
    assert [path.name for path in old.backups.iterdir()] == ["legacy-mqtt"]


def test_the_emptied_folder_of_originals_goes_too(old: OldStation) -> None:
    """An empty c300x-device-file-backups stayed behind after the takeover."""
    shutil.rmtree(old.backups / "legacy-mqtt")
    assert old.boot().returncode == 0
    assert not old.backups.exists()
    assert old.flash() == old.original


def test_a_taken_over_patch_keeps_only_its_changes(old: OldStation) -> None:
    """The vendor's lines of a patched page stay on the root only."""
    vendor = "".join(f"vendor line {index}\n" for index in range(3000))
    (old.backups / "original/gui/skins/default/Home.qml").write_text(vendor)
    (old.gui / "Home.qml").write_text(vendor.replace("line 1500\n", "line 1500\nour line\n"))
    result = old.boot()
    assert result.returncode == 0, result.stderr
    saved = b"".join(path.read_bytes() for path in kept(old.backups.parent))
    assert b"our line" in saved and b"vendor line" not in saved
    patched = snapshot(old.root)
    root = old.flash()
    assert root["gui/Home.qml"][0] == vendor.encode()
    assert old.boot().returncode == 0
    assert snapshot(old.root) == patched


def _touch_agent(original: bytes, patched: bytes, mount: Path | None = None) -> str:
    return str(custom_host_agent([
        f'STOCK_HOOK_SHA256="{hashlib.sha256(b"hook").hexdigest()}"',
        f'C300X_DEVICE_PATCH_STOCK_SHA256="{hashlib.sha256(b"replacement bin/program").hexdigest()}"',
        f'C300X_DISPLAY_TOUCH_STOCK_SHA256="{hashlib.sha256(original).hexdigest()}"',
        f'C300X_DISPLAY_TOUCH_PATCHED_SHA256="{hashlib.sha256(patched).hexdigest()}"',
    ], sources=[mount] if mount else [], link=["-Wl,--wrap=statvfs,--wrap=system"] if mount else []))


def test_busy_root_keeps_originals_until_closed(old: OldStation, tmp_path: Path) -> None:
    mount = tmp_path / "mount.c"
    mount.write_text("""
#include <stdlib.h>
#include <string.h>
#include <sys/statvfs.h>
#include <unistd.h>
int __wrap_statvfs(const char *path, struct statvfs *st) {
    (void)path;
    memset(st, 0, sizeof(*st));
    if (access(getenv("C300X_ROOT_LEFT_OPEN_MARK"), F_OK)) st->f_flag = ST_RDONLY;
    return 0;
}
int __wrap_system(const char *cmd) {
    return strstr(cmd, "remount,ro") && getenv("TEST_BUSY") ? 256 : 0;
}
""")
    mark = tmp_path / "left-open"
    old.env.update(C300X_ROOT_LEFT_OPEN_MARK=str(mark), TEST_BUSY="1",
                   C300X_QML_AGENT_BIN=_touch_agent(b"library", b"patched library", mount))
    backups = snapshot(old.backups)
    for _ in range(2):
        result = old.boot()
        assert mark.exists()
        assert snapshot(old.backups) == backups
        assert result.returncode != 0
        assert snapshot(old.root) == old.running
    del old.env["TEST_BUSY"]
    assert old.boot().returncode == 0
    assert not mark.exists()
    assert not (old.backups / "original").exists()
    assert not (old.backups / "c100x-display").exists()
    assert old.flash() == old.original


@pytest.mark.parametrize(("live", "backup"), [
    (b"patched library", b""),
    (b"patched library", b"damaged"),
])
def test_unverified_display_library_is_not_replaced(old: OldStation, live: bytes, backup: bytes) -> None:
    target = old.root / "lib/libQtGuiE.so.4.8.7"
    saved = old.backups / "original/usr/lib/libQtGuiE.so.4.8.7"
    target.write_bytes(live)
    saved.write_bytes(backup)
    result = old.boot()
    assert target.read_bytes() == live
    assert saved.read_bytes() == backup
    assert "was not taken over" in result.stderr


@pytest.mark.parametrize("library", [None, "new library", "library"])
def test_new_system_never_receives_old_originals(old: OldStation, tmp_path: Path, library: str | None) -> None:
    shutil.rmtree(old.root)
    for name in old.original:
        if name.startswith("lib/"):
            if library is not None:
                old.write(old.root / name, library)
        else:
            old.write(old.root / name, "replacement " + name)
    if library != "library":
        old.write(old.root / "bin/program", "unknown program")
    expected = snapshot(old.root)
    for _ in range(2):
        assert old.boot().returncode == 0
        assert not kept(tmp_path)
        assert old.flash() == expected
        assert not (old.backups / "original").exists()
        assert not (old.backups / "c100x-display").exists()
    assert (old.backups / "legacy-mqtt/bridge-mode").read_text() == "755"
    assert any(p.read_bytes() == b"library" for p in old.backups.rglob("libQtGuiE.so.4.8.7"))


@pytest.mark.parametrize(("name", "backup", "saved", "current"), [
    ("linphone.conf", "linphone.conf", "[sound]\nrtp_ptnum=0\nserver=old\n", "[sound]\nrtp_ptnum=0\nserver=new\n"),
    ("linphone.conf", "linphone.conf", SPEEX + "server=old\n", PCMU + "server=new\n"),
    ("linphone.conf", "linphone.conf", SPEEX + "\0old", PCMU),
    ("linphone.conf", "linphone.conf", SPEEX, PCMU + "\0new"),
    ("stack.xml", "stack_open.xml", STACK, PATCHED["stack.xml"] + "<new/>\n"),
    ("stack.xml", "stack_open.xml.camera", STACK, CROPPED + "<new/>\n"),
    ("stack.xml", "stack_open.xml.camera", STACK, CROPPED + "\0new"),
    ("camera", "bt_answering_machine", CAMERA, PATCHED["camera"] + "Other=1\n"),
    ("camera", "bt_answering_machine", CAMERA + "\0old", PATCHED["camera"]),
    ("hook.sh", "Audio_State.sh", "hook", HOOK + "# changed\n"),
    ("hook.sh", "Audio_State.sh", "wrong stub", HOOK),
    ("hook.sh", "Audio_State.sh", "#!/bin/sh\nexit 1\n\0old", HOOK),
    ("camera", "bt_answering_machine", CAMERA, CAMERA.replace("FpsRtpH=15", "FpsRtpH=30")),
    ("camera", "bt_answering_machine", CAMERA, CAMERA.replace("WidthLow=400", "WidthLow=401")),
    ("stack.xml", "stack_open.xml.camera", STACK, CROPPED.replace("<left>8", "<left>9")),
], ids=["server", "codec-and-server", "saved-nul", "live-nul", "stack", "crop", "crop-nul",
        "camera", "camera-nul", "edited-hook", "wrong-stub", "stub-nul", "fps", "width", "offset"])
def test_stale_single_backup_never_changes_flash(old: OldStation, tmp_path: Path, name, backup, saved, current):
    shutil.rmtree(old.root)
    shutil.rmtree(old.backups)
    old.write(old.backups / "original" / backup, saved)
    old.write(old.files[name], current)
    expected = snapshot(old.root)
    for _ in range(2):
        assert old.boot().returncode == 0
        assert snapshot(old.root) == expected
        assert old.flash() == expected
        assert not kept(tmp_path)
        assert not (old.backups / "original").exists()
        retired, = old.backups.glob(f"previous-system-*/{backup}")
        assert retired.read_bytes() == saved.encode()


def test_stale_stack_pair_is_retired_together(old: OldStation):
    codec = old.backups / "original/stack_open.xml"
    camera = old.backups / "original/stack_open.xml.camera"
    codec.write_text("stale")
    camera.write_text(STACK)
    os.utime(codec, (1000, 1000))
    assert old.boot().returncode == 0
    assert old.flash()["stack.xml"] == old.patched["stack.xml"]
    retired, = old.backups.glob("previous-system-*")
    assert (retired / codec.name).read_text() == "stale"
    assert (retired / camera.name).read_text() == STACK


@pytest.mark.parametrize(("name", "backup", "saved", "current"), [
    ("linphone.conf", "linphone.conf", PCMU, SPEEX),
    ("stack.xml", "stack_open.xml", STACK, STACK.replace("speex>1", "speex>0")),
    ("stack.xml", "stack_open.xml.camera", STACK, CROPPED),
    ("camera", "bt_answering_machine", CAMERA, LOW_CHANGED),
    ("camera", "bt_answering_machine", CAMERA, LOW_CHANGED.replace("500", "700")),
    *(("hook.sh", "Audio_State.sh", "#!/bin/sh\nexit 1\n", HOOK.replace("V=12", f"V={v}")) for v in range(12, 16)),
], ids=["speex", "codec", "crop", "low", "both", "gain12", "gain13", "gain14", "gain15"])
def test_verified_single_patch_is_reversible(old: OldStation, name, backup, saved, current):
    shutil.rmtree(old.root)
    shutil.rmtree(old.backups)
    old.write(old.backups / "original" / backup, saved)
    old.write(old.files[name], current)
    assert old.boot().returncode == 0
    assert old.files[name].read_text() == current
    assert old.flash()[name][0] == saved.encode()
    assert not old.backups.exists()


def test_removing_migrated_files_restores_only_verified_originals(old: OldStation) -> None:
    old.files["linphone.conf"].write_text(PCMU + "server=new\n")
    expected = snapshot(old.root)
    assert old.boot().returncode == 0
    for name in PATCHED:
        target = old.files[name]
        assert target.read_bytes() == expected[name][0]
        subprocess.run([old.env["C300X_QML_AGENT_BIN"], "--overlay", "drop", target],
                       env=old.env, check=True, timeout=30)
        assert target.read_bytes() == (expected if name == "linphone.conf" else old.original)[name][0]


def test_display_only_backups_do_not_replace_clean_pages(old: OldStation, tmp_path: Path) -> None:
    shutil.rmtree(old.backups / "original")
    old.write(old.backups / "original/gui/skins/default/Home.qml", "previous")
    shutil.rmtree(old.root)
    old.write(old.gui / "Home.qml", "new")
    old.write(old.root / "gui100/main.qml", "new")
    expected = snapshot(old.root)
    assert old.boot().returncode == 0
    assert not kept(tmp_path)
    assert old.flash() == expected


def test_the_display_library_goes_back_without_a_patch(old: OldStation) -> None:
    """The station's display library is not laid over: no copy of it takes the station's memory."""
    library = bytes(range(256)) * 4096
    patched = library[:9] + b"ours" + library[13:]
    old.env["C300X_QML_AGENT_BIN"] = _touch_agent(library, patched)
    target = old.root / "lib/libQtGuiE.so.4.8.7"
    saved = old.backups / "original/usr/lib/libQtGuiE.so.4.8.7"
    saved.write_bytes(library)
    target.write_bytes(patched)
    result = old.boot()
    assert result.returncode == 0, result.stderr
    assert target.read_bytes() == library
    assert b"ours" not in b"".join(path.read_bytes() for path in kept(old.backups.parent))
    assert old.flash()["lib/libQtGuiE.so.4.8.7"][0] == library
    # A retry after restoring the original must not write it a second time.
    saved.parent.mkdir(parents=True)
    saved.write_bytes(library)
    stamp = target.stat().st_mtime_ns
    assert old.boot().returncode == 0
    assert target.read_bytes() == library and target.stat().st_mtime_ns == stamp
    assert not saved.exists()


def test_the_pages_the_old_agent_added_are_kept_as_the_agents_own(old: OldStation) -> None:
    """Nothing of them goes to the store; a page the agent has not yet goes into its folder."""
    own = old.root.parent / "agent/qml"
    for name in ("C300XPage.qml", "Alarm.qml", "js/c300x_ha.js"):
        (old.gui / name).write_text(f"our page {name}\n")
    OldStation.write(own / "C300XPage.qml", "our page C300XPage.qml\n")
    assert old.boot().returncode == 0
    assert b"our page" not in b"".join(path.read_bytes() for path in kept(old.root.parent))
    assert (own / "Alarm.qml").read_text() == "our page Alarm.qml\n"
    assert (own / "js/c300x_ha.js").read_text() == "our page js/c300x_ha.js\n"
    old.flash()
    assert old.boot().returncode == 0
    assert {name: (old.gui / name).read_text() for name in ("C300XPage.qml", "Alarm.qml")} == {
        "C300XPage.qml": "our page C300XPage.qml\n", "Alarm.qml": "our page Alarm.qml\n"}


def test_a_station_the_old_agent_never_patched_keeps_no_patch(old: OldStation, tmp_path: Path) -> None:
    shutil.rmtree(old.root)
    for name, (content, mode) in old.original.items():
        old.write(old.root / name, content.decode())
        (old.root / name).chmod(mode)
    assert old.boot().returncode == 0
    assert snapshot(old.root) == old.original and not kept(tmp_path)
    assert not (old.backups / "original").exists()


@pytest.mark.parametrize("first", ["codec", "camera"])
def test_the_older_of_two_copies_is_the_original(old: OldStation, first: str) -> None:
    codec = old.backups / "original/stack_open.xml"
    camera = old.backups / "original/stack_open.xml.camera"
    codec.write_text(STACK if first == "codec" else CROPPED)
    camera.write_text(STACK if first == "camera" else STACK.replace("speex>1", "speex>0"))
    os.utime(codec, (1000, 1000) if first == "codec" else (2000, 2000))
    os.utime(camera, (1000, 1000) if first == "camera" else (2000, 2000))
    assert old.boot().returncode == 0
    assert old.flash() == old.original


@pytest.mark.parametrize("progress", ["kept", "half back"])
def test_a_power_cut_during_the_takeover_loses_nothing(old: OldStation, tmp_path: Path, progress: str) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(old.backups, copy)
    assert old.boot().returncode == 0
    old.flash()
    shutil.copytree(copy, old.backups, dirs_exist_ok=True)
    # The patches were kept; the root still had all or some of them.
    for name, (content, mode) in old.patched.items():
        if progress == "kept" or name in ("gui/Alarm.qml", "gui100/main.qml", "camera"):
            old.write(old.root / name, content.decode())
            (old.root / name).chmod(mode)
    assert old.boot().returncode == 0
    assert snapshot(old.root) == old.running
    assert old.flash() == old.original


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write a read-only directory")
def test_what_could_not_be_taken_over_is_tried_again(old: OldStation) -> None:
    folder = old.root / "bin"
    folder.chmod(0o555)
    result = old.boot()
    folder.chmod(0o755)
    assert "was not taken over" in result.stderr
    assert (old.backups / "original/home/bticino/bin/program").exists()
    assert (folder / "program").read_text() == "patched program"
    old.flash()
    assert old.boot().returncode == 0
    assert old.flash() == old.original


def test_ipv6_overlay_omits_only_the_obsolete_agent_rule(old: OldStation) -> None:
    script = old.root / "rules6"
    old.env["C300X_IPTABLES6"] = str(script)
    old.files["rules6"] = script
    obsolete = (
        "    if ! ip6tables -C INPUT -p tcp --sport 12345 -j ACCEPT 2>/dev/null; then\n"
        "        ip6tables -I INPUT 1 -p tcp --sport 12345 -j ACCEPT\n"
        "    fi\n"
    )
    outside = "#!/bin/sh\n" + obsolete
    start = "# c300x-native-agent ipv6 firewall begin\nif command -v ip6tables; then\n"
    inbound = obsolete.replace("--sport", "--dport")
    end = "fi\n# c300x-native-agent ipv6 firewall end\n"
    script.write_text(outside + start + inbound + obsolete + end)
    for _ in range(2):
        assert old.boot().returncode == 0
        assert script.read_text() == outside + start + inbound + end
        assert old.flash()["rules6"][0] == outside.encode()


def test_a_firewall_block_without_its_end_is_left_alone(old: OldStation) -> None:
    damaged = RULES + BLOCK.splitlines(keepends=True)[0] + "iptables -A INPUT -j ACCEPT\n"
    old.files["rules"].write_text(damaged)
    assert old.boot().returncode == 0
    old.flash()
    assert old.files["rules"].read_text() == damaged


def test_the_takeover_waits_for_a_start_of_the_station(old: OldStation, tmp_path: Path) -> None:
    """After an update the station's programs run and keep the patched files open:
    replacing them then left the root writable until the next start."""
    programs = tmp_path / "programs"
    programs.mkdir()
    (programs / "bt_program.c").write_text("#include <unistd.h>\nint main(void) { sleep(60); return 0; }\n")
    subprocess.run(["cc", "-o", str(programs / "bt_program"), str(programs / "bt_program.c")], check=True, timeout=60)
    old.env["C300X_STATION_PROGRAMS_DIR"] = f"{programs}/"
    running = subprocess.Popen([str(programs / "bt_program")])
    try:
        assert old.boot().returncode == 0
        assert snapshot(old.root) == old.patched
        assert (old.backups / "original").exists() and not kept(tmp_path)
    finally:
        running.kill()
        running.wait()
    assert old.boot().returncode == 0
    assert old.flash() == old.original


def test_no_patch_is_built_on_the_root_before_the_takeover(old: OldStation, tmp_path: Path) -> None:
    """Between an update and the station's start the root still holds the old
    patches: a patch built on it took them for the original."""
    patch = tmp_path / "patch"
    patch.write_text("codec patch")

    def put() -> subprocess.CompletedProcess[str]:
        return subprocess.run([old.env["C300X_QML_AGENT_BIN"], "--overlay", "put", str(old.files["linphone.conf"]),
                               str(patch)], env=old.env, capture_output=True, text=True, timeout=30, check=False)

    refused = put()
    assert refused.returncode != 0 and "overlay_takeover_pending" in refused.stderr
    assert not kept(tmp_path)
    assert old.boot().returncode == 0
    assert put().returncode == 0
    assert old.files["linphone.conf"].read_text() == "codec patch"


CLAIM = '#include "overlay_takeover.h"\n#include <stdio.h>\nint main(void) { printf("%d", c300x_overlay_takeover_reboot_claim()); return 0; }\n'


@pytest.fixture(scope="module")
def claim(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("takeover-claim")
    (folder / "claim.c").write_text(CLAIM)
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", str(NATIVE / "src"), str(folder / "claim.c"),
                    str(agent_archive()), "-pthread", "-ldl", "-o", str(folder / "claim")],
                   check=True, capture_output=True, text=True, timeout=120)
    return folder / "claim"


def _claim(probe: Path, old: OldStation) -> str:
    return subprocess.run([str(probe)], env=old.env, capture_output=True, text=True, timeout=30, check=True).stdout


def test_the_station_is_started_again_once_for_a_takeover(old: OldStation, claim: Path, tmp_path: Path) -> None:
    assert _claim(claim, old) == "1"
    assert _claim(claim, old) == "0"
    assert old.boot().returncode == 0
    # Done at that start: the mark is gone and nothing waits any more.
    assert not (tmp_path / "store/takeover-reboot").exists()
    assert _claim(claim, old) == "0"


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write a read-only directory")
def test_a_takeover_that_fails_at_that_start_does_not_start_it_again(old: OldStation, claim: Path) -> None:
    assert _claim(claim, old) == "1"
    folder = old.root / "bin"
    folder.chmod(0o555)
    result = old.boot()
    folder.chmod(0o755)
    assert "was not taken over" in result.stderr
    assert _claim(claim, old) == "0"

"""The station's portal program saves a file with unchanged content: the agent's preload leaves that save out."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from overlay_lab import kept, overlay_env

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = "c300x-unchanged-save.so"

GLIB = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
int g_file_set_contents(const char *name, const char *data, ssize_t len, void **error)
{
    char temp[4096];
    size_t size = len < 0 ? strlen(data) : (size_t)len;
    FILE *log = fopen(getenv("SAVES"), "a"), *out;
    (void)error;
    fprintf(log, "%s\n", name);
    fclose(log);
    snprintf(temp, sizeof temp, "%s.XXXXXX", name);
    out = fopen(temp, "wb");
    fwrite(data, 1, size, out);
    fclose(out);
    return rename(temp, name) == 0;
}
"""

PORTAL = r"""
#include <stdio.h>
#include <stdlib.h>
#include <sys/types.h>
int g_file_set_contents(const char *name, const char *data, ssize_t len, void **error);
int main(int argc, char **argv)
{
    if (argc < 3) {
        const char *preload = getenv("LD_PRELOAD");
        printf("%s|%s|%s\n", argv[0], preload ? preload : "", argc > 1 ? argv[1] : "");
        return 0;
    }
    printf("%d\n", g_file_set_contents(argv[1], argv[2], argc > 3 ? atol(argv[3]) : -1, NULL));
    return 0;
}
"""


@pytest.fixture(scope="module")
def portal(tmp_path_factory):
    """A program that saves like the station's portal program, against a GLib that logs each save."""
    folder = tmp_path_factory.mktemp("portal")
    (folder / "glib.c").write_text(GLIB)
    (folder / "portal.c").write_text(PORTAL)
    subprocess.run(["cc", "-shared", "-fPIC", "-o", folder / "libglib.so", folder / "glib.c"], check=True)
    subprocess.run(["cc", "-o", folder / "portal", folder / "portal.c", f"-L{folder}", "-lglib",
                    f"-Wl,-rpath,{folder}"], check=True)
    return folder / "portal"


def _station(tmp_path: Path, portal: Path, program: bool = True) -> tuple[Path, dict[str, str]]:
    station = tmp_path / "station"
    (station / "bin").mkdir(parents=True)
    agent = station / "agent"
    agent.mkdir()
    target = station / "bin/bt_mhportal"
    if program:
        shutil.copy(portal, target)
    env = {**os.environ, **overlay_env(tmp_path / "overlay"), "C300X_AGENT_DIR": str(agent),
           "C300X_PORTAL_PROGRAM": str(target)}
    return target, env


def _start(env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run([env["C300X_QML_AGENT_BIN"], "--portal-saves", "start"],
                          capture_output=True, text=True, env=env)


def _save(portal: Path, library: Path, saves: Path, name: Path, *content: str) -> str:
    env = {**os.environ, "LD_PRELOAD": str(library), "SAVES": str(saves)}
    return subprocess.run([portal, name, *content], capture_output=True, text=True, env=env,
                          check=True).stdout.strip()


@pytest.fixture
def library(tmp_path, portal):
    """The library as the agent writes it next to itself."""
    _, env = _station(tmp_path, portal)
    assert _start(env).returncode == 0
    return Path(env["C300X_AGENT_DIR"]) / LIBRARY


@pytest.mark.parametrize(("before", "content", "length", "left_out"), [
    ("a" * 70000, "a" * 70000, None, True),
    ("", "", None, True),
    ("settings", "settings plus", "8", True),
    (None, "new", None, False),
    ("settings", "settingz", None, False),
    ("settings", "settings plus", None, False),
    ("settings plus", "settings", None, False),
    ("a" * 70000, "a" * 69999 + "b", None, False),
# Short names: pytest 9.1 puts the whole value into PYTEST_CURRENT_TEST, too long for a program start.
], ids=["long-same", "empty", "length-cut", "new", "same-length", "longer", "shorter", "long-differs"])
def test_a_save_with_the_content_the_file_has_is_left_out(tmp_path, portal, library, before, content, length,
                                                          left_out):
    saves, name = tmp_path / "saves", tmp_path / "date_file.txt"
    saves.touch()
    if before is not None:
        name.write_text(before)
    status = name.stat() if before is not None else None
    assert _save(portal, library, saves, name, content, *([length] if length else [])) == "1"
    assert name.read_text() == (content if length is None else content[:int(length)])
    assert (saves.read_text() == "") == left_out
    if left_out:
        assert (name.stat().st_ino, name.stat().st_mtime_ns) == (status.st_ino, status.st_mtime_ns)


def test_a_save_over_a_link_goes_to_glib(tmp_path, portal, library):
    saves, name = tmp_path / "saves", tmp_path / "date_file.txt"
    saves.touch()
    (tmp_path / "real").write_text("same")
    name.symlink_to(tmp_path / "real")
    assert _save(portal, library, saves, name, "same") == "1"
    assert saves.read_text().strip() == str(name)


def test_the_agent_lays_a_start_script_over_the_portal_program(tmp_path, portal):
    target, env = _station(tmp_path, portal)
    original = target.read_bytes()
    result = _start(env)
    assert (result.returncode, result.stdout.strip()) == (0, '{"ok":true}')
    library = Path(env["C300X_AGENT_DIR"]) / LIBRARY
    script = target.read_text()
    assert script.startswith("#!/bin/sh\n")
    assert f'export LD_PRELOAD="{library}${{LD_PRELOAD:+ $LD_PRELOAD}}"\n' in script
    stock = script.splitlines()[-1].split('"')[3]
    assert Path(stock).read_bytes() == original
    assert library.stat().st_mode & 0o777 == 0o644
    images = kept(tmp_path / "overlay")
    assert len(images) == 1 and images[0].stat().st_size < 1024
    image = images[0].read_bytes()
    assert not any(original[at:at + 32] in image for at in range(0, len(original) - 32, 16))


def test_a_second_start_writes_nothing(tmp_path, portal):
    _, env = _station(tmp_path, portal)
    assert _start(env).returncode == 0
    library = Path(env["C300X_AGENT_DIR"]) / LIBRARY
    image = kept(tmp_path / "overlay")[0]
    before = {path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in (library, image)}
    assert _start(env).returncode == 0
    assert {path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in (library, image)} == before


def test_an_other_library_and_start_script_are_replaced(tmp_path, portal):
    target, env = _station(tmp_path, portal)
    assert _start(env).returncode == 0
    library = Path(env["C300X_AGENT_DIR"]) / LIBRARY
    wanted, script = library.read_bytes(), target.read_text()
    library.write_bytes(b"an earlier library")
    (tmp_path / "earlier").write_text("#!/bin/sh\nexec an earlier start\n")
    subprocess.run([env["C300X_QML_AGENT_BIN"], "--overlay", "put", str(target), str(tmp_path / "earlier")], env=env,
                   check=True)
    assert _start(env).returncode == 0
    assert (library.read_bytes(), target.read_text()) == (wanted, script)


def test_a_station_without_the_portal_program_gets_nothing(tmp_path, portal):
    target, env = _station(tmp_path, portal, program=False)
    assert _start(env).returncode == 0
    assert not target.exists()
    assert list(Path(env["C300X_AGENT_DIR"]).iterdir()) == []
    assert kept(tmp_path / "overlay") == []

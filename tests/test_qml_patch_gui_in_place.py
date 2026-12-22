"""The display restarts inside the start script bt_daemon started.

bt_daemon reaps none of its children: a start script that ends stays a zombie
under it until the next start of the station. The display patch therefore lays
a start script over the vendor's that starts the display again under the same
PID when the agent asks for it, and ends as the vendor's does otherwise.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from overlay_lab import kept, overlay_env, stock

from tests.test_qml_patch_gui_reload import (
    WRAPPER,
    OverlayStation,
    Station,
    _kinds,
    _settled,
    _starts,
    _wait_for,
)
from tests.test_qml_patch_gui_reload import overlay as overlay
from tests.test_qml_patch_qt5_overlay import programs as programs
from tests.test_qml_patch_script import (
    RESTORES,
    SCRIPT,
    SOURCE_DIR,
    _write_original_gui,
)


class PatchedStation(Station):
    """A Qt 4 station with the display patch of a real apply, kept by the emulated overlay."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.gui = root / "gui"
        self.gui.mkdir()
        _write_original_gui(self.gui)
        self.store = root / "overlay"
        # The agent's folder, where the start script finds the library it preloads.
        (root / "agent").mkdir()

    def script_env(self, *, qt5: bool = False, **env: str) -> dict[str, str]:
        return super().script_env(qt5=qt5, **{
            **overlay_env(self.store), "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
            "C300X_QML_GUI_LOOP_DIR": str(self.root), **env})

    def run(self, action: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(SCRIPT), action], capture_output=True, text=True,
                              env=self.script_env(**env), check=False, timeout=120)


@pytest.fixture
def patched(tmp_path: Path) -> Iterator[PatchedStation]:
    station = PatchedStation(tmp_path)
    result = station.run("apply", C300X_QML_RELOAD_GUI="0")
    assert result.returncode == 0, result.stderr
    yield station
    station.stop_all()


def test_the_display_patch_lays_a_start_script_over_that_restarts_in_place(patched: PatchedStation) -> None:
    text = patched.wrapper.read_text()
    assert text.startswith("#!/bin/sh\n") and "c300x_again" in text
    assert stock(patched.store, patched.wrapper).read_text() == WRAPPER
    assert len(kept(patched.store)) == 2

    for action in RESTORES:
        result = patched.run(action, C300X_QML_RELOAD_GUI="0")
        assert result.returncode == 0, result.stderr
    assert patched.wrapper.read_text() == WRAPPER
    assert kept(patched.store) == []


def test_a_start_script_the_patch_does_not_know_stays_and_the_status_says_so(tmp_path: Path) -> None:
    station = PatchedStation(tmp_path)
    changed = WRAPPER + "# another line\n"
    station.wrapper.write_text(changed)
    try:
        assert "start_script" not in json.loads(station.run("status").stdout)
        for action in ("apply", "status"):
            result = station.run(action, C300X_QML_RELOAD_GUI="0")
            assert result.returncode == 0, result.stderr
            reply = json.loads(result.stdout)
            assert (reply["patched"], reply["start_script"]) == (True, "unknown")
        assert station.wrapper.read_text() == changed

        station.wrapper.write_text(WRAPPER)
        assert "start_script" not in json.loads(station.run("status").stdout)
    finally:
        station.stop_all()


def _script(pid: int) -> tuple[bytes, set[int]]:
    """The command line of a start script and the inodes of the files it has open."""
    folder = Path(f"/proc/{pid}")
    return (folder / "cmdline").read_bytes(), {(folder / "fd" / fd).stat().st_ino for fd in os.listdir(folder / "fd")
                                               if (folder / "fd" / fd).is_file()}


@pytest.mark.parametrize("shell", ["/bin/sh", "/bin/bash"])
def test_a_restart_keeps_the_start_script_bt_daemon_started(tmp_path: Path, shell: str) -> None:
    """The station's /bin/sh is bash: an exec of the script there would give it an absolute path."""
    text = WRAPPER.replace("#!/bin/sh", f"#!{shell}", 1)
    patched = PatchedStation(tmp_path)
    patched.wrapper.write_text(text)
    result = patched.run("apply", C300X_QML_RELOAD_GUI="0")
    assert result.returncode == 0, result.stderr
    try:
        _restart_in_place(patched, shell)
    finally:
        patched.stop_all()


def _restart_in_place(patched: PatchedStation, shell: str) -> None:
    # As bt_daemon starts it: a relative path from the station's home folder.
    subprocess.run(["sh", "-c", "setsid bin/BtClass_qws >/dev/null 2>&1 &"], cwd=patched.root, env=patched.env,
                   check=True)
    assert _wait_for(lambda: bool(patched.running()))
    wrappers, old = patched.wrappers(), patched.running()
    assert len(wrappers) == 1
    command, _ = _script(wrappers[0])
    assert command == shell.encode() + b"\0bin/BtClass_qws\0"

    result = patched.reload(qt5=False)
    assert result.returncode == 0, result.stderr
    running = _settled(patched)
    assert len(running) == 1 and running != old
    assert patched.wrappers() == wrappers
    # The station's display check knows it by its command line and the script file laid over now.
    command, files = _script(wrappers[0])
    assert command == shell.encode() + b"\0bin/BtClass_qws\0" and patched.wrapper.stat().st_ino in files
    assert Path(f"/proc/{wrappers[0]}/comm").read_text() == "BtClass_qws\n"
    assert patched.calls() == ["killall BtClass"]
    assert _kinds(patched) == ["wrapper", "start", "end", "wrapper", "start"]
    assert not (patched.root / "c300x-gui-again").exists()

    # A display that ends without the agent's request ends its start script, as the vendor's does.
    os.kill(running[0], signal.SIGKILL)
    assert _wait_for(lambda: not patched.wrappers())
    assert not patched.running()


def test_a_display_that_ends_late_starts_again(patched: PatchedStation) -> None:
    patched.boot(C300X_TEST_TEARDOWN="3")
    wrappers, old = patched.wrappers(), patched.running()
    result = patched.reload(qt5=False)
    assert result.returncode == 0, result.stderr
    assert _wait_for(lambda: bool(patched.running()) and patched.running() != old)
    assert patched.wrappers() == wrappers and len(patched.running()) == 1
    assert _kinds(patched) == ["wrapper", "start", "end", "wrapper", "start"]


@pytest.mark.parametrize("ends", [True, False])
def test_the_vendor_start_script_is_started_again_after_a_late_end(tmp_path: Path, ends: bool) -> None:
    """Without the display patch the start script ends with its display."""
    station = Station(tmp_path)
    try:
        station.boot(**{"C300X_TEST_TEARDOWN": "3"} if ends else {"C300X_TEST_IGNORE_TERM": "1"})
        old = station.running()
        result = station.reload(qt5=False, C300X_QML_GUI_STOP_SECONDS="6" if ends else "1")
        assert result.returncode == 0, result.stderr
        running = _settled(station)
        assert len(running) == 1 and (running != old) is ends
    finally:
        station.stop_all()


def test_an_apply_without_a_change_leaves_the_running_start_script_its_file(patched: PatchedStation) -> None:
    """The update from 3.7.0 takes the pages over without the start script. The station's display check
    wants the start script to have the file open that lies at its path, so it comes only with a restart.
    The full patch brings it with one for the swipe threshold (test_qml_patch_swipe_threshold.py)."""
    result = patched.run("restore", C300X_QML_RELOAD_GUI="0")
    assert result.returncode == 0, result.stderr
    subprocess.run([patched.script_env()["C300X_QML_AGENT_BIN"], "--overlay", "drop", str(patched.wrapper)],
                   env=patched.script_env(), check=True)
    patched.boot()

    result = patched.run("core-apply")
    assert result.returncode == 0, result.stderr
    assert patched.wrapper.read_text() == WRAPPER
    assert patched.calls() == []


def test_firmware_3_0_restarts_in_place_with_its_retry_and_fallback(overlay: OverlayStation) -> None:
    """The Qt 5 worker keeps its pause, its retry of a failed overlay and its stock fallback."""
    overlay.boot()
    # Its display runs in a subshell of the start script: the PID it noted is the script.
    noted = overlay.device.temp / "c300x-gui-loop"
    assert _wait_for(noted.exists)
    script = int(noted.read_text())
    assert script in overlay.wrappers()
    overlay.mark.write_text("boot-1\n")
    overlay.crashes.write_text("1\n")
    status = overlay.run("core-apply")
    assert status["ok"] is True and status["qt5_overlay"] == "active", status
    assert len(_settled(overlay)) == 1
    assert _starts(overlay) == ["overlay", "overlay", "plain", "overlay"]
    assert int(noted.read_text()) == script and script in overlay.wrappers()
    assert "killall BtClass_qws" not in overlay.calls()

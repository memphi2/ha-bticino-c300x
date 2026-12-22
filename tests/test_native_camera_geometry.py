"""Exercise the real HTTP quality transaction with a media program the agent does not know."""

from __future__ import annotations

import fcntl
import select
import subprocess
import sys
from pathlib import Path

import pytest
from test_native_camera_quality import (
    CONFIRM,
    SETTINGS,
    STACK,
    Lab,
    binary,
    lab,
    media_image,
    qt5,
    reboot,
)

__all__ = ["binary", "lab", "media_image", "qt5", "reboot"]

def test_unknown_firmware_never_offers_or_applies_geometry(lab: Lab) -> None:
    assert "800x480" not in lab.call()["sizes"]
    assert "960x576" not in lab.call()["sizes"]
    assert lab.call({**CONFIRM, "size": "960x576"}, status=400)["error"] == "camera_quality_invalid_size"
    assert lab.stack.read_text() == STACK
    assert not lab.patched()


def test_parallel_maintenance_returns_conflict_without_mutation(lab: Lab) -> None:
    with Path(lab.env["C300X_CAMERA_UPDATE_LOCK"]).open("w") as lock:
        Path(lock.name).chmod(0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = lab.call({**CONFIRM, "fps": 24}, status=409)
        assert result["error"] == "camera_quality_update_busy"
    assert lab.settings.read_text() == SETTINGS
    assert not lab.patched()


def test_running_review_real_process_start_time_prevents_pid_only_binding(lab: Lab) -> None:
    # A local sleeping process exercises /proc identity; it never runs vendor code.
    child = subprocess.Popen([sys.executable, "-c",
        'import ctypes,sys; assert ctypes.CDLL(None).prctl(15,b"bt_"+b"av_media",0,0,0)==0; '
        'print("ready",flush=True); sys.stdin.read()'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert select.select([child.stdout], [], [], 5)[0]
        assert child.stdout.readline().strip() == "ready"
        lab.env.pop("C300X_MEDIA_GEOMETRY_RUNNING_TARGET")
        note = Path(lab.env["C300X_CAMERA_RUNNING_NOTE"])
        note.unlink()
        lab.restart_agent()
        assert lab.call()["running_fps"] == 15  # unknown firmware keeps legacy config reporting
        fields = note.read_text().split()
        ticks = Path(f"/proc/{child.pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
        assert fields[9:12] == ["g1", str(child.pid), ticks]
        fields[11] = str(int(ticks) + 1)  # stale generation for the same PID
        note.write_text(" ".join(fields) + "\n")
        lab.restart_agent()
        body = lab.call()
        assert (body["running_fps"], body["running_size"], body["restart_required"]) == (0, "", False)
    finally:
        child.terminate()
        child.communicate(timeout=5)


@pytest.mark.parametrize("symlink_at", ["note", "old_temp"])
def test_running_review_note_write_never_follows_a_precreated_symlink(lab: Lab, symlink_at: str) -> None:
    note = Path(lab.env["C300X_CAMERA_RUNNING_NOTE"])
    victim = note.with_name("unrelated-private-file")
    victim.write_text("must remain untouched\n")
    link = note if symlink_at == "note" else Path(str(note) + ".tmp")
    link.unlink(missing_ok=True)
    link.symlink_to(victim)
    lab.restart_agent()
    assert victim.read_text() == "must remain untouched\n"
    assert not note.is_symlink() and note.stat().st_mode & 0o777 == 0o600
    assert lab.call()["running_fps"] == 15


@pytest.mark.parametrize("mode,expected_fps", [(0o644, 10), (0o666, 15)])
def test_running_review_legacy_note_requires_owner_only_write_access(
    lab: Lab, mode: int, expected_fps: int,
) -> None:
    note = Path(lab.env["C300X_CAMERA_RUNNING_NOTE"])
    note.write_text("boot-1 800 10 800 480 16 48 688 480\n")
    note.chmod(mode)
    lab.restart_agent()
    assert lab.call()["running_fps"] == expected_fps
    assert note.stat().st_mode & 0o777 == 0o600

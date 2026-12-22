"""Removing the agent gives fquinto's legacy MQTT bridge its start rights back."""

from pathlib import Path

import pytest
from test_remove_agent_script_safety import (
    _command_double,
    calls,
    remove,
)
from test_remove_agent_script_safety import local_device as local_device


def _remove(env):
    return remove(env)


def _legacy(env, mode, record):
    """The bridge as legacy MQTT off left it, and the agent's record of its mode."""
    bridge = Path(env["C300X_LEGACY_MQTT_BRIDGE"])
    bridge.parent.mkdir(parents=True)
    bridge.write_text("#!/bin/sh\nexec sleep 30\n")
    bridge.chmod(mode)
    path = Path(env["C300X_BACKUP_ROOT"], "legacy-mqtt/bridge-mode")
    if record is not None:
        path.parent.mkdir(parents=True)
        path.write_text(record)
    return bridge


def _calls(env):
    return calls(env)


@pytest.mark.parametrize(("mode", "record", "restored"), [
    (0o640, "0750\n", 0o750),
    (0o600, "0700\n", 0o700),
    (0o4640, "4750", 0o4750),
    # A record that does not belong to the file: its read bits become execute bits.
    (0o640, "0700\n", 0o750),
    (0o640, "junk\n", 0o750),
])
def test_removal_gives_the_blocked_bridge_its_mode_back(local_device, mode, record, restored):
    env = local_device
    bridge = _legacy(env, mode, record)
    result = _remove(env)
    assert result.returncode == 0, result.stderr
    assert bridge.stat().st_mode & 0o7777 == restored
    assert not Path(env["C300X_BACKUP_ROOT"]).exists()
    assert not Path(env["C300X_AGENT_DIR"]).exists()
    # After the smartphone route, before the start link goes.
    assert _calls(env)[2:6] == ["agent --remove-smartphone-route", "mount remount,rw",
                                "mount remount,rw", "mount remount,ro"]


@pytest.mark.parametrize("state", ["no_legacy", "record_without_bridge", "executable", "no_record",
                                   "link"])
def test_removal_without_a_blocked_bridge_does_nothing_extra(local_device, tmp_path, state):
    """2.0.2, 3.0.6 and C100X stations have no /etc/tcpdump2mqtt: no extra remount, nothing changed."""
    env = local_device
    bridge = Path(env["C300X_LEGACY_MQTT_BRIDGE"])
    target = tmp_path / "bridge-target"
    if state == "record_without_bridge":
        _legacy(env, 0o640, "0750\n").unlink()
    elif state == "executable":
        _legacy(env, 0o700, "0750\n")
    elif state == "no_record":
        _legacy(env, 0o640, None)
    elif state == "link":
        _legacy(env, 0o640, "0750\n").unlink()
        target.write_text("#!/bin/sh\n")
        target.chmod(0o640)
        bridge.symlink_to(target)
    result = _remove(env)
    assert result.returncode == 0, result.stderr
    assert [call for call in _calls(env) if call.startswith("mount")] == [
        "mount remount,rw", "mount remount,ro"]
    if state == "no_legacy":
        assert not bridge.parent.exists()
    elif state == "executable":
        assert bridge.stat().st_mode & 0o7777 == 0o700
    elif state == "no_record":
        assert bridge.stat().st_mode & 0o7777 == 0o640
    elif state == "link":
        assert target.stat().st_mode & 0o7777 == 0o640
        assert bridge.is_symlink()


@pytest.mark.parametrize("failure", ["chmod", "rw"])
def test_a_bridge_that_cannot_get_its_mode_back_keeps_the_record(local_device, tmp_path, failure):
    env = local_device
    bridge = _legacy(env, 0o640, "0750\n")
    if failure == "chmod":
        _command_double(tmp_path, "chmod", 'case "$2" in */TcpDump2Mqtt) exit 1 ;; esac')
    else:
        env["FAIL_MOUNT"] = failure
    result = _remove(env)
    assert result.returncode != 0
    assert "The legacy MQTT bridge did not get its execute bits back" in result.stderr
    assert "the agent stays installed" in result.stderr
    assert Path(env["C300X_BACKUP_ROOT"], "legacy-mqtt/bridge-mode").read_text() == "0750\n"
    assert Path(env["C300X_AGENT_DIR"]).is_dir()
    assert Path(env["C300X_INIT_SCRIPT"]).is_file()
    assert "reboot" not in _calls(env)
    assert bridge.stat().st_mode & 0o7777 == 0o640

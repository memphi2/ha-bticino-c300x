"""The removal script with stand-ins for the station's commands and the agent."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REMOVE = Path(__file__).resolve().parents[1] / "native_agent/scripts/remove_agent.sh"


@pytest.fixture
def local_device(tmp_path):
    agent, backup, commands, temporary = [
        tmp_path / name for name in ("agent", "backup", "commands", "temporary")]
    for path in (agent, backup, commands, temporary):
        path.mkdir()
    script = agent / "remove_agent.sh"
    shutil.copyfile(REMOVE, script)
    binary = agent / "c300x-agent-native"
    binary.write_text('#!/bin/sh\nprintf "agent %s\\n" "$*" >> "$CALL_LOG"\nexit "${AGENT_EXIT:-0}"\n')
    binary.chmod(0o700)
    for command in ("pidof", "killall", "ssh-init", "reboot"):
        path = commands / command
        path.write_text(f'#!/bin/sh\nprintf "{command}\\n" >> "$CALL_LOG"\n'
                        f'exit {1 if command == "pidof" else 0}\n')
        path.chmod(0o700)
    mount = commands / "mount"
    mount.write_text('#!/bin/sh\nprintf "mount %s\\n" "$2" >> "$CALL_LOG"\n'
                     '[ "$2" != "remount,${FAIL_MOUNT:-}" ]\n')
    mount.chmod(0o700)
    env = {**os.environ, "PATH": str(commands) + os.pathsep + os.environ["PATH"],
           "TMPDIR": str(temporary),
           "CALL_LOG": str(tmp_path / "calls"), "C300X_AGENT_DIR": str(agent),
           "C300X_BACKUP_ROOT": str(backup),
           "C300X_SSH_INIT": str(commands / "ssh-init"), "C300X_REBOOT": str(commands / "reboot"),
           "C300X_LEGACY_MQTT_BRIDGE": str(tmp_path / "etc/tcpdump2mqtt/TcpDump2Mqtt"),
           "C300X_INIT_SCRIPT": str(tmp_path / "init"), "C300X_INIT_LINK": str(tmp_path / "link")}
    init = Path(env["C300X_INIT_SCRIPT"])
    init.write_text('#!/bin/sh\nprintf "init %s\\n" "$1" >> "$CALL_LOG"\n')
    init.chmod(0o755)
    Path(env["C300X_INIT_LINK"]).symlink_to(init)
    return env


def remove(env, *shell):
    return subprocess.run([*(shell or ("sh",)), str(Path(env["C300X_AGENT_DIR"], "remove_agent.sh")), "remove"],
                          env=env, capture_output=True, text=True, timeout=20)


def calls(env):
    return Path(env["CALL_LOG"]).read_text().splitlines()


def rebooted(env):
    """The restart runs in the background."""
    deadline = time.monotonic() + 2
    while "reboot" not in calls(env):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def assert_installed(env):
    for key in ("C300X_AGENT_DIR", "C300X_BACKUP_ROOT", "C300X_INIT_SCRIPT"):
        assert Path(env[key]).exists()
    assert Path(env["C300X_INIT_LINK"]).is_symlink()
    assert "reboot" not in calls(env)
    assert not list(Path(env["TMPDIR"]).iterdir())


def _command_double(tmp_path, name, body):
    command = tmp_path / "commands" / name
    command.write_text(f'#!/bin/sh\n{body}\nexec "{shutil.which(name)}" "$@"\n')
    command.chmod(0o700)


def running_agent(env, tmp_path, *, ends_after=0):
    """An agent that runs until it was told to end and some seconds passed."""
    (tmp_path / "commands/pidof").write_text(
        '#!/bin/sh\ngrep -q "^killall$" "$CALL_LOG" '
        f'&& [ "$(grep -c "^sleep$" "$CALL_LOG")" -ge {ends_after} ] && exit 1\necho 12345\n')
    sleep = tmp_path / "commands/sleep"
    sleep.write_text('#!/bin/sh\nprintf "sleep\\n" >> "$CALL_LOG"\n')
    sleep.chmod(0o700)


def test_removal_deletes_the_agent_and_restarts_the_station(local_device):
    env = local_device
    result = remove(env)
    assert result.returncode == 0, result.stderr
    for key in ("C300X_AGENT_DIR", "C300X_BACKUP_ROOT", "C300X_INIT_SCRIPT", "C300X_INIT_LINK"):
        assert not os.path.lexists(env[key])
    assert rebooted(env)
    assert calls(env) == ["ssh-init", "pidof", "agent --remove-smartphone-route",
                          "mount remount,rw", "mount remount,ro", "reboot"]
    assert not list(Path(env["TMPDIR"]).iterdir())


def test_the_script_is_only_run_with_its_action(local_device):
    env = local_device
    result = subprocess.run(["sh", str(REMOVE)], env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 64 and "Usage" in result.stderr
    assert not Path(env["CALL_LOG"]).exists()


@pytest.mark.parametrize("ends_after", [0, 3])
def test_the_agent_ends_before_anything_is_changed(local_device, tmp_path, ends_after):
    env = local_device
    running_agent(env, tmp_path, ends_after=ends_after)
    result = remove(env)
    assert result.returncode == 0, result.stderr
    assert calls(env).count("sleep") == ends_after
    assert calls(env).index("killall") < calls(env).index("agent --remove-smartphone-route")
    assert "init restart" not in calls(env)


def test_an_agent_that_does_not_end_stays_installed(local_device, tmp_path):
    env = local_device
    running_agent(env, tmp_path, ends_after=99)
    result = remove(env)
    assert result.returncode == 1
    assert "The agent does not end; the agent stays installed" in result.stderr
    assert_installed(env)
    assert calls(env)[-1] == "init restart"
    assert not any(call.startswith(("mount", "agent")) for call in calls(env))


@pytest.mark.parametrize(("failure", "message"), [
    ("route", "Smartphone calls still go to Home Assistant"),
    ("rw", "The root file system cannot be written"),
    ("link", "The start link cannot be removed"),
    ("originals", "reboot the station and try again"),
    ("c100x-originals", "reboot the station and try again"),
])
def test_a_failure_before_the_start_link_is_gone_keeps_the_agent(local_device, tmp_path, failure, message):
    """Home Assistant retries through the agent: it has to run again."""
    env = local_device
    running_agent(env, tmp_path)
    if failure == "route":
        env["AGENT_EXIT"] = "1"
    elif failure == "rw":
        env["FAIL_MOUNT"] = "rw"
    elif failure == "link":
        _command_double(tmp_path, "rm", 'if [ "${2:-}" = "$C300X_INIT_LINK" ]; then exit 1; fi')
    else:
        Path(env["C300X_BACKUP_ROOT"], "original" if failure == "originals" else "c100x-display").mkdir()
    result = remove(env)
    assert result.returncode == 1
    assert message in result.stderr and "the agent stays installed" in result.stderr
    assert_installed(env)
    assert calls(env)[-1] == "init restart"
    if failure == "link":
        assert calls(env)[-2] == "mount remount,ro"


def test_a_failure_after_that_still_restarts_the_station(local_device, tmp_path):
    """Without the start link the station starts as delivered, so it has to restart."""
    env = local_device
    env["FAIL_MOUNT"] = "ro"
    result = remove(env)
    assert result.returncode == 1
    assert "could not be deleted" in result.stderr
    assert not Path(env["C300X_AGENT_DIR"]).exists()
    assert not os.path.lexists(env["C300X_INIT_LINK"])
    assert rebooted(env)

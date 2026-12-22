"""On firmware 3.0.x a display write changes four things together: pages, resource file, library, start script."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.test_qml_patch_qt5_overlay import WRAPPER, Device, restore_everything
from tests.test_qml_patch_qt5_overlay import programs as programs
from tests.test_qml_patch_script import SCRIPT

ACTIONS = ["apply", "core-restore", "restore", "media-user-label-apply"]


@pytest.fixture
def device(tmp_path: Path, programs: dict[str, Path]) -> Device:
    return Device(tmp_path, programs)


def failing(device: Device, command: str, condition: str, effect: str = "exit 1") -> dict[str, str]:
    """``command`` fails (or does ``effect``) when the condition holds for its arguments."""
    folder = device.root / "commands"
    folder.mkdir(exist_ok=True)
    (folder / command).write_text(
        f'#!/bin/sh\nif {condition}; then {effect}; fi\nexec "{shutil.which(command)}" "$@"\n')
    (folder / command).chmod(0o700)
    return {"PATH": f"{folder}:{os.environ['PATH']}"}


def no_restart(device: Device) -> dict[str, str]:
    """A display that cannot be restarted: without flock no restart request is served."""
    return {"C300X_QML_RELOAD_GUI": "1", "C300X_QML_GUI_FLOCK": str(device.root / "no-flock"),
            "C300X_QML_GUI_BUDGET_SECONDS": "1"}


@pytest.mark.parametrize("quarantined", [False, True])
@pytest.mark.parametrize("action", ACTIONS)
def test_a_display_that_does_not_restart_gets_everything_from_before(device, action, quarantined) -> None:
    device.ok("core-apply" if action == "apply" else "apply")
    if quarantined:
        device.failed.write_text("boot-1\n")
    before = device.state()
    status = device.ok(action, **no_restart(device))
    assert (status["ok"], status["state"]) == (False, "reload_failed")
    assert device.state() == before


@pytest.mark.parametrize("patched", [False, True])
@pytest.mark.parametrize("step", ["pages", "pack", "library", "start script"])
def test_a_write_that_fails_at_any_step_gives_back_everything_from_before(device, step, patched) -> None:
    device.ok("core-apply")
    if not patched:
        device.ok("core-restore")
    before = device.state()
    env = {}
    if step == "pages":
        env = failing(device, "cp", f'[ "$3" = "{device.gui}.new/" ] && mkdir "{device.root}/once"')
    elif step == "pack":
        env["QT5_TEST_PACK_FAILS"] = "1"
    elif step == "library":
        # The library is written once more only when it is gone.
        device.lib.unlink(missing_ok=True)
        Path(f"{device.lib}.tmp").mkdir()
    else:
        # Its copy for the overlay cannot be written, once.
        agent = device.root / "failing-agent"
        agent.write_text(f'#!/bin/sh\n[ "$1 $2" != "--overlay put" ] || ! mkdir "{device.root}/once" 2>/dev/null || exit 1\n'
                         f'exec "{device.programs["agent"]}" "$@"\n')
        agent.chmod(0o700)
        env["C300X_QML_AGENT_BIN"] = str(agent)
    result = device.run("apply", **env)
    assert result.returncode != 0
    if step == "pack" and patched or step == "library":
        # The same step also fails on the way back: the display starts as shipped.
        assert device.ok("status")["qt5_overlay"] in ("failed", "incomplete", "off")
        if step == "library":
            Path(f"{device.lib}.tmp").rmdir()
    else:
        assert device.state() == before
    assert device.ok("apply")["qt5_overlay"] == "active"
    assert restore_everything(device)["qt5_overlay"] == "off"
    assert device.wrapper.read_text() == WRAPPER


@pytest.mark.parametrize("action", ["apply", "core-apply"])
@pytest.mark.parametrize("drift", ["rcc-missing", "rcc-stale", "library-missing", "library-stale"])
def test_unchanged_pages_still_repair_what_the_display_loads(device, action, drift) -> None:
    device.ok("apply")
    expected = device.state()
    name, change = drift.split("-")
    path = {"rcc": device.rcc, "library": device.lib}[name]
    if change == "missing":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + b"\n# stale\n")
    status = device.ok(action)
    assert (status["changed_files"], status["qt5_overlay"]) == (0, "active")
    assert device.state() == expected


@pytest.mark.parametrize("earlier_boot", [False, True])
def test_an_unchanged_write_replaces_nothing_and_does_not_restart(device, earlier_boot) -> None:
    device.ok("apply")
    if earlier_boot:
        device.failed.write_text("boot-0\n")
    paths = [device.rcc, device.lib, device.wrapper, device.gui]
    before = device.state(), [path.stat().st_ino for path in paths]
    status = device.ok("apply", **no_restart(device))
    assert status["changed_files"] == 0 and status["state"] == "patched"
    assert (device.state(), [path.stat().st_ino for path in paths]) == before


def test_a_display_started_while_the_files_change_starts_as_shipped(device) -> None:
    """The start script may run meanwhile (a working-mode switch of bt_daemon): it skips the overlay."""
    device.ok("core-apply")
    seen = device.root / "mark-during-write"
    env = failing(device, "cp", f'[ "$3" = "{device.gui}.new/" ]', f'cat "{device.failed}" > "{seen}"')
    device.ok("apply", **env)
    assert seen.read_text() == "boot-1\n"
    assert not device.failed.exists()


def _held_write(device: Device, signo: int) -> subprocess.CompletedProcess[str]:
    """End a write while it packs the resource file."""
    held = device.root / "held"
    agent = device.root / "holding-agent"
    agent.write_text(f'#!/bin/sh\nif [ "$2" = keep ] && [ "$5" = "{device.rcc}" ] && mkdir "{held}" 2>/dev/null; then\n'
                     f'  while :; do sleep 0.02; done\nfi\nexec "{device.programs["agent"]}" "$@"\n')
    agent.chmod(0o700)
    process = subprocess.Popen([str(SCRIPT), "apply"], text=True, start_new_session=True,
                               env=device.environment(C300X_QML_AGENT_BIN=str(agent)),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 20
    while not held.exists():
        assert process.poll() is None and time.monotonic() < deadline, process.communicate()
        time.sleep(0.01)
    os.killpg(process.pid, signo)
    stdout, stderr = process.communicate(timeout=30)
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def test_a_write_the_agent_ends_gives_back_everything_and_exits_130(device) -> None:
    device.ok("core-apply")
    before = device.state()
    result = _held_write(device, signal.SIGTERM)
    assert (result.returncode, result.stdout) == (130, ""), result.stderr
    assert device.state() == before


def test_a_killed_write_is_finished_at_the_next_agent_start(device) -> None:
    device.ok("core-apply")
    _held_write(device, signal.SIGKILL)
    # Until then a display start shows the shipped pages, not half a patch.
    assert device.ok("status")["qt5_overlay"] == "failed"
    status = device.ok("recover")
    assert (status["state"], status["qt5_overlay"]) == ("patched", "active")
    assert device.packed("MainApp.qml") is not None
    finished = device.state()
    assert device.ok("apply")["changed_files"] == 0
    assert device.state() == finished


def test_the_restores_need_no_copy_of_the_pages(device) -> None:
    """The start script from before comes from the station itself, not from a folder that may be gone."""
    device.ok("apply")
    shutil.rmtree(device.qt5_root)
    assert restore_everything(device)["qt5_overlay"] == "off"
    assert device.wrapper.read_text() == WRAPPER
    assert not device.rcc.exists() and not device.lib.exists()

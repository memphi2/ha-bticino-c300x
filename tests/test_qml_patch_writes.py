"""A display write is all or nothing: killed, ended by the agent, or with a display that does not start."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
import qml_standins as standins
from overlay_lab import kept, overlay_env, power_off, snapshot, startup_env, stock
from test_qml_patch_script import (
    SCRIPT,
    SOURCE_DIR,
    _blocking_commands,
    _copy_source_tree,
    _run_qml_patch_raw,
    _terminate_when_held,
    _write_original_gui,
)

ACTIONS = ["apply", "core-apply", "media-user-label-apply", "restore", "core-restore",
           "media-user-label-restore"]


class Station:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.gui = folder / "gui"
        self.overlay = folder / "overlay"
        self.gui.mkdir()
        _write_original_gui(self.gui)
        self.original = snapshot(self.gui)

    def run(self, action: str, **env: str) -> subprocess.CompletedProcess[str]:
        env.setdefault("TMPDIR", str(self.temp))
        return _run_qml_patch_raw(self.folder, self.gui, self.overlay, action, env_overrides=env)

    def ok(self, action: str, **env: str) -> dict:
        result = self.run(action, **env)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    @property
    def temp(self) -> Path:
        folder = self.folder / "temp"
        folder.mkdir(exist_ok=True)
        return folder

    def prepare(self, action: str) -> dict:
        """The patch that this action changes."""
        if "restore" in action:
            self.ok("apply")
            self.ok("media-user-label-apply")
        return snapshot(self.gui)

    def killed(self, action: str) -> None:
        """Cut off for good while the display restarts."""
        env = {**os.environ, "C300X_QML_GUI_DIR": str(self.gui), "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
               **overlay_env(self.overlay), "C300X_QML_GUI_ROOT": str(self.folder),
               "C300X_QML_PAGE_TABLE": str(standins.write_page_table(self.folder)),
               **_blocking_commands(self.folder, "killall")}
        process = subprocess.Popen([str(SCRIPT), action], env=env, start_new_session=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 20
        while not (self.folder / "held").exists():
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.01)
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


@pytest.fixture
def station(tmp_path: Path) -> Station:
    return Station(tmp_path)


@pytest.mark.parametrize("recovery_starts", [False, True])
@pytest.mark.parametrize("action", ACTIONS)
def test_a_display_that_does_not_start_gets_the_files_from_before(station, action, recovery_starts) -> None:
    before = station.prepare(action)
    env, observations = startup_env(station.folder, succeeds_on=2 if recovery_starts else 9)
    status = station.ok(action, **env)
    assert (status["ok"], status["state"], status["gui_running"]) == (False, "reload_failed", recovery_starts)
    assert snapshot(station.gui) == before
    # The first start saw the new files, the second one those from before.
    assert snapshot(observations / "1") != before and snapshot(observations / "2") == before
    assert (observations / "count").read_text() == "2"
    assert bool(kept(station.overlay)) is ("restore" in action)
    assert not list(station.temp.iterdir())


@pytest.mark.parametrize("action", ACTIONS)
def test_a_write_while_the_patches_are_held_keeps_the_kept_patch(station, action) -> None:
    """After three starts without the display the station runs its original pages; the start that ends
    the hold lays the kept patch over again."""
    station.ok("apply")
    station.ok("media-user-label-apply")
    images = {path.name: path.read_bytes() for path in kept(station.overlay)}
    power_off(overlay_env(station.overlay), station.gui)
    (station.overlay / "store/held").write_text("3\n")
    result = station.run(action)
    assert result.returncode == 1
    assert "the display changes wait until it starts with them again" in result.stderr
    assert {path.name: path.read_bytes() for path in kept(station.overlay)} == images
    assert snapshot(station.gui) == station.original


def test_an_upgrade_that_does_not_start_gets_the_original_pages(station, tmp_path) -> None:
    """The pages from before are no longer the agent's and kept nowhere; the station's own always start."""
    source = tmp_path / "new-source"
    _copy_source_tree(source)
    (source / "Alarm.qml").write_text((source / "Alarm.qml").read_text() + "\n")
    station.ok("apply")
    env, _observations = startup_env(station.folder)
    assert station.ok("apply", C300X_QML_SOURCE_DIR=str(source), **env)["state"] == "reload_failed"
    assert snapshot(station.gui) == station.original
    assert station.ok("apply", C300X_QML_SOURCE_DIR=str(source))["changed_files"] > 0


def test_a_change_after_an_agent_update_lays_the_agents_current_pages_over(station, tmp_path) -> None:
    """The pages laid over before are no longer the agent's: kept nowhere, so never laid over again."""
    source = tmp_path / "new-source"
    _copy_source_tree(source)
    (source / "Alarm.qml").write_text((source / "Alarm.qml").read_text() + "\n")
    station.ok("apply")
    station.ok("media-user-label-apply", C300X_QML_SOURCE_DIR=str(source))
    assert (station.gui / "Alarm.qml").read_bytes() == (source / "Alarm.qml").read_bytes()


def test_an_unchanged_write_neither_writes_nor_restarts(station) -> None:
    station.ok("apply")
    stamp = kept(station.overlay)[0].stat().st_mtime_ns
    env, observations = startup_env(station.folder)
    assert station.ok("apply", **env)["changed_files"] == 0
    assert not (observations / "count").exists()
    assert kept(station.overlay)[0].stat().st_mtime_ns == stamp


@pytest.mark.parametrize("action", ["apply", "restore"])
def test_a_write_the_agent_ends_goes_back_and_exits_130(station, action) -> None:
    before = station.prepare(action)
    result = _terminate_when_held(station.folder, station.gui, station.overlay, action,
                                  _blocking_commands(station.folder, "killall"))
    assert (result.returncode, result.stdout) == (130, ""), result.stderr
    assert snapshot(station.gui) == before
    assert not list(station.temp.iterdir())


def test_a_write_that_cannot_go_back_does_not_exit_130(station) -> None:
    program = station.folder / "agent"
    real = overlay_env(station.overlay)["C300X_QML_AGENT_BIN"]
    # The patch is taken back with the same command that laid it over.
    program.write_text(f'#!/bin/sh\n[ "$2" != put-tree ] || [ ! -e "{station.folder}/held" ] || exit 1\n'
                       f'exec "{real}" "$@"\n')
    program.chmod(0o700)
    result = _terminate_when_held(
        station.folder, station.gui, station.overlay, "apply",
        {**_blocking_commands(station.folder, "killall"), "C300X_QML_AGENT_BIN": str(program)})
    assert result.returncode == 131
    assert "could not be laid over again" in result.stderr


def test_a_killed_write_is_whole_and_only_the_display_restart_is_made_up_for(station) -> None:
    station.killed("apply")
    patched = snapshot(station.gui)
    assert station.ok("status")["patched"] is True
    assert list(station.temp.glob("c300x-qml-patch.*"))
    env, observations = startup_env(station.folder, succeeds_on=1)
    station.ok("recover", **env)
    assert (observations / "count").read_text() == "1"
    assert snapshot(station.gui) == patched
    station.ok("recover", **env)
    assert (observations / "count").read_text() == "1"
    # The staged files the killed write left go with the next write.
    for action in ("restore", "core-restore", "media-user-label-restore"):
        station.ok(action)
    assert snapshot(station.gui) == station.original
    assert not list(station.temp.iterdir())


def test_recover_leaves_a_running_write_alone(station) -> None:
    station.killed("apply")
    note = station.temp / "c300x-display-write"
    owner = subprocess.Popen(["sh", "-c", "sleep 30; :", "qml_patch.sh"])
    staged = station.temp / f"c300x-qml-patch.{owner.pid}"
    try:
        note.write_text(f"{owner.pid} 0\n")
        staged.mkdir()
        env, observations = startup_env(station.folder, succeeds_on=1)
        station.ok("recover", **env)
        assert note.exists() and not (observations / "count").exists()
        station.ok("core-apply")
        assert staged.is_dir()
    finally:
        owner.kill()
        owner.wait()


def test_recover_costs_nothing_when_nothing_is_left(station) -> None:
    """The agent runs it at every start, while the vendor display starts too."""
    station.ok("apply")
    tools, log = station.folder / "counting-tools", station.folder / "grep-calls"
    tools.mkdir()
    (tools / "grep").write_text(f'#!/bin/sh\necho x >> "{log}"\nexec "{shutil.which("grep")}" "$@"\n')
    (tools / "grep").chmod(0o700)
    assert station.ok("recover", PATH=f"{tools}:{os.environ['PATH']}") == {"ok": True, "available": True}
    assert not log.exists()


@pytest.mark.parametrize("relative", ["MainApp.qml", "EventManager.qml"])
@pytest.mark.parametrize("damage", ["empty", "missing"])
def test_an_original_that_is_empty_or_missing_is_never_patched(station, relative, damage) -> None:
    """Neither is a page the patch knows; a page with other text is test_qml_patch_script.py."""
    page = station.gui / relative
    if damage == "missing":
        page.unlink()
    else:
        page.write_text("")
    before = snapshot(station.gui)
    result = station.run("apply")
    assert result.returncode != 0
    assert result.stderr == f"Unknown original page, left unchanged: {relative}\n"
    assert snapshot(station.gui) == before and not kept(station.overlay)


def test_a_patch_that_cannot_be_kept_changes_nothing(station) -> None:
    (station.overlay / "store").parent.mkdir(exist_ok=True)
    (station.overlay / "store").write_text("not a folder")
    env, observations = startup_env(station.folder, succeeds_on=1)
    result = station.run("apply", **env)
    assert result.returncode != 0 and "overlay_store_failed" in result.stderr
    assert snapshot(station.gui) == station.original
    assert not (observations / "count").exists()


def test_the_original_stays_readable_under_the_patch(station) -> None:
    station.ok("apply")
    assert snapshot(stock(station.overlay, station.gui)) == station.original


def test_the_pages_inside_the_packaged_script_join_the_agents_pages(station, tmp_path, monkeypatch) -> None:
    """The overlay adds only the agent's own pages: the packaged script puts its two there first, once."""
    import test_qml_patch_script as patch

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from stage_device_agent_bundle import stage_bundle

    work = tmp_path / "package"
    stage_bundle(work, version="test", skip_build=True,
                 agent_binary=Path(__file__).resolve().parents[1] / "project-versions.json")
    monkeypatch.setattr(patch, "SCRIPT", work / "device_agent/scripts/qml_patch.sh")
    pages = work / "device_agent/qml"
    assert not (pages / "C300XSettings.qml").exists()
    station.ok("apply", C300X_QML_SOURCE_DIR=str(pages))
    settings = (pages / "C300XSettings.qml").read_bytes()
    assert (station.gui / "C300XSettings.qml").read_bytes() == settings
    assert (station.gui / "js/c300x_maintenance.js").read_bytes() == (pages / "js/c300x_maintenance.js").read_bytes()
    assert settings[len(settings) // 2:len(settings) // 2 + 80] not in b"".join(
        path.read_bytes() for path in kept(station.overlay))
    written = (pages / "C300XSettings.qml").stat().st_mtime_ns
    station.ok("restore", C300X_QML_SOURCE_DIR=str(pages))
    station.ok("apply", C300X_QML_SOURCE_DIR=str(pages))
    assert (pages / "C300XSettings.qml").stat().st_mtime_ns == written

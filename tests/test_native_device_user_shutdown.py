"""Real label writes, stubbed native writes and GUI, temporary files only."""

import json
import os
import subprocess
import time

import pytest
import qml_standins as standins
from overlay_lab import overlay_env, snapshot, startup_env
from test_native_device_user_routes import route_binary as route_binary
from test_qml_patch_script import (
    SCRIPT,
    SOURCE_DIR,
    _run_qml_patch_raw,
    _write_original_gui,
)


def wait_for(path, process):
    deadline = time.monotonic() + 5
    while not path.exists():
        assert process.poll() is None, "route exited before the script reached its probe"
        assert time.monotonic() < deadline, "script did not reach its probe"
        time.sleep(0.01)


def label_env(tmp_path, *, succeeds_on, hold_on):
    gui, backup = tmp_path / "gui", tmp_path / "backup"
    gui.mkdir()
    _write_original_gui(gui)
    env, observations = startup_env(tmp_path, succeeds_on=succeeds_on)
    commands = tmp_path / "startup-commands"
    pidof = commands / "pidof"
    probe = pidof.read_text().removeprefix("#!/bin/sh\n")
    pidof.write_text(
        '#!/bin/sh\n'
        # Once only: a step repeated after the agent's SIGTERM is not held again.
        'if [ "$(cat "$C300X_TEST_OBSERVATIONS/count")" = "$C300X_TEST_HOLD_ON" ] && '
        '[ ! -e "$C300X_TEST_OBSERVATIONS/held" ]; then\n'
        '  touch "$C300X_TEST_OBSERVATIONS/held"\n'
        '  while [ ! -e "$C300X_TEST_OBSERVATIONS/release" ]; do sleep 0.02; done\n'
        'fi\n' + probe
    )
    env.update({
        "C300X_TEST_HOLD_ON": str(hold_on),
        **overlay_env(backup), "C300X_QML_GUI_DIR": str(gui),
        "C300X_QML_SOURCE_DIR": str(SOURCE_DIR),
        "C300X_QML_GUI_ROOT": str(tmp_path), "C300X_QML_STAGING_DIR": str(tmp_path / "stage"),
        "C300X_QML_PAGE_TABLE": str(standins.write_page_table(tmp_path)),
        "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1",
    })
    return gui, backup, env, observations


@pytest.mark.parametrize("operation", ["ensure", "restore"])
@pytest.mark.parametrize("succeeds_on,hold_on", [(1, 1), (2, 1), (2, 2)])
def test_label_shutdown_ends_the_write_by_its_rollback(route_binary, tmp_path, operation, succeeds_on, hold_on):
    """Agent shutdown during the label write (in the GUI restart of the write,
    or of its own rollback): one SIGTERM for the script, whose trap puts the
    files back. The agent waits for that, not for a
    script that hangs, and never kills the write half-way."""

    gui, backup, env, observations = label_env(tmp_path, succeeds_on=succeeds_on, hold_on=hold_on)
    if operation == "restore":
        _run_qml_patch_raw(tmp_path, gui, backup, "media-user-label-apply").check_returncode()
    before = snapshot(gui)
    process = subprocess.Popen([str(route_binary), "transaction", str(SCRIPT), operation],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               env={**os.environ, **env})
    try:
        wait_for(observations / "held", process)
        process.terminate()
        # The held command is never released: the shutdown does not depend on it.
        stdout, stderr = process.communicate(timeout=14)
        assert process.returncode == 0, stderr
        # No write recorded, routing not restored, request closed without an answer.
        assert json.loads(stdout) == {"writes": 0, "restored": 0, "status": 0}
        assert snapshot(gui) == before
        assert snapshot(observations / "2") == before
        assert not (tmp_path / "stage").exists()
    finally:
        (observations / "release").touch()
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=5)


def test_label_write_has_no_ten_second_kill_deadline(route_binary, tmp_path):
    """The label write is not the 10 s read job: after ten seconds the script
    is alive, and it then finishes on its own (here: a
    failed GUI start, its rollback, and the route's 500)."""

    gui, _, env, observations = label_env(tmp_path, succeeds_on=2, hold_on=1)
    before = snapshot(gui)
    process = subprocess.Popen([str(route_binary), "transaction", str(SCRIPT), "ensure"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               env={**os.environ, **env})
    try:
        wait_for(observations / "held", process)
        time.sleep(10.2)
        assert process.poll() is None
        (observations / "release").touch()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, stderr
        assert json.loads(stdout) == {"writes": 0, "restored": 0, "status": 500}
        assert snapshot(gui) == before
    finally:
        (observations / "release").touch()
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=5)

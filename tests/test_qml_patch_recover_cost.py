"""What the `recover` run at every agent start costs on a Qt 4 station.

The agent starts `qml_patch.sh recover` at each start and reads no answer
(native_agent/src/qml_recovery.c). On 1.7.19 and 2.0.2 the full status after
it was 47 grep processes for nothing, while the vendor display starts too.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from test_qml_patch_script import (
    _run_qml_patch,
    _run_qml_patch_raw,
    _write_original_gui,
)


def _counted(tmp_path: Path, gui: Path, backup: Path, action: str) -> tuple[dict, int]:
    shim = tmp_path / "counting-tools"
    shim.mkdir(exist_ok=True)
    log = tmp_path / "grep-calls"
    log.write_text("")
    (shim / "grep").write_text(f'#!/bin/sh\necho x >> "{log}"\nexec "{shutil.which("grep")}" "$@"\n')
    (shim / "grep").chmod(0o700)
    env = {"PATH": str(shim) + os.pathsep + os.environ["PATH"]}
    result = _run_qml_patch_raw(tmp_path, gui, backup, action, env_overrides=env)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout), len(log.read_text().splitlines())


def test_recover_on_qt4_computes_no_status(tmp_path: Path) -> None:
    gui, backup = tmp_path / "gui", tmp_path / "backup"
    gui.mkdir()
    _write_original_gui(gui)
    assert _run_qml_patch(tmp_path, gui, backup, "apply")["state"] == "patched"

    status, status_greps = _counted(tmp_path, gui, backup, "status")
    assert status["state"] == "patched" and status_greps > 20
    recovered, recover_greps = _counted(tmp_path, gui, backup, "recover")
    assert recovered == {"ok": True, "available": True}
    assert recover_greps == 0

"""Request counts of the display pages, measured on the files as installed.

Each test patches a stand-in skin with the real patch script and then runs the
generated home page functions and the real display libraries in node against a
counting XMLHttpRequest. Nothing here talks to a station.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_qml_patch_script import ROOT, _run_qml_patch, _write_original_gui

HARNESS = ROOT / "tests/qml/display_load.cjs"
LAYOUTS = pytest.mark.parametrize("layout", ["1", "0"], ids=["stock", "side_by_side"])


def _measure(tmp_path: Path, layout: str, scenario: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    _run_qml_patch(
        tmp_path, gui, tmp_path / "backup", "apply",
        env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": layout},
    )
    result = subprocess.run(
        [node, str(HARNESS), str(gui), scenario],
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@LAYOUTS
def test_return_to_home_reads_each_count_once(tmp_path: Path, layout: str) -> None:
    # The vendor TabView calls aboutToShow() and then sets visible; a refresh
    # in both sent each unread read twice and dropped the first answers.
    counts = _measure(tmp_path, layout, "home-return")
    assert counts == {"messages": 1, "memos": 1, "state": 1, "events": 1, "total": 4}

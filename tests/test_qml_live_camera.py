"""The live camera view of the Home Assistant display page (Classe 300X, firmware 1.7.19 and 2.0.2)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_live_camera_view_follows_the_agent() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    result = subprocess.run([node, str(ROOT / "tests/qml/live_camera.cjs")], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "live camera view: ok" in result.stdout

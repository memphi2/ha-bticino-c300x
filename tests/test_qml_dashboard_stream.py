"""The HA dashboard page of the Home Assistant display page (Classe 300X, firmware 1.7.19 and 2.0.2)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_the_ha_dashboard_page_shows_the_still_and_plays_the_stream_in_its_content_area() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    result = subprocess.run([node, str(ROOT / "tests/qml/dashboard_stream.cjs")], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "HA dashboard page: ok" in result.stdout

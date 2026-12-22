"""The documentation pictures of the display pages can be made from the sources."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/render_display_pictures.py"
PICTURES = ROOT / "docs/images/readme"


def _names() -> set[str]:
    spec = importlib.util.spec_from_file_location("render_display_pictures", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {name for name, _page, _steps in module.PICTURES}


def test_script_makes_every_display_picture() -> None:
    assert {path.stem for path in PICTURES.glob("display-*.webp")} == _names()


def test_every_image_a_page_asks_for_has_a_stand_in() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    pages = "".join(path.read_text(encoding="utf-8") for path in (ROOT / "device_qml").glob("*.qml"))
    wanted = set(re.findall(r"images/[\w/-]+\.svg", pages))
    assert wanted
    assert sorted(name for name in wanted if f'"{name}"' not in script) == []


def test_pictures_render_without_a_problem(tmp_path: Path) -> None:
    for module in ("PyQt5", "PIL", "homeassistant"):
        if importlib.util.find_spec(module) is None:
            pytest.skip(f"{module} is not installed")
    result = subprocess.run([sys.executable, str(SCRIPT), "--output", str(tmp_path)],
                            capture_output=True, text=True, timeout=120, check=False)
    if "the font is" in result.stderr:
        pytest.skip("the font Ubuntu is not installed")
    assert result.returncode == 0, result.stderr
    assert {path.stem for path in tmp_path.glob("*.webp")} == _names()

"""Every **Configure > …** path in the user documentation follows the real options menus."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEPS = json.loads((ROOT / "custom_components/bticino_c300x/translations/en.json").read_text(encoding="utf-8"))[
    "options"
]["step"]
PAGES = [*sorted((ROOT / "docs").rglob("*.md")), ROOT / "README.md", ROOT / ".github/release-notes/v4.0.0.md"]


def broken_step(segments: list[str], c100x: bool) -> str | None:
    step = "init"
    for segment in segments:
        menu = STEPS.get(step, {}).get("menu_options")
        if not menu:
            return None  # A form: the rest names its fields and sections.
        key = next((key for key, label in menu.items() if label == segment), None)
        if key is None:
            return f"{segment!r} is not in the {step!r} menu"
        step = f"{key}_c100x" if c100x and f"{key}_c100x" in STEPS else key
    return None


def test_documented_menu_paths_exist() -> None:
    broken = []
    for page in PAGES:
        text = re.sub(r"\s+", " ", page.read_text(encoding="utf-8"))
        for path in re.findall(r"\*\*Configure > ([^*]+)\*\*", text):
            problem = broken_step([part.strip() for part in path.split(">")], "classe-100x" in page.parts)
            if problem:
                broken.append(f"{page.relative_to(ROOT)}: Configure > {path}: {problem}")
        # Paths written from the Display menu on, with > or →.
        for path in re.findall(r"\*\*(Display [>→] [^*]+)\*\*", text):
            problem = broken_step([part.strip() for part in re.split("[>→]", path)], "classe-100x" in page.parts)
            if problem:
                broken.append(f"{page.relative_to(ROOT)}: {path}: {problem}")
    assert broken == []


def test_a_wrong_menu_name_is_found() -> None:
    assert broken_step(["Doors and lights", "Entrance assignments"], False) is not None
    assert broken_step(["Doors and lights", "Buttons by entrance"], False) is None
    assert broken_step(["Display", "Tiles"], False) is not None
    assert broken_step(["Display", "Smart Home"], False) is None

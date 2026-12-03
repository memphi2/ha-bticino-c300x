"""Every shell function of the display patch script is used.

The script is copied to the station and parsed by its shell on every call.
Functions are only ever called by their literal name (also when the name is
handed to run_write_action or finish_step), so a function whose name appears
once, at its definition, is dead.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "native_agent" / "scripts" / "qml_patch.sh"


def test_no_shell_function_of_the_patch_script_is_uncalled() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert "eval " not in text, "names built at run time would hide a call from this test"
    names = re.findall(r"^([a-z_][a-z_0-9]*)\(\) \{$", text, re.M)
    assert len(names) > 100
    uncalled = [name for name in names
                if len(re.findall(rf"(?<![A-Za-z_0-9]){name}(?![A-Za-z_0-9])", text)) < 2]
    assert uncalled == []

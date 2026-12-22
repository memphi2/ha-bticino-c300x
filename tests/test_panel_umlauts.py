"""German panel texts use real umlauts, matching what Home Assistant sends."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "bticino_c300x"

# Stems of German words that were once spelt with ASCII stand-ins.
STAND_INS = re.compile(
    r"zurueck|bestaetig|ausloes|verfueg|aufloes|drueck|ganztaegig|hoere|entitaet"
    r"|hinzufueg|naechst|lautstaerk|vollstaendig|aender|oeffn|\btuer\b|bewoelkt"
    r"|erhoeh|rueck|waerme|waerts|eintraeg|geraet|aussenstelle",
    re.IGNORECASE,
)
C_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')


def test_panel_c_strings_use_umlauts():
    found = [
        f"{path.name}: {literal}"
        for path in sorted((ROOT / "panel").glob("*.[ch]"))
        for literal in C_STRING.findall(path.read_text(encoding="utf-8"))
        if STAND_INS.search(literal)
    ]
    assert not found


def test_panel_python_texts_use_umlauts():
    paths = [*sorted(INTEGRATION.glob("panel_*.py")), INTEGRATION / "smart_home.py"]
    found = [
        f"{path.name}:{node.lineno}: {node.value}"
        for path in paths
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and STAND_INS.search(node.value)
    ]
    assert not found


def test_umlauts_never_lengthen_a_text():
    # A protocol field or C buffer sized for the old spelling still fits.
    stand_ins = ("ae", "oe", "ue", "Ae", "Oe", "Ue", "ss")
    for umlaut, stand_in in zip("äöüÄÖÜß", stand_ins, strict=True):
        assert len(umlaut.encode()) == len(stand_in)

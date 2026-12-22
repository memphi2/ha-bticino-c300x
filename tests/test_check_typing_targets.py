"""The typing gate only names files that exist."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _strict_targets() -> tuple[str, ...]:
    tree = ast.parse((ROOT / "scripts/check_typing.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "STRICT_TARGETS"
            for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            assert isinstance(value, tuple)
            return value
    raise AssertionError("STRICT_TARGETS not found")


def test_every_strict_typing_target_exists() -> None:
    missing = [target for target in _strict_targets() if not (ROOT / target).exists()]

    assert missing == []


def test_panel_modules_reach_mypy(monkeypatch):
    from scripts import check_typing

    monkeypatch.chdir(ROOT)
    calls = []

    def record(args, *, check):
        import subprocess

        calls.append(args)
        return subprocess.CompletedProcess(args, 1 if "custom_components/bticino_c300x/panel_session.py" in args else 0)

    monkeypatch.setattr(check_typing.subprocess, "run", record)
    assert check_typing.main() == 1
    assert "--strict" in calls[0]
    for pattern in ("*panel*.py", "smart_home*.py"):
        for path in (ROOT / "custom_components/bticino_c300x").glob(pattern):
            assert sum(str(path.relative_to(ROOT)) in args for args in calls) == 1


def test_every_integration_module_outside_the_panel_is_strict() -> None:
    component = ROOT / "custom_components/bticino_c300x"
    targets = _strict_targets()
    unchecked = []
    for path in sorted(component.rglob("*.py")):
        if path.parent == component and ("panel" in path.stem or path.stem.startswith("smart_home")):
            continue
        relative = str(path.relative_to(ROOT))
        if not any(relative == target or relative.startswith(f"{target}/") for target in targets):
            unchecked.append(relative)

    assert unchecked == []

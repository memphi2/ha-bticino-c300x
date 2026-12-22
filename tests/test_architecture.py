"""Guard the read-only display boundary without importing Home Assistant."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x"


def test_display_and_command_modules_have_one_way_dependencies():
    for module in ("dashboard", "dashboard_config", "alarm_state", "executor"):
        tree = ast.parse((ROOT / f"{module}.py").read_text())
        imports = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level == 1
        }
        assert "executor" not in imports
        if module != "dashboard":
            assert "dashboard" not in imports


def test_display_builders_cannot_dispatch_commands_directly():
    for module in ("dashboard", "dashboard_config", "alarm_state"):
        tree = ast.parse((ROOT / f"{module}.py").read_text())
        calls = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        assert not calls & {
            "async_call",
            "async_fire",
            "async_unlock_door",
            "async_stair_light",
        }


def _relative_imports(module: str, *, nested: bool) -> set[str]:
    tree = ast.parse((ROOT / f"{module}.py").read_text())
    nodes = ast.walk(tree) if nested else iter(tree.body)
    return {node.module for node in nodes if isinstance(node, ast.ImportFrom) and node.level == 1}


def test_the_repairs_and_the_display_setting_do_not_import_the_diagnostics_back():
    """The diagnostics update both; a reader of their state lives in a leaf module."""

    for module in ("repair_issues", "display_patch_sync"):
        assert "agent_diagnostics" not in _relative_imports(module, nested=True)
    for module in ("agent_diagnostics", "media_watchdog", "qml_status_watch"):
        assert "repair_issues" in _relative_imports(module, nested=False), module


def test_the_display_notifications_schedule_the_wake_up_without_the_runtime_manager():
    assert "runtime_manager" not in _relative_imports("display_notifications", nested=True)
    assert "display_bridge_notify" in _relative_imports("display_notifications", nested=False)


def _package_imports() -> tuple[dict[str, set[str]], list[tuple[str, int, str]]]:
    """Module-level package imports of every module, and the imports inside functions.

    Imports under ``if TYPE_CHECKING:`` do not run and are left out.
    """

    files = {
        ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__"): path
        for path in ROOT.rglob("*.py")
    }

    def targets(module: str, node: ast.ImportFrom, package: bool) -> set[str]:
        base = module.split(".") if module else []
        if not package:
            base = base[:-1]
        base = base[: len(base) - (node.level - 1)]
        stem = ".".join([*base, *([node.module] if node.module else [])])
        found = {stem} if node.module and stem in files else set()
        for alias in node.names:
            name = f"{stem}.{alias.name}".strip(".")
            if name in files:
                found.add(name)
        return found

    def type_checking(node: ast.If) -> bool:
        test = node.test
        return getattr(test, "id", None) == "TYPE_CHECKING" or getattr(test, "attr", None) == "TYPE_CHECKING"

    graph: dict[str, set[str]] = {}
    nested: list[tuple[str, int, str]] = []
    for module, path in files.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        package = path.name == "__init__.py"
        edges: set[str] = set()

        def top(body: list[ast.stmt], module: str = module, package: bool = package, edges: set[str] = edges) -> None:
            for node in body:
                if isinstance(node, ast.ImportFrom) and node.level:
                    edges.update(targets(module, node, package))
                elif isinstance(node, ast.If) and not type_checking(node):
                    top(node.body)
                    top(node.orelse)
                elif isinstance(node, ast.Try):
                    for block in (node.body, *(handler.body for handler in node.handlers), node.orelse, node.finalbody):
                        top(block)

        top(tree.body)
        graph[module] = edges
        for function in ast.walk(tree):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(function):
                    if isinstance(node, ast.ImportFrom) and node.level:
                        nested.extend((module, node.lineno, target) for target in targets(module, node, package))
    return graph, nested


def _reachable(graph: dict[str, set[str]], start: str) -> set[str]:
    seen: set[str] = set()
    todo = [start]
    while todo:
        for target in graph.get(todo.pop(), ()):
            if target not in seen:
                seen.add(target)
                todo.append(target)
    return seen


def test_the_module_level_imports_form_no_cycle():
    """An import moved from a function to the top of its module must not close a cycle."""

    graph, _ = _package_imports()
    cycles = sorted(module for module in graph if module in _reachable(graph, module))
    assert cycles == []


# Imports inside a function that would close a cycle at module level. Each is
# a debt: a small helper in a leaf module resolves it. The list only shrinks.
_KNOWN_CYCLE_CLOSING_IMPORTS = {
    ("capture_transcript", "snapshots"),
    ("dashboard_energy_consumers", "dashboard_energy"),
    ("dashboard_images", "dashboard_config"),
    ("scoped_media_index", "media_history_scoped"),
    ("snapshot_capture", "camera_media.ring_snapshot"),
    ("visitor_journal", "snapshots"),
}


def test_no_new_import_inside_a_function_hides_a_cycle():
    graph, nested = _package_imports()
    closing = {
        (module, target) for module, _line, target in nested
        if target != module and module in _reachable(graph, target)
    }
    assert closing == _KNOWN_CYCLE_CLOSING_IMPORTS


def test_the_media_setting_has_one_reader():
    """Whether Home Assistant video and audio is on is read only through entry_video_enabled."""

    readers = sorted(
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*.py")
        if path.name != "entry_config.py"
        and any(
            isinstance(node, ast.Call) and getattr(node.func, "id", None) == "entry_config_value"
            and any(getattr(arg, "id", None) == "CONF_VIDEO_ENABLED" for arg in node.args)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        )
    )
    assert readers == []


def test_the_stair_light_form_default_is_written_once():
    """The fallback of a stored stair light address part lives next to its parser."""

    definers = sorted(
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*.py")
        if any(
            isinstance(node, ast.FunctionDef)
            and "stair_light_part" in node.name and node.name != "normalize_stair_light_part"
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        )
    )
    assert definers == ["activation_address.py"]

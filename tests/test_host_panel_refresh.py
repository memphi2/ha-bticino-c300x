"""Panel tests run the host panel built from the current panel/ sources."""

from unittest.mock import patch

from tests import conftest


def test_runs_with_panel_tests_rebuild_the_host_panel(tmp_path, monkeypatch):
    (tmp_path / "lvgl" / ".git").mkdir(parents=True)
    monkeypatch.setenv("C300X_PANEL_CACHE", str(tmp_path))
    monkeypatch.setenv("C300X_PANEL_LVGL", str(tmp_path / "lvgl"))
    for args, built in (([], True), (["tests"], True), (["tests/test_panel_design.py::test_x", "-n", "2"], True),
                        (["tests/test_privacy_security.py"], False)):
        with patch.object(conftest.subprocess, "run") as run:
            conftest._refresh_host_panel(args)
        assert run.called is built, args
        if built:
            command = run.call_args.args[0]
            assert command[:2] == ["make", "-s"] and command[-1] == "dev"
            assert f"CACHE={tmp_path}" in command and f"LVGL={tmp_path / 'lvgl'}" in command

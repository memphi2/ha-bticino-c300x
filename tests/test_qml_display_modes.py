"""Display profiles share the station hooks but install different page sets."""

from pathlib import Path

import pytest
from overlay_lab import snapshot, startup_env
from test_qml_patch_script import (
    _copy_source_tree,
    _run_qml_patch,
    _run_qml_patch_raw,
    _write_original_gui,
)

SHARED = {
    "C300XRingerControl.qml", "js/c300x_ringer.js", "C300XSettings.qml",
    "js/c300x_maintenance.js", "C300XAlerts.qml", "js/c300x_alerts.js",
    "js/c300x_ha.js", "js/c300x_i18n.js", "js/c300x_memos.js",
}


def test_unchanged_app_rebuilds_old_background_links_once(tmp_path: Path) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    folder = gui / "images/background"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "home.jpg").write_bytes(b"original")

    def apply() -> None:
        _run_qml_patch(tmp_path, gui, tmp_path / "backups", "apply",
                       env_overrides={"C300X_QML_DISPLAY_MODE": "app"})

    apply()
    stock = folder.resolve()
    assert folder.is_symlink()
    folder.unlink()
    folder.mkdir()
    (folder / "home.jpg").symlink_to(stock / "home.jpg")
    apply()
    assert not (folder / "home.jpg").is_symlink()
    assert (folder / "home.jpg").samefile(stock / "home.jpg")
    before = gui.stat().st_ino
    apply()
    assert gui.stat().st_ino == before


@pytest.mark.parametrize("layout", ["0", "1"])
def test_switch_profiles_and_reapply(tmp_path: Path, layout: str) -> None:
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    original = snapshot(gui)

    def run(action: str, **env: str) -> dict[str, object]:
        return _run_qml_patch(tmp_path, gui, tmp_path / "backups", action,
                              env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": layout, **env})

    assert run("apply")["display_mode"] == "qml"
    full = snapshot(gui)
    for mode in ("app", "renderer"):
        assert run("apply", C300X_QML_DISPLAY_MODE=mode)["patched"] is True
        slim = snapshot(gui)
        assert slim.keys() - original.keys() == SHARED | ({"C300XRenderer.qml"} if mode == "renderer" else set())
        main = (gui / "MainApp.qml").read_text()
        home = (gui / "HomePage.qml").read_text()
        assert "alarmPage" not in main + home
        assert "eventManager.c300xCallActive || eventManager.c300xRinging" in main
        if mode == "app":
            assert "haPage" not in main + home
            assert "c300xPanel.open(false, true)" in home and "c300xPanel.open(false)" in home
            assert "HAConfig.openPanel(c300xPanel, alert, alarm)" in home
            assert "target: global.hardwareKeys" in home
            assert "code !== HwKeys.Autoswitching" in home
            assert home.count('"/ui/panel/camera"') == 1
            assert "onPanelRequested: homePage.c300xOpenPanel(true)" in main
        else:
            assert 'sourceUrl: "C300XRenderer.qml"' in main
            assert "property bool rendererAlarm: false" in main
            assert "c300xAlerts.showAllowedSmartHome()" in main
            assert "c300xPanel" not in home
            assert home.count("tabView.activateTab(haPage)") == 2
            for button, value in (("alarmButton", "true"), ("haButton", "false")):
                body = home.split(f'objectName: "{button}"')[1].split("tabView.activateTab")[0]
                assert f"c300xDisplayPreferences.rendererAlarm = {value}" in body
        assert run("status")["display_mode"] == mode
        assert run("apply")["changed_files"] == 0
        assert snapshot(gui) == slim
    assert run("apply", C300X_QML_DISPLAY_MODE="qml")["display_mode"] == "qml"
    assert snapshot(gui) == full
    run("apply", C300X_QML_DISPLAY_MODE="renderer")
    assert run("restore")["display_mode"] is None
    assert snapshot(gui).keys() - original.keys() == {"C300XRingerControl.qml", "js/c300x_ringer.js"}


def test_bad_mode_missing_renderer_and_failed_start_leave_app_in_place(tmp_path: Path) -> None:
    gui, backup, source = tmp_path / "gui", tmp_path / "backup", tmp_path / "source"
    gui.mkdir()
    _write_original_gui(gui)
    _copy_source_tree(source)
    _run_qml_patch(tmp_path, gui, backup, "apply", env_overrides={"C300X_QML_DISPLAY_MODE": "app"})
    before = snapshot(gui)
    for mode in ("unknown", "renderer"):
        result = _run_qml_patch_raw(tmp_path, gui, backup, "apply", source_dir=source,
                                    env_overrides={"C300X_QML_DISPLAY_MODE": mode})
        assert result.returncode != 0
        assert snapshot(gui) == before
    env, observations = startup_env(tmp_path)
    result = _run_qml_patch_raw(tmp_path, gui, backup, "apply",
                                env_overrides={**env, "C300X_QML_DISPLAY_MODE": "renderer"})
    assert "reload_failed" in result.stdout
    assert (observations / "1/C300XRenderer.qml").is_file()
    assert snapshot(gui) == before
    assert _run_qml_patch(tmp_path, gui, backup, "status")["display_mode"] == "app"

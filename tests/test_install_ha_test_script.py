"""Copy failures must stop installation before pruning or reporting success."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from wlan_package_fixture import wlan_checkout


@pytest.mark.parametrize("source", ["workspace", "release"])
def test_prepare_ha_test_source_includes_verified_wlan_sibling(tmp_path, monkeypatch, source):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    root = wlan_checkout(tmp_path, monkeypatch)
    (root / "scripts").mkdir()
    shutil.copyfile(scripts / "wlan_filter_package.py", root / "scripts/wlan_filter_package.py")
    # A stand-in for the panel packager: it stages what the build lock approves.
    (root / "scripts/panel_package.py").write_text(
        "import sys, pathlib\n"
        "target = pathlib.Path(sys.argv[1]) / 'device_agent'\n"
        "(target / 'c300x-panel').write_bytes(b'panel')\n"
        "(target / 'PANEL_NOTICES').write_text('notices')\n"
    )
    component = root / "custom_components/bticino_c300x"
    package = root / ".release/package"
    for path in (component, package):
        (path / "device_agent").mkdir(parents=True)
        (path / "device_agent/bundle.json").write_text("{}")
    build = root / "wlan_filter/build"
    if source == "release":
        shutil.copytree(root / "wlan_filter", package / "wlan_filter", ignore=shutil.ignore_patterns("build"))
        for module in build.iterdir():
            module.rename(package / "wlan_filter" / module.name)
        build.rmdir()
    # Run only preparation, never the installer or its target discovery.
    script = (scripts / "install_ha_test.sh").read_text()
    prepare = script[script.index("prepare_install_source() {"):script.index("\nprepare_install_source\n")]
    env = {
        **os.environ, "ROOT_DIR": str(root), "SOURCE_DIR": str(component),
        "PACKAGE_DEVICE_AGENT_DIR": str(package / "device_agent"), "TMPDIR": str(tmp_path),
        "C300X_INSTALL_DEVICE_AGENT_SOURCE": source, "C300X_INSTALL_STAGE_AGENT_BUNDLE": "0",
    }
    result = subprocess.run(
        ["bash", "-c", 'set -euo pipefail\n' + prepare + '\nprepare_install_source\necho "$INSTALL_SOURCE_DIR"'],
        env=env, capture_output=True, text=True, check=True,
    )
    staged = Path(result.stdout.strip())
    assert len(list((staged / "wlan_filter").glob("*.ko"))) == 3
    assert not list((staged / "device_agent").rglob("*.ko"))
    # The panel comes with the workspace bundle; a release package already carries it.
    assert (staged / "device_agent/c300x-panel").exists() is (source == "workspace")
    assert not (component / "wlan_filter").exists()
    for path in (root / "wlan_filter").iterdir():
        if path.is_dir():
            continue
        assert (staged / "wlan_filter" / path.name).read_bytes() == path.read_bytes()


def test_direct_copy_failure_does_not_prune(tmp_path):
    script = (Path(__file__).resolve().parents[1] / "scripts/install_ha_test.sh").read_text()
    function = script[script.index("direct_copy_tree() {"):]
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "alarm_state.py").write_text("_commands_with_alarmo_readiness")
    (source / "camera.py").write_text("new")
    (target / "old.py").write_text("keep until successful copy")
    environment = {**os.environ, "INSTALL_SOURCE_DIR": str(source), "TARGET_DIR": str(target)}
    result = subprocess.run(
        ["bash", "-c", 'set -euo pipefail\ncp() { return 1; }\ngio_copy_tree() { echo unexpected-fallback; }\n' + function],
        env=environment, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "Installed" not in result.stdout
    assert "unexpected-fallback" not in result.stdout
    assert "installation is incomplete" in result.stderr
    assert (target / "old.py").exists()

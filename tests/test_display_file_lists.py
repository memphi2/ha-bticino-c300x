"""Every place that lists the display files names the same ones."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def test_every_list_of_the_display_files_names_the_same_files() -> None:
    from device_file_strip import DEVICE_SOURCE_FILES, EMBEDDED_SETTINGS

    from custom_components.bticino_c300x.device_installer import DISPLAY_FILES

    expected = set(DISPLAY_FILES)
    assert len(expected) == len(DISPLAY_FILES)
    standalone = expected.copy()
    expected.update(EMBEDDED_SETTINGS)
    assert set(DEVICE_SOURCE_FILES) == expected

    script = (ROOT / "native_agent/scripts/qml_patch.sh").read_text()
    generated = re.search(r'^GENERATED_FEATURE_FILES="([^"]+)"$', script, re.M)
    assert generated is not None
    shared = re.search(r'^SHARED_FEATURE_FILES="([^"]+)"$', script, re.M)
    assert shared is not None
    assert set(shared.group(1).split()) < set(generated.group(1).split())
    assert "C300XRenderer.qml" in set(generated.group(1).split()) - set(shared.group(1).split())
    core = re.search(r'^CORE_PATCH_FILES="([^"]+)"$', script, re.M)
    assert core is not None
    # The stock EventManager is patched, never shipped in the bundle.
    assert set(generated.group(1).split()) | (set(core.group(1).split()) - {"EventManager.qml"}) == expected

    update_paths = (ROOT / "native_agent/src/agent_update_paths.h").read_text()
    assert set(re.findall(r'"device_agent/qml/([^"]+)"', update_paths)) == standalone | {"c100x_bundle.sh"}

    installer = (ROOT / "scripts/install_c300x_device.sh").read_text()
    assert set(re.findall(r'"\$QML_STAGE_DIR/([^"]+)"', installer)) == expected

    repo_files = (ROOT / "scripts/check_repo.py").read_text()
    assert set(re.findall(r'"device_qml/([^"]+\.(?:qml|js))"', repo_files)) | {
        "C300XRingerControl.qml"
    } >= expected
    assert {path.relative_to(ROOT / "device_qml").as_posix()
            for path in (ROOT / "device_qml").rglob("*") if path.suffix in {".qml", ".js"}
            and path.relative_to(ROOT / "device_qml").parts[0] != "c100x"} == expected


def test_c100x_templates_are_all_present_in_the_generated_adapter(tmp_path: Path) -> None:
    from c100x_qml_builder import build
    from device_file_strip import STRIPPED_SUFFIXES, strip_device_source

    destination = tmp_path / "adapter"
    build(destination)
    source = ROOT / "device_qml/c100x"
    templates = [path for path in source.rglob("*") if path.is_file()]
    assert templates
    for path in templates:
        expected = (strip_device_source(path.read_text(), name=path.name).encode()
                    if path.suffix in STRIPPED_SUFFIXES else path.read_bytes())
        assert (destination / path.relative_to(source)).read_bytes() == expected


def test_renderer_is_delivered_with_the_patch_not_a_new_file_set_path(tmp_path: Path) -> None:
    from device_file_strip import strip_device_source
    from stage_device_agent_bundle import _embed_settings

    script = tmp_path / "qml_patch.sh"
    script.write_bytes((ROOT / "native_agent/scripts/qml_patch.sh").read_bytes())
    _embed_settings(script)
    name = "C300XRenderer.qml"
    source = strip_device_source((ROOT / "device_qml" / name).read_text(), name=name)
    assert source.strip() in script.read_text()
    assert name not in (ROOT / "native_agent/src/agent_update_paths.h").read_text()


def test_manual_installer_preserves_javascript_subdirectory() -> None:
    source = (ROOT / "scripts/install_c300x_device.sh").read_text()
    groups = re.findall(r'scp_cmd \\\n(.*?)"\$REMOTE:\$REMOTE_DIR/qml/([^\"]*)"', source, re.S)
    assert len(groups) == 2
    for body, destination in groups:
        files = re.findall(r'"\$QML_STAGE_DIR/([^\"]+)"', body)
        assert files
        assert all(Path(name).parent == Path(destination or ".")
                   for name in files)

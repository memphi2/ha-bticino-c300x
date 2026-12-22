"""Compact C100X payload delivery and real disk transactions, without a GUI."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_native_agent_update_legacy_bootstrap import _compile_updater

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import c100x_bundle_builder as payload  # noqa: E402
import c100x_qml_builder as qml  # noqa: E402
import stage_device_agent_bundle as stager  # noqa: E402


def test_builder_rejects_stale_output_without_removing_unrelated_files(tmp_path):
    output = tmp_path / "adapter"
    output.mkdir()
    stale = output / "DeletedPage.qml"
    stale.write_text("user or retired source")
    with pytest.raises(ValueError, match="fresh empty"):
        qml.build(output)
    assert stale.read_text() == "user or retired source"
    assert list(output.iterdir()) == [stale]
    alias = tmp_path / "alias"
    alias.symlink_to(output, target_is_directory=True)
    with pytest.raises(ValueError, match="fresh empty"):
        qml.build(alias)


@pytest.fixture(scope="module")
def updaters(tmp_path_factory):
    directory = tmp_path_factory.mktemp("c100x-payload-updaters")
    # Actual fixed file-set-6 updater, including its 8192-byte manifest reader.
    old = _compile_updater(directory, False, False, release="compact")
    current_root = directory / "new"
    current_root.mkdir()
    current = _compile_updater(current_root, False, False)
    return old, current


@pytest.mark.parametrize("damage", [None, "missing", "corrupt"])
def test_actual_old_reader_bootstraps_compact_payload(tmp_path, updaters, damage):
    agent = tmp_path / "agent"
    (agent / "qml").mkdir(parents=True)
    unrelated = agent / "qml/user.qml"
    unrelated.write_text("keep unrelated file")
    stage = agent / ".update"
    binary = tmp_path / "not-executed"
    binary.write_bytes(b"test native binary never executed")
    stager.stage_bundle(stage, version="test", skip_build=True, agent_binary=binary)
    manifest = stage / "device_agent/bundle.json"
    document = json.loads(manifest.read_bytes())
    assert len(manifest.read_bytes()) < 8192
    assert document["update_file_set_version"] == 7
    entries = [item for item in document["files"] if "c100x" in item["path"]]
    assert len(entries) == 1 and entries[0]["path"] == payload.MEMBER
    source = stage / payload.MEMBER
    expected = source.read_bytes()
    target = agent / "qml/c100x_bundle.sh"

    def apply(updater, success):
        result = subprocess.run([str(updater), str(agent), str(manifest), str(int(success))],
                                capture_output=True, text=True, timeout=20,
                                env={**os.environ, "C100X_TEST_MODEL": "1"})
        assert result.returncode == 0, result.stderr

    apply(updaters[0], True)
    assert not target.exists()  # File-set 6 cannot install this new path.
    assert (agent / "c300x-agent-native").read_bytes() == binary.read_bytes()
    if damage == "missing":
        source.unlink()
    elif damage == "corrupt":
        source.write_bytes(b"corrupt")
    apply(updaters[1], damage is None)
    if damage:
        assert not target.exists()
        source.write_bytes(expected)
        source.chmod(0o700)
        apply(updaters[1], True)
    assert target.read_bytes() == expected
    assert hashlib.sha256(expected).hexdigest() == entries[0]["sha256"]
    assert target.stat().st_mode & 0o777 == 0o700
    assert unrelated.read_text() == "keep unrelated file"
    assert not list(agent.rglob("*.update-backup"))


def test_manifest_limit_is_enforced_before_writing_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(stager, "LEGACY_MANIFEST_BUFFER_BYTES", 100)
    with pytest.raises(stager.BundleStageError, match="legacy updater buffer"):
        stager.stage_bundle(tmp_path / "stage", version="test", skip_build=True, agent_binary=ROOT / "project-versions.json")
    assert not (tmp_path / "stage/device_agent/bundle.json").exists()


def test_ssh_installer_resolves_generated_payload_and_refuses_incomplete_package(tmp_path, monkeypatch):
    from custom_components.bticino_c300x import device_installer

    stager.stage_bundle(tmp_path, version="test", skip_build=True, agent_binary=ROOT / "project-versions.json")
    monkeypatch.setattr(device_installer, "COMPONENT_DIR", tmp_path)
    bundle = device_installer._resolve_bundle("/agent")
    found = [item for item in bundle.payload_files if item.remote_path == "/agent/qml/c100x_bundle.sh"]
    assert len(found) == 1 and found[0].mode == "700"
    assert found[0].source == tmp_path / payload.MEMBER
    found[0].source.unlink()
    with pytest.raises(device_installer.C300XDeviceInstallError, match="agent_bundle_missing"):
        device_installer._resolve_bundle("/agent")

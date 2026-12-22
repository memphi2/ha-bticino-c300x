from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml
from panel_package_fixture import panel_checkout
from spdx_tools.spdx.parser.parse_anything import parse_file
from spdx_tools.spdx.validation.document_validator import (
    validate_full_spdx_document,
)
from wlan_package_fixture import wlan_checkout

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_hacs_release.py"
STAGE_SCRIPT = ROOT / "scripts" / "stage_device_agent_bundle.py"
RELEASE_ASSETS_SCRIPT = ROOT / "scripts" / "write_release_assets.py"
RELEASE_TAG_SCRIPT = ROOT / "scripts" / "check_release_tag.py"
CHECK_REPO_SCRIPT = ROOT / "scripts" / "check_repo.py"
PROJECT_VERSIONS_PATH = ROOT / "project-versions.json"
RESERVED_DEVICE_PATCH_PATHS = (
    "device_agent/patches/common.sh",
    "device_agent/patches/display_qml.sh",
    "device_agent/patches/firewall.sh",
    "device_agent/patches/legacy_mqtt.sh",
    "device_agent/patches/audio_codec.sh",
    "device_agent/patches/device_routing.sh",
)

# Scripts under scripts/ import each other and the shared manifest_version
# helper as plain top-level modules, matching how they resolve imports when
# run directly (python scripts/foo.py adds its own directory to sys.path).
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(autouse=True)
def local_metadata_environment(monkeypatch):
    # These synthetic metadata tests model local builds, even when pytest runs in CI.
    for name in ("CI", "GITHUB_ACTIONS", "C300X_VALIDATION_EVIDENCE", "C300X_VALIDATION_EVIDENCE_SHA256"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def synthetic_panel(tmp_path, monkeypatch):
    # The release needs a panel executable that matches its lock; these tests use a synthetic one.
    return panel_checkout(tmp_path, monkeypatch)


def _load_release_builder():
    spec = importlib.util.spec_from_file_location("build_hacs_release", SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_manifest_identifies_maintainer_without_claiming_an_official_quality_tier():
    manifest = json.loads((ROOT / "custom_components/bticino_c300x/manifest.json").read_text())
    assert manifest["codeowners"] == ["@memphi2"]
    assert "quality_scale" not in manifest
    readme = (ROOT / "README.md").read_text()
    assert "Self%20assessment" in readme
    assert "](docs/compliance/quality-scale.md)" in readme


def _load_bundle_stager():
    spec = importlib.util.spec_from_file_location("stage_device_agent_bundle", STAGE_SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_release_zip_is_independent_of_checkout_umask(tmp_path, monkeypatch):
    builder = _load_release_builder()
    package = tmp_path / "package"
    package.mkdir()
    monkeypatch.setattr(builder, "PACKAGE_ROOT", package)
    source = package / "manifest.json"
    source.write_text('{}\n')
    archives = []
    for mode in (0o664, 0o644, 0o600):
        source.chmod(mode)
        archive = tmp_path / f"{mode:o}.zip"
        builder._write_zip(archive)
        archives.append(archive.read_bytes())
    assert archives[0] == archives[1] == archives[2]


def test_release_zip_preserves_explicit_private_device_bundle_modes(tmp_path, monkeypatch):
    builder = _load_release_builder()
    monkeypatch.setattr(builder, "PACKAGE_ROOT", tmp_path)
    for relative, mode in (("device_agent/bundle.json", 0o600),
                           ("device_agent/scripts/remove_agent.sh", 0o700),
                           ("device_agent/qml/HomeAssistant.qml", 0o644)):
        source = tmp_path / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.touch()
        source.chmod(mode)
        assert builder._zip_info(source).external_attr >> 16 & 0o777 == mode


def _load_release_assets(*, validate_contents=False):
    spec = importlib.util.spec_from_file_location("write_release_assets", RELEASE_ASSETS_SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    if not validate_contents:
        # These metadata unit tests intentionally use small synthetic archives.
        module.validate_release_contents = lambda _path: None
    return module


def test_release_metadata_records_resolved_current_ha(monkeypatch):
    writer = _load_release_assets()
    monkeypatch.setenv("C300X_VALIDATED_CURRENT_HA_VERSION", "2026.12.2")
    evidence = writer._lts_evidence(tag="v2.2.0", native_agent_reused_from=None)
    assert evidence["current_homeassistant"] == "2026.12.2"
    assert evidence["validated_homeassistant"] == []
    assert evidence["validation_status"] == "local-unverified"
    assert evidence["validated_jobs"] == []


@pytest.mark.parametrize("version", ["", "2026.11.0b1", "2026.9.4", "latest"])
def test_release_metadata_rejects_invalid_resolved_ha(monkeypatch, version):
    writer = _load_release_assets()
    monkeypatch.setenv("C300X_VALIDATED_CURRENT_HA_VERSION", version)
    with pytest.raises(writer.ReleaseAssetError):
        writer._lts_evidence(tag="v2.2.0", native_agent_reused_from=None)


def _load_release_tag_checker():
    spec = importlib.util.spec_from_file_location("check_release_tag", RELEASE_TAG_SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("changed", [None, "manifest.json", "camera.py", "device_agent/bundle.json",
                                     "device_agent/scripts/qml_patch.sh", "unexpected.py"])
def test_release_contents_match_checkout(tmp_path, monkeypatch, changed):
    import stage_device_agent_bundle as stager
    from check_release_contents import validate_release_contents

    wlan_checkout(tmp_path, monkeypatch)
    binary = tmp_path / "agent"
    binary.write_bytes(b"synthetic-agent")
    monkeypatch.setattr(stager, "AGENT_BINARY", binary)
    builder = _load_release_builder()
    monkeypatch.setattr(builder, "PACKAGE_ROOT", tmp_path / "package")
    builder._prepare_package(builder._integration_version())
    if changed:
        target = builder.PACKAGE_ROOT / changed
        target.write_bytes(b"mismatched content")
    archive = tmp_path / "release.zip"
    builder._write_zip(archive)
    if changed:
        with pytest.raises(ValueError, match="differs from checkout"):
            validate_release_contents(archive)
    else:
        validate_release_contents(archive)


def test_release_writer_rejects_unbound_archive(tmp_path):
    writer = _load_release_assets(validate_contents=True)
    archive = tmp_path / "release.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("manifest.json", "{}")
    with pytest.raises(writer.ReleaseAssetError, match="content validation failed"):
        writer.write_release_assets(
            zip_path=archive, tag="v2.1.1", repository="example/repo",
            sha256sums_path=tmp_path / "SHA256SUMS", metadata_path=tmp_path / "metadata.json",
            sbom_path=tmp_path / "sbom.json",
        )
    assert not (tmp_path / "metadata.json").exists()


def _load_repo_checker():
    spec = importlib.util.spec_from_file_location("check_repo", CHECK_REPO_SCRIPT)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_every_script_the_bundle_stager_imports_is_a_bundle_input() -> None:
    """A helper that shapes the agent bundle must force a rebuild when it changes.

    The reviewed lock covers the stager and its local transformation helpers;
    release packaging always regenerates the bundle from current sources.
    """

    import ast

    stager = ast.parse(STAGE_SCRIPT.read_text(encoding="utf-8"))
    imported = {
        alias.name for node in ast.walk(stager) if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module for node in ast.walk(stager)
        if isinstance(node, ast.ImportFrom) and node.module and not node.level
    }
    helpers = sorted(
        f"scripts/{name}.py" for name in imported if (ROOT / "scripts" / f"{name}.py").is_file()
    )
    assert "scripts/device_file_strip.py" in helpers

    checker = _load_repo_checker()
    lock_script = (ROOT / "scripts/native_build_lock.py").read_text(encoding="utf-8")
    support = (ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    for helper in helpers:
        assert helper in checker.NATIVE_AGENT_BUNDLE_INPUT_PATHS
        assert helper in lock_script
        assert f"`{helper}`" in support
    # The strip changes only the display files, never the agent binary.
    assert checker._path_is_bundle_content_only("scripts/device_file_strip.py")


def test_hacs_release_zip_uses_component_root_layout(
    tmp_path: Path,
    monkeypatch,
) -> None:
    wlan_checkout(tmp_path, monkeypatch)
    builder = _load_release_builder()
    package_root = tmp_path / "package"
    output = tmp_path / "ha-bticino-c300x.zip"

    def stage_bundle_stub(component_dir: Path, *, version: str, skip_build: bool) -> None:
        assert version == "0.3.1"
        assert skip_build is True
        bundle = component_dir / "device_agent" / "bundle.json"
        bundle.parent.mkdir(parents=True, exist_ok=True)
        bundle.write_text("{}\n", encoding="utf-8")
        bootstrap = component_dir / "device_agent" / "scripts" / "bootstrap_firewall.sh"
        bootstrap.parent.mkdir(parents=True, exist_ok=True)
        bootstrap.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(builder, "PACKAGE_ROOT", package_root)
    monkeypatch.setattr(builder, "stage_bundle", stage_bundle_stub)

    builder._prepare_package("0.3.1")
    builder._write_zip(output)
    for path in package_root.rglob("*"):
        if path.is_file():
            os.utime(path, (1_900_000_000, 1_900_000_000))
    second_output = tmp_path / "second-ha-bticino-c300x.zip"
    builder._write_zip(second_output)

    assert (package_root / "manifest.json").exists()
    assert not (package_root / "custom_components").exists()

    with zipfile.ZipFile(output) as archive:
        names = set(archive.namelist())
        timestamps = {info.date_time for info in archive.infolist()}

    assert "manifest.json" in names
    assert "LICENSE" in names
    assert "NOTICE" in names
    assert "PRIVACY.md" in names
    assert "SECURITY.md" in names
    assert "docs/legal.md" in names
    assert "__init__.py" in names
    assert "frontend/c300x-doorbell-call-card.js" in names
    assert "frontend/c300x-doorbell-call-card-metadata.js" in names
    assert "frontend/c300x-ringback-tone.js" in names
    assert "device_agent/bundle.json" in names
    assert {name for name in names if name.endswith(".ko")} == {
        "wlan_filter/c300x-1.7.19.ko", "wlan_filter/c300x-2.0.2.ko", "wlan_filter/c100x-1.5.8.ko",
    }
    assert "device_agent/scripts/bootstrap_firewall.sh" in names
    assert not any(name.startswith("custom_components/") for name in names)
    assert timestamps == {builder.ZIP_TIMESTAMP}
    assert output.read_bytes() == second_output.read_bytes()


def test_release_builder_requires_verified_device_sysroot(
    tmp_path: Path,
    monkeypatch,
) -> None:
    builder = _load_release_builder()
    valid_sysroot = tmp_path / "sysroot"
    (valid_sysroot / "lib").mkdir(parents=True)
    (valid_sysroot / "lib" / "libc.so.6").write_text("", encoding="utf-8")

    monkeypatch.delenv("C300X_DEVICE_SYSROOT", raising=False)
    with pytest.raises(ValueError, match="C300X_DEVICE_SYSROOT is not set"):
        builder._release_sysroot()
    monkeypatch.setenv("C300X_DEVICE_SYSROOT", str(tmp_path / "missing"))
    with pytest.raises(ValueError, match="C300X_DEVICE_SYSROOT has no lib/libc.so.6"):
        builder._release_sysroot()

    monkeypatch.setenv("C300X_DEVICE_SYSROOT", str(valid_sysroot))
    assert builder._release_sysroot() == valid_sysroot


def test_release_builder_takes_the_newer_system_roots_only_from_the_environment(
    tmp_path: Path,
    monkeypatch,
) -> None:
    builder = _load_release_builder()
    roots = [tmp_path / "a", tmp_path / "b"]
    for root in roots:
        (root / "lib").mkdir(parents=True)
        (root / "lib" / "libc.so.6").write_text("", encoding="utf-8")

    monkeypatch.delenv("C300X_ABI_SYSROOTS", raising=False)
    assert builder._abi_sysroots() == []
    monkeypatch.setenv("C300X_ABI_SYSROOTS", f"{roots[0]} {roots[1]}")
    assert builder._abi_sysroots() == roots
    monkeypatch.setenv("C300X_ABI_SYSROOTS", f"{roots[0]} {tmp_path / 'missing'}")
    with pytest.raises(ValueError, match="C300X_ABI_SYSROOTS names a directory without lib/libc.so.6"):
        builder._abi_sysroots()


def test_release_builder_names_the_missing_sysroot(tmp_path, monkeypatch, capsys):
    builder = _load_release_builder()
    monkeypatch.delenv("C300X_DEVICE_SYSROOT", raising=False)
    monkeypatch.setattr(builder, "_run", lambda args, **kwargs: pytest.fail("built without a system root"))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    assert builder.main() == 1
    assert "C300X_DEVICE_SYSROOT is not set" in capsys.readouterr().err


def test_release_builder_can_reuse_agent_from_release_zip(
    tmp_path: Path,
    monkeypatch,
) -> None:
    builder = _load_release_builder()
    agent_binary = tmp_path / "native_agent" / "build" / "armhf" / "c300x-agent-native"
    release_zip = tmp_path / "ha-bticino-c300x.zip"
    root = wlan_checkout(tmp_path, monkeypatch)
    expected = builder.wlan_filter_package.verified_files()
    with zipfile.ZipFile(release_zip, "w") as archive:
        archive.writestr("device_agent/armhf/c300x-agent-native", b"agent")
        for name, data in expected.items():
            archive.writestr(name, data)

    (root / "wlan_filter/build").rename(root / "not-available")
    monkeypatch.setattr(builder, "AGENT_BINARY", agent_binary)
    checked = []
    monkeypatch.setattr(builder, "validate_archive", lambda path, **kwargs: checked.append(path))

    restored = builder._restore_agent_from_release_zip(release_zip)
    assert restored == expected

    assert checked == [release_zip]
    assert agent_binary.read_bytes() == b"agent"
    assert agent_binary.stat().st_mode & 0o777 == 0o700
    monkeypatch.setattr(builder, "PACKAGE_ROOT", tmp_path / "rebuilt")
    monkeypatch.setattr(sys.modules["stage_device_agent_bundle"], "AGENT_BINARY", agent_binary)
    builder._prepare_package(builder._integration_version(), restored)
    output = tmp_path / "rebuilt.zip"
    builder._write_zip(output)
    with zipfile.ZipFile(output) as rebuilt:
        assert builder.wlan_filter_package.verified_files(rebuilt) == expected
        bundle = json.loads(rebuilt.read("device_agent/bundle.json"))
        assert all("wlan_filter" not in item["path"] for item in bundle["files"])


def test_draft_rejects_missing_wlan_before_restoring_agent(tmp_path, monkeypatch):
    wlan_checkout(tmp_path, monkeypatch)
    builder = _load_release_builder()
    monkeypatch.setattr(builder, "validate_archive", lambda *args, **kwargs: None)
    monkeypatch.setattr(builder, "AGENT_BINARY", tmp_path / "agent")
    draft = tmp_path / "draft.zip"
    with zipfile.ZipFile(draft, "w") as archive:
        archive.writestr("device_agent/armhf/c300x-agent-native", b"agent")
    with pytest.raises(ValueError, match="wlan_filter"):
        builder._restore_agent_from_release_zip(draft)
    assert not builder.AGENT_BINARY.exists()


@pytest.mark.parametrize("name", [
    "wlan_filter/c300x-2.0.2.ko", "wlan_filter/COPYING", "wlan_filter/SHA256SUMS",
    "wlan_filter/station_llc.c", "wlan_filter/unknown.ko", "device_agent/extra.ko",
])
def test_wlan_draft_and_release_reject_changes(tmp_path, monkeypatch, name):
    from check_release_contents import validate_release_contents

    wlan_checkout(tmp_path, monkeypatch)
    builder = _load_release_builder()
    monkeypatch.setattr(builder, "validate_archive", lambda *args, **kwargs: None)
    monkeypatch.setattr(builder, "AGENT_BINARY", tmp_path / "agent")
    draft = tmp_path / "draft.zip"
    files = builder.wlan_filter_package.verified_files()
    files[name] = b"changed"
    with zipfile.ZipFile(draft, "w") as archive:
        archive.writestr("device_agent/armhf/c300x-agent-native", b"agent")
        for path, data in files.items():
            archive.writestr(path, data)
    with pytest.raises(ValueError, match="wlan_filter"):
        builder._restore_agent_from_release_zip(draft)
    assert not builder.AGENT_BINARY.exists()
    with pytest.raises(ValueError, match="wlan_filter"):
        validate_release_contents(draft)


@pytest.mark.parametrize("change", ["missing", "extra", "modified", "duplicate_pin", "missing_pin"])
def test_wlan_local_build_requires_exact_pinned_profiles(tmp_path, monkeypatch, change):
    root = wlan_checkout(tmp_path, monkeypatch)
    builder = _load_release_builder()
    monkeypatch.setattr(builder, "PACKAGE_ROOT", tmp_path / "package")
    module = root / "wlan_filter/build/c100x-1.5.8.ko"
    if change == "missing":
        module.unlink()
    elif change == "extra":
        module.with_name("unexpected.ko").write_bytes(b"extra")
    elif change == "modified":
        module.write_bytes(b"wrong profile")
    else:
        pins = root / "wlan_filter/SHA256SUMS"
        lines = pins.read_bytes().splitlines(keepends=True)
        pins.write_bytes(b"".join(lines + lines[:1] if change == "duplicate_pin" else lines[1:]))
        subprocess.run(["git", "-C", str(root), "add", "--", "wlan_filter/SHA256SUMS"], check=True)
    with pytest.raises(ValueError, match="wlan_filter"):
        builder._prepare_package("test")


@pytest.mark.parametrize("has_sysroot", [False, True])
def test_release_workflow_requires_reviewed_inputs_before_download(tmp_path, has_sysroot):
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["publish"]["steps"]
    resolve = next(step["run"] for step in steps if step.get("id") == "reusable-agent")
    sysroot = tmp_path / "sysroot"
    if has_sysroot:
        (sysroot / "lib").mkdir(parents=True)
        (sysroot / "lib/libc.so.6").touch()
    output = tmp_path / "output"
    # Execute the actual workflow decision without network or repository mutation.
    stubs = '''
    python() { [ -f "$C300X_DEVICE_SYSROOT/lib/libc.so.6" ]; }
    git() { printf 'native_agent/src/video_snapshot.c\\n'; }
    gh() { touch unexpected-download; return 1; }
    '''
    result = subprocess.run(
        ["bash", "-c", stubs + resolve], cwd=tmp_path,
        env={**os.environ, "C300X_DEVICE_SYSROOT": str(sysroot),
             "RELEASE_TAG": "v2.3.0", "GITHUB_OUTPUT": str(output)},
        capture_output=True, text=True,
    )
    assert not (tmp_path / "unexpected-download").exists()
    assert result.returncode == (0 if has_sysroot else 1)
    if has_sysroot:
        assert output.read_text() == "asset_source=build\nreuse_args=\nreused_from=\n"
    else:
        assert not output.exists()


def test_release_workflow_binds_agent_before_attestation():
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["publish"]["steps"]
    names = [step.get("name") for step in steps]
    binding = names.index("Bind packaged agent to selected build output")
    assert names.index("Build HACS release zip") < binding
    assert binding < names.index("Generate release metadata")
    assert binding < names.index("Generate artifact attestation")
    assert "--agent-binary native_agent/build/armhf/c300x-agent-native" in steps[binding]["run"]
    assert "--build-lock native_agent/build-lock.json" in steps[binding]["run"]
    assert "asset_source=current-release" not in json.dumps(workflow)


def test_release_builder_cleans_before_source_build(tmp_path, monkeypatch):
    builder = _load_release_builder()
    binary = tmp_path / "agent"
    binary.write_bytes(b"stale output")
    calls = []
    monkeypatch.setattr(builder, "AGENT_BINARY", binary)
    monkeypatch.setattr(builder, "_release_sysroot", lambda: tmp_path)
    monkeypatch.setattr(builder, "_abi_sysroots", lambda: [tmp_path / "newer"])
    kernels = {profile: tmp_path / profile for profile in builder.WLAN_PROFILES}
    for directory in kernels.values():
        directory.mkdir()
        (directory / "Module.symvers").write_text("x\n")
    monkeypatch.setenv("C300X_WLAN_KBUILDS", " ".join(f"{p}={d}" for p, d in kernels.items()))
    modules = tmp_path / "modules"
    modules.mkdir()
    (modules / "c300x-1.7.19.ko").write_bytes(b"left over")
    monkeypatch.setattr(builder.wlan_filter_package, "module_dir", lambda: modules)
    monkeypatch.setattr(builder, "_run", lambda args, **kwargs: calls.append((args, kwargs["env"])))
    monkeypatch.setattr(builder, "_prepare_package", lambda version, wlan, panel: None)
    monkeypatch.setattr(builder, "_write_zip", lambda output: None)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    assert builder.main() == 0
    panel = ["make", "-C", str(ROOT / "panel"), f"CACHE={tmp_path / 'panel-cache'}", f"LVGL={tmp_path / 'lvgl'}"]
    assert [args for args, _env in calls] == [
        ["make", "-C", str(ROOT / "native_agent"), "BUILD_DIR=build/armhf", "clean"],
        ["make", "-C", str(ROOT / "native_agent"), "armhf", "armhf-abi-check"],
        [*panel, "clean"],
        [*panel, "lvgl"],
        [*panel, "armhf-check"],
        *(["sh", str(ROOT / "wlan_filter/build.sh"), p, str(d), str(modules)] for p, d in kernels.items()),
    ]
    assert not modules.exists()
    env = calls[-1][1]
    assert (env["C300X_DEVICE_SYSROOT"], env["C300X_ABI_SYSROOTS"]) == (str(tmp_path), str(tmp_path / "newer"))


@pytest.mark.parametrize("document", ["README.md", "docs/classe-300x/1-setup.md", "docs/classe-100x/1-setup.md"])
def test_installation_docs_match_supported_minimum(document: str) -> None:
    versions = json.loads(PROJECT_VERSIONS_PATH.read_text(encoding="utf-8"))
    minimum = versions["min_homeassistant"]

    assert f"Home Assistant `{minimum}` or newer." in (
        ROOT / document
    ).read_text(encoding="utf-8")


def test_release_tag_checker_matches_current_metadata() -> None:
    checker = _load_release_tag_checker()
    version = json.loads(PROJECT_VERSIONS_PATH.read_text(encoding="utf-8"))[
        "integration_version"
    ]
    tag = f"v{version}"
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = checker._changelog_heading(changelog, tag)

    failures = checker.validate_release_tag(tag)
    if heading is not None and checker.DATE_RE.fullmatch(heading):
        assert failures == []
    else:
        # While a version is being prepared its sections are still undated, and
        # the date gate is expected to reject the tag. Every other release
        # metadata site must already be consistent.
        assert sorted(failures) == sorted(
            [
                f"CHANGELOG.md {tag} section must be dated, got {heading!r} -- "
                "a released tag cannot carry an unreleased section",
                f".github/release-notes/{tag}.md must carry a dated "
                "'## <date>' section",
                "README.md still describes the release as in development",
            ]
        )

    assert checker.validate_release_tag(version) == [
        f"release tag must use vX.Y.Z, vX.Y.ZbN or vX.Y.ZrcN format, got {version!r}"
    ]


@pytest.mark.parametrize(
    ("workflow_ref", "workflow_commit", "checkout_commit", "error_count"),
    [
        ("refs/tags/v1.9.5", "a" * 40, "a" * 40, 0),
        ("refs/heads/main", "a" * 40, "a" * 40, 1),
        ("refs/tags/v1.9.4", "a" * 40, "a" * 40, 1),
        ("refs/tags/v1.9.5", "b" * 40, "a" * 40, 1),
        ("refs/tags/v1.9.5", "", "a" * 40, 1),
        ("", "", "", 2),
    ],
)
def test_release_attestation_requires_matching_workflow_context(
    workflow_ref: str, workflow_commit: str, checkout_commit: str, error_count: int
) -> None:
    checker = _load_release_tag_checker()
    assert len(checker.validate_attestation_context(
        "v1.9.5",
        workflow_ref=workflow_ref,
        workflow_commit=workflow_commit,
        checkout_commit=checkout_commit,
    )) == error_count


def test_release_workflow_validates_both_attestations_before_publication() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["publish"]["steps"]
    by_name = {step.get("name"): step for step in steps}
    resolve = by_name["Resolve release tag"]
    verify = by_name["Verify generated attestations"]
    assert "--attestation-context" in resolve["run"]
    assert verify["env"]["RELEASE_REF"] == "${{ steps.release-tag.outputs.ref }}"
    assert verify["env"]["RELEASE_COMMIT"] == "${{ steps.release-tag.outputs.commit }}"
    assert verify["run"].count('gh attestation verify "$RELEASE_ZIP"') == 2
    assert verify["run"].count('--source-ref "$RELEASE_REF"') == 2
    assert verify["run"].count('--source-digest "$RELEASE_COMMIT"') == 2
    assert "https://spdx.dev/Document/v2.3" in verify["run"]
    for name in ("Generate artifact attestation", "Generate SBOM attestation"):
        assert f"steps.{by_name[name]['id']}.outputs.bundle-path" in verify["run"]
        assert steps.index(by_name[name]) < steps.index(verify)
    assert steps.index(resolve) < steps.index(verify)
    assert steps.index(by_name["Validate SPDX SBOM"]) < steps.index(verify)
    assert steps.index(verify) < steps.index(by_name["Publish GitHub Release assets"])


def test_release_requires_browser_checks_at_the_verified_commit() -> None:
    release = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    browser = yaml.safe_load((ROOT / ".github/workflows/browser.yml").read_text())
    jobs = release["jobs"]
    assert jobs["publish"]["needs"] == ["main-validation"]
    assert set(jobs) == {"main-validation", "publish"}
    main = jobs["main-validation"]
    assert main["outputs"]["commit"] == "${{ steps.verified-main.outputs.commit }}"
    verify = next(step for step in main["steps"] if step.get("id") == "verified-main")
    assert 'python scripts/verify_main_validation.py --tag "$RELEASE_TAG"' in verify["run"]
    assert "if" not in main and "if" not in verify
    assert not main.get("continue-on-error", False)
    assert not verify.get("continue-on-error", False)
    # PyYAML's YAML 1.1 loader reads the workflow key "on" as True.
    assert browser[True]["workflow_call"]["inputs"]["ref"]["required"] is True
    browser_job = browser["jobs"]["browser"]
    assert not browser_job.get("continue-on-error", False)
    checkout = next(step for step in browser_job["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["ref"] == "${{ inputs.ref || github.sha }}"
    smoke = next(step for step in browser_job["steps"] if step.get("run") == "node tests/browser/smoke.mjs")
    assert "if" not in smoke
    assert not smoke.get("continue-on-error", False)


def test_browser_gate_requires_media_controls_and_its_video_fixture_tool() -> None:
    browser = yaml.safe_load((ROOT / ".github/workflows/browser.yml").read_text())
    steps = browser["jobs"]["browser"]["steps"]
    controls = next(step for step in steps if step.get("run") == "node tests/browser/media_controls.mjs")
    fixture_tool = next(step for step in steps if "apt-get install -y --no-install-recommends ffmpeg" in step.get("run", ""))
    assert steps.index(fixture_tool) < steps.index(controls)
    assert (ROOT / "tests/browser/media_controls.mjs").is_file()
    assert not (ROOT / "tests/browser/visitor_journal.mjs").exists()
    assert not any("visitor_journal.mjs" in step.get("run", "") for step in steps)
    for step in (fixture_tool, controls):
        assert "if" not in step
        assert not step.get("continue-on-error", False)


def test_native_agent_release_gate_requires_version_bump_for_bundle_changes() -> None:
    checker = _load_repo_checker()

    failures = checker._native_agent_version_bump_failures(
        "v1.8.4",
        [
            "native_agent/src/http.c",
            "device_qml/HomeAssistant.qml",
        ],
    )

    assert failures == [
        "native-agent bundle inputs changed since v1.8.4 without bumping "
        "native_agent/VERSION: native_agent/src/http.c"
    ]


def test_native_agent_release_gate_ignores_display_only_bundle_changes() -> None:
    """Display files ship by bundle hash, so they need no agent version bump."""

    checker = _load_repo_checker()

    assert (
        checker._native_agent_version_bump_failures(
            "v1.8.4",
            [
                "device_qml/HomeAssistant.qml",
                "device_qml/Alarm.qml",
                "device_qml/js/c300x_ha.js",
            ],
        )
        == []
    )


def test_native_agent_release_gate_accepts_matching_version_bump() -> None:
    checker = _load_repo_checker()

    assert (
        checker._native_agent_version_bump_failures(
            "v1.8.4",
            [
                "native_agent/src/http.c",
                "native_agent/VERSION",
            ],
        )
        == []
    )


@pytest.mark.parametrize("tag", ["v1.6.2", "v2.1.0b1", "v2.1.0rc1"])
def test_release_assets_are_reproducible_for_same_zip(
    tmp_path: Path,
    monkeypatch,
    tag: str,
) -> None:
    writer = _load_release_assets()
    monkeypatch.delenv("C300X_DEVICE_SYSROOT", raising=False)
    zip_path = tmp_path / "ha-bticino-c300x.zip"
    bundle = {
        "agent_version": "1.6.1",
        "api_version": "1",
        "architecture": "armhf",
        "bundle_hash": "bundle-sha",
    }
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("manifest.json", "{}\n")
        archive.writestr("device_agent/bundle.json", json.dumps(bundle) + "\n")

    first = tmp_path / "first"
    second = tmp_path / "second"
    for output_dir in (first, second):
        writer.write_release_assets(
            zip_path=zip_path,
            tag=tag,
            repository="example/repo",
            sha256sums_path=output_dir / "SHA256SUMS",
            metadata_path=output_dir / "build-metadata.json",
            sbom_path=output_dir / "sbom.spdx.json",
        )

    assert (first / "build-metadata.json").read_bytes() == (
        second / "build-metadata.json"
    ).read_bytes()
    assert (first / "sbom.spdx.json").read_bytes() == (
        second / "sbom.spdx.json"
    ).read_bytes()
    assert (first / "SHA256SUMS").read_bytes() == (second / "SHA256SUMS").read_bytes()

    metadata = json.loads((first / "build-metadata.json").read_text(encoding="utf-8"))
    assert metadata["release_tag"] == tag
    assert metadata["repository"] == "example/repo"
    assert metadata["device_agent_bundle"]["bundle_hash"] == "bundle-sha"
    assert metadata["lts_evidence"] == {
        "release": tag,
        "validation_status": "local-unverified",
        "validation_evidence": None,
        "min_homeassistant": "2026.10.0",
        "current_homeassistant": "2026.11.1",
        "validated_homeassistant": [],
        "python": "3.14",
        "firmware_target": "C300X: 1.7.19, 2.0.2 or 3.0.6; C100X: 1.5.8",
        "native_agent_rebuilt": True,
        "native_agent_reused_from": None,
        "native_agent_sysroot": {
            "configured": False,
            "available": False,
            "fingerprint": None,
            "files": {},
        },
        "validated_jobs": [],
    }

    checksum_lines = (first / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert any(line.endswith("  ha-bticino-c300x.zip") for line in checksum_lines)
    assert any(line.endswith("  build-metadata.json") for line in checksum_lines)
    assert any(line.endswith("  sbom.spdx.json") for line in checksum_lines)

    sbom = json.loads((first / "sbom.spdx.json").read_text(encoding="utf-8"))
    assert sbom["spdxVersion"] == "SPDX-2.3"
    assert "#" not in sbom["documentNamespace"]
    assert {file["fileName"] for file in sbom["files"]} == {
        "device_agent/bundle.json",
        "manifest.json",
    }
    assert all(
        {checksum["algorithm"] for checksum in file["checksums"]}
        == {"SHA1", "SHA256"}
        for file in sbom["files"]
    )
    package = sbom["packages"][0]
    assert package["packageFileName"] == "ha-bticino-c300x.zip"
    assert package["downloadLocation"].endswith(
        f"/releases/download/{tag}/ha-bticino-c300x.zip"
    )
    with zipfile.ZipFile(zip_path) as archive:
        file_sha1s = []
        for entry in sbom["files"]:
            data = archive.read(entry["fileName"])
            sha1 = hashlib.sha1(data, usedforsecurity=False).hexdigest()
            file_sha1s.append(sha1)
            assert entry["checksums"] == [
                {"algorithm": "SHA1", "checksumValue": sha1},
                {"algorithm": "SHA256", "checksumValue": hashlib.sha256(data).hexdigest()},
            ]
    assert package["checksums"] == [
        {"algorithm": "SHA1", "checksumValue": hashlib.sha1(zip_path.read_bytes(), usedforsecurity=False).hexdigest()},
        {"algorithm": "SHA256", "checksumValue": hashlib.sha256(zip_path.read_bytes()).hexdigest()},
    ]
    assert package["packageVerificationCode"]["packageVerificationCodeValue"] == hashlib.sha1(
        "".join(sorted(file_sha1s)).encode("ascii"), usedforsecurity=False
    ).hexdigest()
    assert validate_full_spdx_document(
        parse_file(str(first / "sbom.spdx.json"))
    ) == []


def test_sbom_distinguishes_packaged_and_external_runtime_dependencies(tmp_path: Path) -> None:
    writer = _load_release_assets()
    archive_path = tmp_path / "integration.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("device_installer.py", '_REQUIRED_ASYNCSSH_VERSION = "9.8.7"\nimport asyncssh\n')
        archive.writestr(
            "media.py",
            "import aiohttp\nimport av\nfrom homeassistant.core import HomeAssistant\n"
            "from webrtc_models import RTCIceCandidateInit\n",
        )
        archive.writestr("announcements.py", "")
        archive.writestr("dashboard_pairing.py", "from aiohasupervisor.models.addons import AddonsOptions\n")
        archive.writestr("device_agent/bundle.json", '{"agent_version":"1.9.11"}')
        archive.writestr("device_agent/armhf/c300x-agent-native", b"synthetic-test-agent")
        archive.writestr("wlan_filter/c300x-1.7.19.ko", b"synthetic-module")
    writer.write_release_assets(
        zip_path=archive_path, tag="v1.9.11", repository="example/repo",
        sha256sums_path=tmp_path / "SHA256SUMS",
        metadata_path=tmp_path / "build-metadata.json",
        sbom_path=tmp_path / "sbom.spdx.json",
    )
    sbom = json.loads((tmp_path / "sbom.spdx.json").read_text())
    packages = {package["name"]: package for package in sbom["packages"]}
    assert packages["asyncssh"]["versionInfo"] == "9.8.7"
    assert packages["asyncssh"]["externalRefs"][0]["referenceLocator"] == "pkg:pypi/asyncssh@9.8.7"
    assert packages["c300x-agent-native"]["versionInfo"] == "1.9.11"
    root = sbom["packages"][0]
    agent_license = packages["c300x-agent-native"]["licenseDeclared"]
    assert "GPL-2.0-only" not in agent_license
    assert root["licenseDeclared"] == root["licenseConcluded"] == agent_license + " AND GPL-2.0-only"
    assert packages["wlan_filter"]["licenseDeclared"] == "GPL-2.0-only"
    module = next(item for item in sbom["files"] if item["fileName"].endswith(".ko"))
    assert module["licenseConcluded"] == "GPL-2.0-only"
    assert packages["webrtc-models"]["externalRefs"][0]["referenceLocator"] == "pkg:pypi/webrtc-models"
    assert {
        "spdxElementId": sbom["packages"][0]["SPDXID"],
        "relationshipType": "DEPENDS_ON",
        "relatedSpdxElement": packages["webrtc-models"]["SPDXID"],
    } in sbom["relationships"]
    for name in ("av", "aiohttp", "homeassistant", "glibc", "libsrtp", "speex", "curl", "expat", "zlib", "ffmpeg"):
        assert "versionInfo" not in packages[name]
        assert packages[name]["filesAnalyzed"] is False
        assert packages[name]["licenseDeclared"] == "NOASSERTION"
    assert packages["aiohasupervisor"]["externalRefs"][0]["referenceLocator"] == "pkg:pypi/aiohasupervisor"
    assert {
        "spdxElementId": packages["aiohasupervisor"]["SPDXID"],
        "relationshipType": "OPTIONAL_DEPENDENCY_OF",
        "relatedSpdxElement": sbom["packages"][0]["SPDXID"],
    } in sbom["relationships"]
    for name, soname in (("expat", "libexpat.so.1"), ("zlib", "libz.so.1"), ("gnutls", "libgnutls.so.30")):
        assert soname in packages[name]["comment"]
        assert {
            "spdxElementId": packages[name]["SPDXID"],
            "relationshipType": "OPTIONAL_DEPENDENCY_OF",
            "relatedSpdxElement": packages["c300x-agent-native"]["SPDXID"],
        } in sbom["relationships"]
    assert {
        "spdxElementId": packages["ffmpeg"]["SPDXID"],
        "relationshipType": "OPTIONAL_DEPENDENCY_OF",
        "relatedSpdxElement": sbom["packages"][0]["SPDXID"],
    } in sbom["relationships"]
    assert {
        "spdxElementId": packages["asyncssh"]["SPDXID"],
        "relationshipType": "OPTIONAL_DEPENDENCY_OF",
        "relatedSpdxElement": sbom["packages"][0]["SPDXID"],
    } in sbom["relationships"]
    assert validate_full_spdx_document(parse_file(str(tmp_path / "sbom.spdx.json"))) == []


def test_sbom_rejects_unmapped_external_imports(tmp_path: Path) -> None:
    writer = _load_release_assets()
    archive_path = tmp_path / "integration.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("unknown.py", "import new_external_dependency\n")
    with pytest.raises(writer.ReleaseAssetError, match="unmapped runtime imports"):
        writer.write_release_assets(
            zip_path=archive_path, tag="v1.9.11", repository="example/repo",
            sha256sums_path=tmp_path / "SHA256SUMS",
            metadata_path=tmp_path / "build-metadata.json",
            sbom_path=tmp_path / "sbom.spdx.json",
        )


def test_release_metadata_records_reused_native_agent(tmp_path: Path) -> None:
    writer = _load_release_assets()
    zip_path = tmp_path / "ha-bticino-c300x.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("manifest.json", "{}\n")

    writer.write_release_assets(
        zip_path=zip_path,
        tag="v1.6.5",
        repository="example/repo",
        native_agent_reused_from="v1.6.4",
        sha256sums_path=tmp_path / "SHA256SUMS",
        metadata_path=tmp_path / "build-metadata.json",
        sbom_path=tmp_path / "sbom.spdx.json",
    )

    metadata = json.loads((tmp_path / "build-metadata.json").read_text(encoding="utf-8"))
    assert metadata["lts_evidence"]["native_agent_rebuilt"] is False
    assert metadata["lts_evidence"]["native_agent_reused_from"] == "v1.6.4"


def test_release_metadata_records_native_sysroot_evidence(
    tmp_path: Path,
    monkeypatch,
) -> None:
    writer = _load_release_assets()
    zip_path = tmp_path / "ha-bticino-c300x.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("manifest.json", "{}\n")

    sysroot = tmp_path / "sysroot"
    libc = sysroot / "lib" / "libc.so.6"
    ld_linux = sysroot / "lib" / "ld-linux-armhf.so.3"
    libc.parent.mkdir(parents=True)
    libc.write_bytes(b"glibc")
    ld_linux.write_bytes(b"ld")
    monkeypatch.setenv("C300X_DEVICE_SYSROOT", str(sysroot))

    writer.write_release_assets(
        zip_path=zip_path,
        tag="v1.7.0",
        repository="example/repo",
        sha256sums_path=tmp_path / "SHA256SUMS",
        metadata_path=tmp_path / "build-metadata.json",
        sbom_path=tmp_path / "sbom.spdx.json",
    )

    metadata = json.loads((tmp_path / "build-metadata.json").read_text(encoding="utf-8"))
    sysroot_evidence = metadata["lts_evidence"]["native_agent_sysroot"]
    assert sysroot_evidence["configured"] is True
    assert sysroot_evidence["available"] is True
    assert sysroot_evidence["files"] == {
        "lib/ld-linux-armhf.so.3": f"sha256:{hashlib.sha256(b'ld').hexdigest()}",
        "lib/libc.so.6": f"sha256:{hashlib.sha256(b'glibc').hexdigest()}",
    }
    assert sysroot_evidence["fingerprint"].startswith("sha256:")
    assert "path" not in sysroot_evidence


@pytest.mark.parametrize("version", ["0.3.1", "2.1.0b1", "2.1.0rc1"])
def test_staged_self_update_bundle_contains_agent_managed_files(
    tmp_path: Path,
    monkeypatch,
    version: str,
) -> None:
    stager = _load_bundle_stager()
    component_dir = tmp_path / "bticino_c300x"
    agent_binary = tmp_path / "c300x-agent-native"
    version_file = tmp_path / "VERSION"
    agent_binary.write_bytes(b"agent")
    version_file.write_text(f"{version}\n", encoding="utf-8")
    monkeypatch.setattr(stager, "AGENT_BINARY", agent_binary)
    monkeypatch.setattr(stager, "AGENT_VERSION_FILE", version_file)

    stager.stage_bundle(component_dir, version=version, skip_build=True)

    bundle = json.loads(
        (component_dir / "device_agent" / "bundle.json").read_text(encoding="utf-8")
    )
    paths = {entry["path"] for entry in bundle["files"]}
    assert bundle["integration_version"] == version
    assert bundle["agent_version"] == version
    assert bundle["update_file_set_version"] == 7
    probe = tmp_path / "update_paths.c"
    probe.write_text(
        '#include <stdio.h>\n#include "agent_update_paths.h"\n'
        'int main(void) {\n'
        'for (size_t i = 0; i < C300X_AGENT_UPDATE_FILE_COUNT; i++) {\n'
        'const struct c300x_agent_update_file *f = &C300X_AGENT_UPDATE_FILES[i];\n'
        'if (!c300x_agent_update_file_path(f->path)) return 1;\n'
        '(void)c300x_agent_update_patch_path(f->path);\n'
        'printf("%s %o\\n", f->path, (unsigned)f->mode);\n'
        '} return 0; }\n'
    )
    executable = tmp_path / "update-paths"
    subprocess.run(
        ["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I",
         str(ROOT / "native_agent/src"), str(probe), "-o", str(executable)],
        check=True, capture_output=True, text=True,
    )
    result = subprocess.run([str(executable)], check=True, capture_output=True, text=True)
    native_modes = dict(line.split() for line in result.stdout.splitlines())
    for entry in bundle["files"]:
        if entry["path"] == stager.LEGACY_BOOTSTRAP_QML:
            assert entry["path"] not in native_modes
            assert entry["mode"] == "644"
            assert (component_dir / entry["path"]).read_bytes() == stager.LEGACY_BOOTSTRAP_CONTENT
            continue
        assert native_modes[entry["path"]] == entry["mode"]
    assert bundle["agent"] == "device_agent/armhf/c300x-agent-native"
    assert "device_agent/armhf/c300x-agent-native" in paths
    assert "device_agent/init/c300x-native-agent" in paths
    assert "device_agent/scripts/qml_patch.sh" in paths
    assert "device_agent/scripts/remove_agent.sh" in paths
    assert "device_agent/scripts/bootstrap_firewall.sh" in paths
    assert "device_agent/qml/C300XRingerControl.qml" in paths
    assert not any(path.startswith("device_agent/patches/") for path in paths)
    for path in RESERVED_DEVICE_PATCH_PATHS:
        assert path not in paths
    modes = {entry["path"]: entry["mode"] for entry in bundle["files"]}
    assert modes["device_agent/armhf/c300x-agent-native"] == "700"
    assert modes["device_agent/init/c300x-native-agent"] == "700"
    assert modes["device_agent/scripts/qml_patch.sh"] == "700"
    assert modes["device_agent/scripts/remove_agent.sh"] == "700"
    assert modes["device_agent/scripts/bootstrap_firewall.sh"] == "700"
    assert modes["device_agent/qml/Alarm.qml"] == "644"
    assert modes["device_agent/qml/HomeAssistant.qml"] == "644"
    assert modes["device_agent/qml/C300XEnergy.qml"] == "644"
    assert modes["device_agent/qml/C300XEnergyDistribution.qml"] == "644"
    assert modes["device_agent/qml/C300XEnergyConsumers.qml"] == "644"
    assert modes["device_agent/qml/C300XRingerControl.qml"] == "644"
    assert modes["device_agent/qml/js/c300x_ha.js"] == "644"
    assert modes["device_agent/qml/js/c300x_i18n.js"] == "644"
    assert modes["device_agent/qml/js/c300x_memos.js"] == "644"


def test_stage_bundle_strips_elf_agent_binary(
    tmp_path: Path,
    monkeypatch,
) -> None:
    stager = _load_bundle_stager()
    component_dir = tmp_path / "bticino_c300x"
    agent_binary = tmp_path / "c300x-agent-native"
    version_file = tmp_path / "VERSION"
    strip_calls: list[list[str]] = []
    agent_binary.write_bytes(b"\x7fELFagent")
    version_file.write_text("0.3.1\n", encoding="utf-8")
    monkeypatch.setattr(stager, "AGENT_BINARY", agent_binary)
    monkeypatch.setattr(stager, "AGENT_VERSION_FILE", version_file)
    monkeypatch.setattr(stager, "_run", strip_calls.append)

    stager.stage_bundle(component_dir, version="0.3.1", skip_build=True)

    assert strip_calls == [
        [
            "arm-linux-gnueabihf-strip",
            "--strip-unneeded",
            str(component_dir / "device_agent/armhf/c300x-agent-native"),
        ]
    ]


def test_device_install_uploads_packaged_agent_binary() -> None:
    install_script = (ROOT / "scripts" / "install_c300x_device.sh").read_text(
        encoding="utf-8"
    )

    assert '"$ROOT_DIR/scripts/stage_device_agent_bundle.py" --skip-build' in install_script
    assert 'PACKAGED_AGENT_BINARY="$ROOT_DIR/custom_components/bticino_c300x/device_agent/armhf/c300x-agent-native"' in install_script
    assert 'PACKAGED_BUNDLE_MANIFEST="$ROOT_DIR/custom_components/bticino_c300x/device_agent/bundle.json"' in install_script
    assert '"$PACKAGED_AGENT_BINARY"' in install_script
    assert '"$PACKAGED_BUNDLE_MANIFEST"' in install_script
    assert "'$REMOTE_DIR/bundle.json'" in install_script
    assert '"$ROOT_DIR/native_agent/build/armhf/c300x-agent-native"' not in install_script


def test_ha_test_install_uses_release_agent_bundle_by_default() -> None:
    install_script = (ROOT / "scripts" / "install_ha_test.sh").read_text(
        encoding="utf-8"
    )

    assert 'PACKAGE_DEVICE_AGENT_DIR="$ROOT_DIR/.release/package/device_agent"' in install_script
    assert 'C300X_INSTALL_DEVICE_AGENT_SOURCE:-release' in install_script
    assert 'cp -a "$PACKAGE_DEVICE_AGENT_DIR/." "$INSTALL_STAGE_DIR/device_agent/"' in install_script
    workspace_branch = install_script[
        install_script.index("        workspace)") :
        install_script.index("        *)", install_script.index("        workspace)"))
    ]
    assert '"$ROOT_DIR/scripts/stage_device_agent_bundle.py"' in workspace_branch


def test_bundle_hash_ignores_integration_version_metadata(
    tmp_path: Path,
    monkeypatch,
) -> None:
    stager = _load_bundle_stager()
    agent_binary = tmp_path / "c300x-agent-native"
    version_file = tmp_path / "VERSION"
    agent_binary.write_bytes(b"same-agent-binary")
    version_file.write_text("0.3.1\n", encoding="utf-8")
    monkeypatch.setattr(stager, "AGENT_BINARY", agent_binary)
    monkeypatch.setattr(stager, "AGENT_VERSION_FILE", version_file)

    first_component = tmp_path / "first" / "bticino_c300x"
    second_component = tmp_path / "second" / "bticino_c300x"
    stager.stage_bundle(first_component, version="1.0.0", skip_build=True)
    stager.stage_bundle(second_component, version="1.0.1", skip_build=True)

    first = json.loads(
        (first_component / "device_agent" / "bundle.json").read_text(encoding="utf-8")
    )
    second = json.loads(
        (second_component / "device_agent" / "bundle.json").read_text(encoding="utf-8")
    )

    assert first["integration_version"] == "1.0.0"
    assert second["integration_version"] == "1.0.1"
    assert first["bundle_hash"] == second["bundle_hash"]


def test_bundle_hash_changes_with_native_agent_version_metadata(
    tmp_path: Path,
    monkeypatch,
) -> None:
    stager = _load_bundle_stager()
    agent_binary = tmp_path / "c300x-agent-native"
    version_file = tmp_path / "VERSION"
    agent_binary.write_bytes(b"same-agent-binary")
    monkeypatch.setattr(stager, "AGENT_BINARY", agent_binary)
    monkeypatch.setattr(stager, "AGENT_VERSION_FILE", version_file)

    first_component = tmp_path / "first" / "bticino_c300x"
    second_component = tmp_path / "second" / "bticino_c300x"
    version_file.write_text("0.3.1\n", encoding="utf-8")
    stager.stage_bundle(first_component, version="1.0.0", skip_build=True)
    version_file.write_text("0.3.2\n", encoding="utf-8")
    stager.stage_bundle(second_component, version="1.0.0", skip_build=True)

    first = json.loads(
        (first_component / "device_agent" / "bundle.json").read_text(encoding="utf-8")
    )
    second = json.loads(
        (second_component / "device_agent" / "bundle.json").read_text(encoding="utf-8")
    )

    assert first["agent_version"] == "0.3.1"
    assert second["agent_version"] == "0.3.2"
    assert first["bundle_hash"] != second["bundle_hash"]


def test_native_self_update_apply_matches_staged_manifest_files() -> None:
    """The native apply list must cover every staged self-update file."""

    update_paths = (ROOT / "native_agent/src/agent_update_paths.h").read_text(encoding="utf-8")

    assert '"device_agent/armhf/c300x-agent-native"' in update_paths
    assert '"device_agent/scripts/qml_patch.sh"' in update_paths
    assert '"device_agent/scripts/remove_agent.sh"' in update_paths
    assert '"device_agent/scripts/bootstrap_firewall.sh"' in update_paths
    assert '"device_agent/init/c300x-native-agent"' in update_paths


def _native_update_function(name: str) -> str:
    source = (ROOT / "native_agent/src/agent_update.c").read_text(encoding="utf-8")
    return source.rsplit(f"int {name}(", 1)[1].split("\n}", 1)[0]


def test_native_self_update_reserves_external_patch_scripts_without_staging() -> None:
    """Carrier agent can receive future patch scripts without packaging them yet."""

    update_paths = (ROOT / "native_agent/src/agent_update_paths.h").read_text(encoding="utf-8")
    safe_path = _native_update_function("safe_agent_update_path")
    target_path = _native_update_function("agent_update_target_path")
    apply_file = _native_update_function("apply_agent_update_file")
    apply_files = _native_update_function("apply_agent_update_files")

    assert "c300x_agent_update_file_path(path)" in safe_path
    assert "c300x_agent_update_patch_path(bundle_path)" in target_path
    assert 'relative_target = bundle_path + strlen("device_agent/")' in target_path
    assert "if (access(stage_path, F_OK) != 0)" in apply_file
    assert "return optional && !agent_update_manifest_sha_for_path" in apply_file
    assert "c300x_agent_update_patch_path(bundle_path)" in apply_file
    assert "C300X_AGENT_UPDATE_FILE_COUNT" in apply_files
    assert "update_file_may_be_absent(&C300X_AGENT_UPDATE_FILES[index])" in apply_files
    for path in RESERVED_DEVICE_PATCH_PATHS:
        assert f'"{path}"' in update_paths


def test_native_self_update_apply_repairs_existing_startup_link() -> None:
    """Self-update keeps legacy bundles compatible but still repairs rc startup."""

    apply_files = _native_update_function("apply_agent_update_files")
    repair = _native_update_function("repair_agent_init_link_after_update")

    assert "repair_agent_init_link_after_update(summary)" in apply_files
    assert "agent_init_link_matches()" in repair
    assert "access(C300X_AGENT_INIT_SCRIPT, X_OK)" in repair
    assert "ensure_agent_init_link()" in repair


def test_native_self_update_restarts_when_running_binary_is_stale() -> None:
    """Self-update must not trust bundle.json when the old process is still running."""

    stale_check = _native_update_function("running_agent_binary_differs_from_update_manifest")
    apply_files = _native_update_function("apply_agent_update_files")

    assert '"/proc/self/exe"' in stale_check
    assert "c300x_sha256_file_hex" in stale_check
    assert '"device_agent/armhf/c300x-agent-native"' in stale_check
    assert "running_agent_binary_differs_from_update_manifest(manifest)" in apply_files
    assert "summary->runtime_changed" in apply_files


def test_native_agent_startup_link_check_accepts_relative_rc_links() -> None:
    """Stock rc links are usually relative but still point to the same init script."""

    link_check = _native_update_function("agent_init_link_matches")
    ensure_link = _native_update_function("ensure_agent_init_link")

    assert "realpath(C300X_AGENT_INIT_LINK, resolved)" in link_check
    assert "strcmp(resolved, C300X_AGENT_INIT_SCRIPT) == 0" in link_check
    assert "agent_init_link_matches()" in ensure_link


@pytest.mark.parametrize(
    ("tag", "tip_of", "branch"),
    [
        ("v2.9.0", ("main",), "main"),
        ("v2.9.0", ("beta",), None),
        ("v2.9.0b1", ("beta",), None),
        ("v2.9.0rc1", ("beta",), None),
        ("v2.9.0b1", ("main",), "main"),
        ("v2.9.0b1", ("beta", "main"), "main"),
        ("v2.9.0b1", (), None),
    ],
)
def test_all_release_channels_require_main(
    tag: str, tip_of: tuple[str, ...], branch: str | None
) -> None:
    from verify_main_validation import check_refs

    sha = "a" * 40

    class BranchRefs:
        def get(self, path):
            if path.startswith("/git/ref/tags/"):
                return {"object": {"type": "commit", "sha": sha}}
            name = path.rsplit("/", 1)[1]
            return [{"ref": f"refs/heads/{name}", "object": {
                "type": "commit", "sha": sha if name in tip_of else "b" * 40,
            }}]

    if branch is None:
        with pytest.raises(ValueError, match="authorized branch HEAD"):
            check_refs(BranchRefs(), tag, sha)
    else:
        assert check_refs(BranchRefs(), tag, sha) == branch


def test_cleaning_the_agent_build_keeps_the_separately_built_wlan_modules() -> None:
    import shlex
    import subprocess

    import wlan_filter_package

    dry = subprocess.run(["make", "-s", "-n", "-C", str(ROOT / "native_agent"), "clean"],
                         check=True, capture_output=True, text=True).stdout
    removed = [ROOT / "native_agent" / word for line in dry.splitlines() for word in shlex.split(line)[2:]
               if shlex.split(line)[:2] == ["rm", "-rf"]]
    assert removed
    module_dir = wlan_filter_package.module_dir().resolve()
    assert all(module_dir != path.resolve() and path.resolve() not in module_dir.parents for path in removed)


def test_release_builder_refuses_to_package_without_rebuilding_the_wlan_modules(tmp_path, monkeypatch, capsys):
    builder = _load_release_builder()
    calls = []
    monkeypatch.setattr(builder, "_release_sysroot", lambda: tmp_path)
    monkeypatch.setattr(builder, "_abi_sysroots", lambda: [])
    monkeypatch.setattr(builder, "_run", lambda args, **kwargs: calls.append(args))
    monkeypatch.delenv("C300X_WLAN_KBUILDS", raising=False)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    assert builder.main() == 1
    assert calls == []
    assert "C300X_WLAN_KBUILDS" in capsys.readouterr().err

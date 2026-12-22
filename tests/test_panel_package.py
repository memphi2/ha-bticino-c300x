"""The Smart Home panel in the release: build lock, notices and staging."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
import yaml
from panel_package_fixture import EASING, panel_checkout
from wlan_package_fixture import wlan_checkout

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import panel_build_lock as lock  # noqa: E402
import panel_package  # noqa: E402

FONTS = "scripts/generators/built_in_font/font_license"


def test_the_committed_lock_belongs_to_the_checked_out_panel() -> None:
    approved = lock.read_lock(ROOT)
    assert approved["lvgl"] == {"url": "https://github.com/lvgl/lvgl", "tag": "v9.6.1",
                                "commit": "a57f5f6880774798fed780267f0c7f7ed28e4973"}
    assert re.fullmatch(r"[0-9a-f]{64}", approved["binary_sha256"])
    assert approved["binary_size"] > 0
    assert approved["toolchain"]["target"] == "arm-linux-gnueabihf"
    # The lock names no private path of the machine that built it.
    text = json.dumps(approved).lower()
    assert not any(word in text for word in ("/home", "/[u]sers".replace("[u]", "u"), "sysroot"))


def test_the_panel_build_needs_an_explicit_system_root() -> None:
    makefile = (ROOT / "panel/Makefile").read_text()
    assert re.search(r"^C300X_DEVICE_SYSROOT \?=\s*$", makefile, re.M)


@pytest.mark.parametrize("change", ["edit", "add", "delete", "makefile_pin", "readme"])
def test_panel_input_changes_invalidate_the_lock(tmp_path, monkeypatch, change) -> None:
    root, binary = panel_checkout(tmp_path, monkeypatch)
    lock.validate_binary(binary, root=root)
    panel = root / "panel"
    if change == "edit":
        (panel / "main.c").write_text("int main(void) { return 1; }\n")
    elif change == "add":
        (panel / "extra.h").write_text("#define EXTRA 1\n")
    elif change == "delete":
        (panel / "main.c").unlink()
    elif change == "makefile_pin":
        makefile = panel / "Makefile"
        makefile.write_text(makefile.read_text().replace("LVGL_COMMIT := a57f", "LVGL_COMMIT := b57f"))
    else:
        # The README does not reach the executable.
        (panel / "README.md").write_text("notes\n")
        lock.validate_binary(binary, root=root)
        return
    with pytest.raises(ValueError, match="differ from checkout|another LVGL release"):
        lock.validate_binary(binary, root=root)


def test_a_different_executable_is_refused(tmp_path, monkeypatch) -> None:
    root, binary = panel_checkout(tmp_path, monkeypatch)
    for other in (binary + b"x", binary[:-1] + b"?"):
        with pytest.raises(ValueError, match="differs from reviewed build lock"):
            lock.validate_binary(other, root=root)


def test_generate_records_pins_toolchain_and_digest(tmp_path, monkeypatch) -> None:
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    executable = tmp_path / "c300x-panel"
    executable.write_bytes(b"\x7fELF\x01\x01" + bytes(12) + b"\x28\x00" + b"code")
    monkeypatch.setattr(lock, "toolchain", lambda: {"target": "arm-linux-gnueabihf", "cc": "gcc 1", "ld": "ld 1"})
    generated = lock.generate(executable, tmp_path / "lvgl", root=root)
    assert generated["binary_sha256"] == hashlib.sha256(executable.read_bytes()).hexdigest()
    assert generated["binary_size"] == executable.stat().st_size
    assert generated["lvgl"]["commit"] == lock.makefile_pins(root)["commit"]
    (root / lock.LOCK_PATH).write_text(json.dumps(generated))
    lock.validate_binary(executable.read_bytes(), root=root)
    executable.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00")
    with pytest.raises(ValueError, match="32-bit ARM"):
        lock.generate(executable, tmp_path / "lvgl", root=root)


def test_generate_says_when_the_agent_must_be_rebuilt(tmp_path, monkeypatch, capsys) -> None:
    """The agent compiles in the panel digest: a new one needs a new agent and agent lock."""
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    monkeypatch.setattr(lock, "toolchain", lambda: {"target": "arm-linux-gnueabihf", "cc": "gcc 1", "ld": "ld 1"})
    executable = tmp_path / "c300x-panel"
    lock_path = root / lock.LOCK_PATH
    for code, rebuild in ((b"code", True), (b"code", False), (b"other", True)):
        executable.write_bytes(b"\x7fELF\x01\x01" + bytes(12) + b"\x28\x00" + code)
        lock.write_lock(executable, tmp_path / "lvgl", lock_path, root=root)
        error = capsys.readouterr().err
        assert ("native_build_lock.py --generate" in error) is rebuild
        assert ("make -C native_agent armhf armhf-abi-check" in error) is rebuild
        assert json.loads(lock_path.read_text())["binary_sha256"] == hashlib.sha256(executable.read_bytes()).hexdigest()


def test_panel_notices_cover_every_compiled_component(tmp_path, monkeypatch) -> None:
    root, binary = panel_checkout(tmp_path, monkeypatch)
    lvgl = tmp_path / "lvgl"
    approved = lock.read_lock(root)
    notices = panel_package.panel_notices(lvgl, approved, root=root)
    for part in ("MIT licence\nCopyright (c) 2025 Example LVGL owner", "Montserrat example licence",
                 "Font Awesome example licence", "TJpgDec example licence",
                 "Copyright (c) 2014 Example Author", "GCC Runtime Library", "libc.so.6, libm.so.6", "libdl.so.2", "tslib",
                 approved["lvgl"]["commit"], "example-gcc 1.0"):
        assert part in notices
    # Only the easing comment of lv_math.c, not its code.
    assert "int a" not in notices and "int b" not in notices
    libs, sizes = panel_package.compiled_components(root)
    assert set(libs) <= set(panel_package.LVGL_LIBS)
    assert f"sizes {', '.join(map(str, sizes))} px" in notices
    files = panel_package.verified_files(binary)
    assert files == {"device_agent/c300x-panel": binary, "device_agent/PANEL_NOTICES": notices.encode()}


@pytest.mark.parametrize("name", ["LICENCE.txt", f"{FONTS}/Montserrat/OFL.txt", f"{FONTS}/FontAwesome5/LICENSE.txt",
                                  "src/libs/tjpgd/LICENSE.txt", "src/misc/lv_math.c"])
@pytest.mark.parametrize("damage", ["missing", "empty"])
def test_a_missing_notice_fails_the_build(tmp_path, monkeypatch, name, damage) -> None:
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    path = tmp_path / "lvgl" / name
    if damage == "missing":
        path.unlink()
    else:
        path.write_text(" \n")
    with pytest.raises(ValueError, match="panel notice"):
        panel_package.panel_notices(tmp_path / "lvgl", lock.read_lock(root), root=root)


def test_an_easing_source_without_its_notice_fails(tmp_path, monkeypatch) -> None:
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    (tmp_path / "lvgl/src/misc/lv_math.c").write_text(EASING.replace("cubic-bezier Reference:", "Reference:"))
    with pytest.raises(ValueError, match="cubic Bezier"):
        panel_package.panel_notices(tmp_path / "lvgl", lock.read_lock(root), root=root)


def test_a_newly_compiled_lvgl_library_needs_a_notice(tmp_path, monkeypatch) -> None:
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    makefile = root / "panel/Makefile"
    makefile.write_text(makefile.read_text().replace("src/libs/tjpgd ", "src/libs/tjpgd src/libs/lodepng "))
    with pytest.raises(ValueError, match="without a notice: lodepng"):
        panel_package.panel_notices(tmp_path / "lvgl", json.loads((root / lock.LOCK_PATH).read_text()), root=root)


@pytest.mark.parametrize("line", ["#define LV_USE_STDLIB_MALLOC LV_STDLIB_BUILTIN",
                                  "#define LV_USE_STDLIB_SPRINTF LV_STDLIB_BUILTIN",
                                  "#define LV_USE_OS LV_OS_FREERTOS"])
def test_lvgl_code_under_other_licences_stays_out(tmp_path, monkeypatch, line) -> None:
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    config = root / "panel/lv_conf.h"
    name = line.split()[1]
    text = re.sub(rf"^#define {name} .*$", line, config.read_text(), flags=re.M)
    config.write_text(text if line in text else text.replace("#endif", line + "\n#endif"))
    with pytest.raises(ValueError, match="lv_conf.h"):
        panel_package.panel_notices(tmp_path / "lvgl", json.loads((root / lock.LOCK_PATH).read_text()), root=root)


def test_the_makefile_compiles_what_the_notice_and_the_notice_file_name() -> None:
    libs, sizes = panel_package.compiled_components(ROOT)
    assert libs == ["rle", "tjpgd"]
    assert sizes == [14, 16, 18, 20, 24, 32, 48]
    config = (ROOT / "panel/lv_conf.h").read_text()
    # Size 14 is LVGL's default font; the others are switched on by the panel.
    assert sorted(int(size) for size in re.findall(r"LV_FONT_MONTSERRAT_(\d+) 1", config)) == sizes[1:]


def test_the_real_lvgl_tree_gives_the_expected_notices() -> None:
    lvgl = lock.default_lvgl()
    if not (lvgl / "LICENCE.txt").is_file():
        pytest.skip("the pinned LVGL tree is not fetched (make -C panel lvgl)")
    if lock.lvgl_commit(lvgl) != lock.makefile_pins(ROOT)["commit"]:
        pytest.skip("the LVGL tree is not the pinned release")
    notices = panel_package.panel_notices(lvgl, lock.read_lock(ROOT), root=ROOT)
    for part in ("Copyright (c) 2025 LVGL Kft", "Copyright (c) 2014 Gaëtan Renaudeau",
                 "Copyright 2011 The Montserrat Project Authors", "SIL OPEN FONT LICENSE Version 1.1",
                 "Font Awesome Free License", "Copyright (C) 2021, ChaN", "GCC Runtime Library Exception"):
        assert part in notices
    import sbom_runtime

    assert sbom_runtime.TJPGD_LICENSE_INFO["extractedText"] == (lvgl / "src/libs/tjpgd/LICENSE.txt").read_text()


def _builder():
    import build_hacs_release

    return build_hacs_release


def test_the_release_ships_the_panel_with_its_notices(tmp_path, monkeypatch) -> None:
    import stage_device_agent_bundle as stager
    from check_release_contents import validate_release_contents

    _root, binary = panel_checkout(tmp_path, monkeypatch)
    wlan_checkout(tmp_path, monkeypatch)
    agent = tmp_path / "agent"
    agent.write_bytes(b"synthetic-agent")
    monkeypatch.setattr(stager, "AGENT_BINARY", agent)
    builder = _builder()
    monkeypatch.setattr(builder, "PACKAGE_ROOT", tmp_path / "package")
    builder._prepare_package(builder._integration_version())
    staged = tmp_path / "package/device_agent"
    assert (staged / "c300x-panel").read_bytes() == binary
    assert (staged / "c300x-panel").stat().st_mode & 0o777 == 0o755
    assert b"Example LVGL owner" in (staged / "PANEL_NOTICES").read_bytes()
    bundle = json.loads((staged / "bundle.json").read_text())
    # The panel goes to the station's RAM through the agent, never with the agent bundle.
    assert all("panel" not in entry["path"].lower() for entry in bundle["files"])
    archive = tmp_path / "release.zip"
    builder._write_zip(archive)
    with zipfile.ZipFile(archive) as zipped:
        assert zipped.getinfo("device_agent/c300x-panel").external_attr >> 16 & 0o777 == 0o755
    validate_release_contents(archive)
    lock.validate_archive(archive, root=panel_package.ROOT)

    notices = staged / "PANEL_NOTICES"
    notices.write_bytes(notices.read_bytes().replace(b"Example", b"Other"))
    builder._write_zip(archive)
    with pytest.raises(ValueError, match="differs from checkout: device_agent/PANEL_NOTICES"):
        validate_release_contents(archive)
    (staged / "c300x-panel").unlink()
    notices.unlink()
    builder._write_zip(archive)
    with pytest.raises(ValueError, match="no Smart Home panel"):
        validate_release_contents(archive)


@pytest.mark.parametrize("problem", ["missing", "mismatch", "no_lvgl"])
def test_the_release_build_stops_without_a_reviewed_panel(tmp_path, monkeypatch, capsys, problem) -> None:
    root, _binary = panel_checkout(tmp_path, monkeypatch)
    wlan_checkout(tmp_path, monkeypatch)
    built = lock.default_binary(root)
    if problem == "missing":
        built.unlink()
    elif problem == "mismatch":
        built.write_bytes(b"another panel")
    else:
        (tmp_path / "lvgl/LICENCE.txt").unlink()
    builder = _builder()
    agent = tmp_path / "agent"
    agent.write_bytes(b"synthetic-agent")
    monkeypatch.setattr(builder, "AGENT_BINARY", agent)
    monkeypatch.setattr(sys.modules["stage_device_agent_bundle"], "AGENT_BINARY", agent)
    monkeypatch.setattr(builder, "PACKAGE_ROOT", tmp_path / "package")
    monkeypatch.setattr(builder, "_write_zip", lambda output: pytest.fail("wrote a release without the panel"))
    monkeypatch.setattr(sys, "argv", ["build_hacs_release.py", "--skip-build"])
    assert builder.main() == 1
    error = capsys.readouterr().err
    assert {"missing": "Missing panel executable", "mismatch": "differs from reviewed build lock",
            "no_lvgl": "Missing panel notice"}[problem] in error


def test_the_release_build_takes_a_named_panel_only_if_it_matches(tmp_path, monkeypatch, capsys) -> None:
    _root, _binary = panel_checkout(tmp_path, monkeypatch)
    builder = _builder()
    agent = tmp_path / "agent"
    agent.write_bytes(b"synthetic-agent")
    other = tmp_path / "other-panel"
    other.write_bytes(b"another panel")
    monkeypatch.setattr(builder, "AGENT_BINARY", agent)
    monkeypatch.setattr(builder, "_write_zip", lambda output: pytest.fail("wrote a release with another panel"))
    monkeypatch.setattr(sys, "argv", ["build_hacs_release.py", "--skip-build", "--panel-binary", str(other)])
    assert builder.main() == 1
    assert "differs from reviewed build lock" in capsys.readouterr().err


def test_a_draft_supplies_its_panel_only_when_it_matches_the_lock(tmp_path, monkeypatch) -> None:
    _root, binary = panel_checkout(tmp_path, monkeypatch)
    builder = _builder()
    draft = tmp_path / "draft.zip"
    for packaged, expected in ((binary, binary), (b"older panel", None), (None, None)):
        with zipfile.ZipFile(draft, "w") as zipped:
            zipped.writestr("manifest.json", "{}")
            if packaged is not None:
                zipped.writestr("device_agent/c300x-panel", packaged)
        restored = builder._panel_from_release_zip(draft)
        assert (restored and restored["device_agent/c300x-panel"]) == expected


def test_staged_panel_files_stay_out_of_git() -> None:
    ignored = (ROOT / ".gitignore").read_text().splitlines()
    for member in panel_package.MEMBERS:
        assert f"custom_components/bticino_c300x/{member}" in ignored


def test_the_workflows_fetch_lvgl_and_bind_the_panel_to_its_lock() -> None:
    release = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = release["jobs"]["publish"]["steps"]
    names = [step.get("name") for step in steps]
    resolve = next(step["run"] for step in steps if step.get("id") == "reusable-agent")
    assert "python scripts/panel_build_lock.py --check-inputs" in resolve
    assert "scripts/panel_build_lock.py --zip .release/reuse/ha-bticino-c300x.zip" in resolve
    fetch = names.index("Fetch the pinned LVGL release for the panel")
    assert steps[fetch]["run"].strip() == "make -C panel lvgl"
    binding = names.index("Bind packaged agent to selected build output")
    assert fetch < names.index("Build HACS release zip") < binding < names.index("Generate artifact attestation")
    assert 'scripts/panel_build_lock.py --zip "$RELEASE_ZIP"' in steps[binding]["run"]
    validate = yaml.safe_load((ROOT / ".github/workflows/validate.yml").read_text())
    run = "\n".join(step.get("run", "") for step in validate["jobs"]["validate"]["steps"])
    assert run.index("make -C panel lvgl") < run.index("make -C panel -j2 dev") < run.index("python scripts/check_validate.py")
    assert "python scripts/panel_build_lock.py --check-inputs" in run


def test_the_sbom_lists_the_panel_and_its_licences(tmp_path, monkeypatch) -> None:
    import importlib.util

    # Outside a release the writer runs without CI validation evidence.
    for name in ("GITHUB_ACTIONS", "CI", "C300X_VALIDATION_EVIDENCE"):
        monkeypatch.delenv(name, raising=False)

    spec = importlib.util.spec_from_file_location("write_release_assets", ROOT / "scripts/write_release_assets.py")
    assert spec is not None and spec.loader is not None
    writer = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = writer
    spec.loader.exec_module(writer)
    writer.validate_release_contents = lambda _path: None
    from spdx_tools.spdx.parser.parse_anything import parse_file
    from spdx_tools.spdx.validation.document_validator import (
        validate_full_spdx_document,
    )

    archive_path = tmp_path / "integration.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("device_agent/bundle.json", '{"agent_version":"4.0.0"}')
        archive.writestr("device_agent/armhf/c300x-agent-native", b"synthetic-agent")
        archive.writestr("device_agent/c300x-panel", b"synthetic-panel")
        archive.writestr("device_agent/PANEL_NOTICES", "notices")
    writer.write_release_assets(
        zip_path=archive_path, tag="v4.0.0", repository="example/repo",
        sha256sums_path=tmp_path / "SHA256SUMS", metadata_path=tmp_path / "build-metadata.json",
        sbom_path=tmp_path / "sbom.spdx.json",
    )
    sbom = json.loads((tmp_path / "sbom.spdx.json").read_text())
    packages = {package["name"]: package for package in sbom["packages"]}
    lvgl = packages["LVGL"]
    pins = json.loads((ROOT / "panel/build-lock.json").read_text())["lvgl"]
    assert lvgl["versionInfo"] == pins["tag"].removeprefix("v")
    assert pins["commit"] in lvgl["downloadLocation"]
    assert lvgl["licenseDeclared"] == "MIT"
    assert {
        "spdxElementId": packages["c300x-panel"]["SPDXID"],
        "relationshipType": "STATIC_LINK",
        "relatedSpdxElement": lvgl["SPDXID"],
    } in sbom["relationships"]
    panel_licence = packages["c300x-panel"]["licenseDeclared"]
    for licence in ("MIT", "OFL-1.1", "LicenseRef-TJpgDec", "GCC-exception-3.1"):
        assert licence in panel_licence
        assert licence in sbom["packages"][0]["licenseDeclared"]
    assert sbom["packages"][0]["licenseDeclared"].count("Apache-2.0") == 1
    assert [info["licenseId"] for info in sbom["hasExtractedLicensingInfos"]] == ["LicenseRef-TJpgDec"]
    assert validate_full_spdx_document(parse_file(str(tmp_path / "sbom.spdx.json"))) == []

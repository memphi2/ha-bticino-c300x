#!/usr/bin/env python3
"""Stage the native-agent bundle inside the integration package tree.

The repository keeps the ARMHF binary and generated device bundle out of git.
Local HA-test installs still need the same package shape as the HACS release,
so this helper stages those generated files before copying the custom component.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from c100x_bundle_builder import MEMBER as C100X_MEMBER
from c100x_bundle_builder import build as build_c100x_bundle
from device_file_strip import (
    DEVICE_SOURCE_FILES,
    EMBEDDED_SETTINGS,
    DeviceFileStripError,
    strip_device_file,
    strip_device_source,
)

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "bticino_c300x"
COMPONENT_SRC = ROOT / "custom_components" / DOMAIN
AGENT_BINARY = ROOT / "native_agent" / "build" / "armhf" / "c300x-agent-native"
AGENT_VERSION_FILE = ROOT / "native_agent" / "VERSION"
AGENT_API_VERSION = "2"
AGENT_UPDATE_FILE_SET_VERSION = 7
# An agent of 3.7.0 or earlier on firmware 3.0.x takes an update only from a
# package that declares this.
QT5_RECOVERY_VERSION = 1
LEGACY_MANIFEST_BUFFER_BYTES = 8192
# One package serves the Classe 300X and the Classe 100X. A C100X agent takes
# an update only from a package that says so.
C100X_COMPATIBLE = True
ARMHF_STRIP = "arm-linux-gnueabihf-strip"
FIREWALL_PATCH_MATERIAL = "c300x-native-agent-ipv4-firewall-v2-api-rtsp-talkback"
IPV6_FIREWALL_PATCH_MATERIAL = "c300x-native-agent-ipv6-firewall-v2-api-rtsp-talkback"
CONFIG_SCHEMA_MATERIAL = "c300x-native-agent-config-schema-v1"
# File-set 4 validates this path before it can install the new updater. It is
# inert bootstrap input only; file-set 5 and later never install it and remove its old
# installed counterpart transactionally on the second update pass.
LEGACY_BOOTSTRAP_QML = "device_agent/qml/C300XEnergyDistribution.qml"
LEGACY_BOOTSTRAP_CONTENT = b"import QtQuick 1.1\nItem {}\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--target",
        type=Path,
        default=COMPONENT_SRC,
        help="Integration package directory to stage into.",
    )
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Use the already built ARMHF agent binary.",
    )
    args = parser.parse_args()

    try:
        version = integration_version(COMPONENT_SRC)
        stage_bundle(args.target, version=version, skip_build=args.skip_build)
    except BundleStageError as err:
        sys.stderr.write(f"{err}\n")
        return 1
    return 0


class BundleStageError(Exception):
    """Raised when the native-agent bundle cannot be staged."""


def integration_version(component_dir: Path) -> str:
    """Return the integration version from a component manifest."""

    manifest_path = component_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise BundleStageError(f"Cannot read integration manifest: {manifest_path}") from err
    return str(manifest["version"])


def agent_version() -> str:
    """Return the native device-agent version independent from HA releases."""

    try:
        version = AGENT_VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError as err:
        raise BundleStageError(f"Cannot read native agent version: {AGENT_VERSION_FILE}") from err
    if not version:
        raise BundleStageError("Native agent version must not be empty")
    return version


def stage_bundle(
    component_dir: Path,
    *,
    version: str,
    skip_build: bool = False,
    agent_binary: Path | None = None,
) -> None:
    """Stage all native-agent files required by the config-flow installer."""

    component_dir = component_dir.resolve()
    if not skip_build:
        _run(["make", "-C", str(ROOT / "native_agent"), "BUILD_DIR=build/armhf", "clean"])
        _run(["make", "-C", str(ROOT / "native_agent"), "armhf", "armhf-abi-check"])
    binary = agent_binary or AGENT_BINARY
    if not binary.exists():
        raise BundleStageError(
            "Missing ARMHF agent binary. Run native_agent armhf build first."
        )
    native_version = agent_version()

    staged_files: list[Path] = []
    qml_files: list[Path] = []
    script_files: list[Path] = []
    runtime_files: list[Path] = []
    # Display files are written to the device as staged, so they are staged
    # without comments, blank lines and indentation; device_qml/ keeps them.
    for relative in DEVICE_SOURCE_FILES:
        if relative in EMBEDDED_SETTINGS:
            continue
        source = ROOT / "device_qml" / relative
        if not source.exists():
            raise BundleStageError(f"Missing native-agent bundle source: {source}")
        try:
            qml_files.append(
                strip_device_file(source, component_dir / "device_agent/qml" / relative)
            )
        except DeviceFileStripError as err:
            raise BundleStageError(str(err)) from err
    qml_patch_script = _copy(
        ROOT / "native_agent" / "scripts" / "qml_patch.sh",
        component_dir / "device_agent/scripts/qml_patch.sh",
    )
    _embed_settings(qml_patch_script)
    qml_files.append(qml_patch_script)
    script_files.append(qml_patch_script)
    remove_script = _copy(
        ROOT / "native_agent" / "scripts" / "remove_agent.sh",
        component_dir / "device_agent/scripts/remove_agent.sh",
    )
    script_files.append(remove_script)
    bootstrap_firewall_script = _copy(
        ROOT / "native_agent" / "scripts" / "bootstrap_firewall.sh",
        component_dir / "device_agent/scripts/bootstrap_firewall.sh",
    )
    script_files.append(bootstrap_firewall_script)
    init_script = _copy(
        ROOT / "custom_components" / "bticino_c300x" / "device_agent/init/c300x-native-agent",
        component_dir / "device_agent/init/c300x-native-agent",
    )
    script_files.append(init_script)
    runtime_files.append(
        _copy_agent_binary(binary, component_dir / "device_agent/armhf/c300x-agent-native")
    )
    try:
        c100x_payload = build_c100x_bundle(component_dir / C100X_MEMBER, root=ROOT)
    except (OSError, ValueError) as err:
        raise BundleStageError(f"Cannot stage C100X payload: {err}") from err
    # The adapter of the Classe 100X is in no group: a change of it alone is
    # neither a Display patch change nor a script change on a Classe 300X.
    _set_file_modes(qml_files, 0o644)
    _set_file_modes(script_files + [c100x_payload], 0o700)
    _set_file_modes(runtime_files, 0o700)
    legacy_bootstrap = component_dir / LEGACY_BOOTSTRAP_QML
    legacy_bootstrap.write_bytes(LEGACY_BOOTSTRAP_CONTENT)
    legacy_bootstrap.chmod(0o644)
    staged_files.extend(_unique_paths(runtime_files + script_files + qml_files + [c100x_payload, legacy_bootstrap]))
    file_entries = _file_entries(component_dir, staged_files)
    group_hashes = {
        "runtime_hash": _content_hash(component_dir, runtime_files),
        "script_hash": _content_hash(component_dir, script_files),
        "qml_patch_hash": _content_hash(component_dir, qml_files),
        "firewall_patch_hash": _content_hash(
            component_dir,
            [bootstrap_firewall_script],
            extra_material=FIREWALL_PATCH_MATERIAL,
        ),
        "ipv6_firewall_patch_hash": _content_hash(
            component_dir,
            [bootstrap_firewall_script],
            extra_material=IPV6_FIREWALL_PATCH_MATERIAL,
        ),
        "config_schema_hash": _content_hash(
            ROOT,
            [ROOT / "native_agent" / "config.example.json"],
            extra_material=CONFIG_SCHEMA_MATERIAL,
        ),
    }
    bundle_hash = _bundle_hash(
        agent_version=native_version,
        api_version=AGENT_API_VERSION,
        files=file_entries,
        group_hashes=group_hashes,
    )
    manifest_path = component_dir / "device_agent/bundle.json"
    manifest_text = json.dumps(
        {
            "version": native_version,
            "agent_version": native_version,
            "integration_version": version,
            "api_version": AGENT_API_VERSION,
            "update_file_set_version": AGENT_UPDATE_FILE_SET_VERSION,
            "qt5_recovery_version": QT5_RECOVERY_VERSION,
            "architecture": "armhf",
            "c100x_compatible": C100X_COMPATIBLE,
            "bundle_hash": bundle_hash,
            "agent": "device_agent/armhf/c300x-agent-native",
            "qml": "device_agent/qml",
            "files": file_entries,
            **group_hashes,
        },
        indent=2,
        sort_keys=True,
    ) + "\n"
    # Old agents must read the entire new manifest before installing the updater.
    # Keep room for their terminating NUL; a file-set bump cannot fix truncation.
    if len(manifest_text.encode("utf-8")) >= LEGACY_MANIFEST_BUFFER_BYTES:
        raise BundleStageError("Bundle manifest exceeds legacy updater buffer")
    manifest_path.write_text(manifest_text, encoding="utf-8")
    manifest_path.chmod(0o600)


def _embed_settings(script: Path) -> None:
    """Carry the new GUI files inside the script accepted by earlier updaters.

    The script puts them beside the other pages before it uses them.
    """
    marker = "    # C300X_EMBEDDED_DISPLAY_FILES"
    source = script.read_text(encoding="utf-8")
    if source.count(marker) != 1:
        raise BundleStageError("Missing unique settings payload marker")
    lines = ['    case "$1" in']
    for relative in EMBEDDED_SETTINGS:
        try:
            raw = (ROOT / "device_qml" / relative).read_text(encoding="utf-8")
            payload = strip_device_source(raw, name=relative)
        except (OSError, DeviceFileStripError) as err:
            raise BundleStageError(f"Cannot embed settings payload: {relative}: {err}") from err
        delimiter = "C300X_END_SETTINGS_FILE"
        if delimiter in payload.splitlines():
            raise BundleStageError("Embedded settings delimiter collision")
        lines.extend([
            f"        {relative})",
            '            mkdir -p "$(dirname "$SOURCE_DIR/$1")" || return 1',
            f"""            cat > "$SOURCE_DIR/$1.new" <<'{delimiter}' || return 1""",
            payload.rstrip("\n"), delimiter,
            "            ;;",
        ])
    lines.append("    esac")
    script.write_text(source.replace(marker, "\n".join(lines)), encoding="utf-8")


def _copy(source: Path, target: Path) -> Path:
    if not source.exists():
        raise BundleStageError(f"Missing native-agent bundle source: {source}")
    if source.resolve() == target.resolve():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return target


def _copy_agent_binary(source: Path, target: Path) -> Path:
    """Copy the ARMHF agent into the release bundle and strip release symbols."""

    copied = _copy(source, target)
    if copied.read_bytes()[:4] == b"\x7fELF":
        _run([ARMHF_STRIP, "--strip-unneeded", str(copied)])
    return copied


def _set_file_modes(paths: list[Path], mode: int) -> None:
    """Apply deterministic device bundle modes before hashing the manifest."""

    for path in paths:
        path.chmod(mode)


def _unique_paths(paths: list[Path]) -> list[Path]:
    """Return paths once while preserving their first logical occurrence."""

    seen: set[Path] = set()
    unique: list[Path] = []
    for path in paths:
        if path in seen:
            continue
        seen.add(path)
        unique.append(path)
    return unique


def _file_entries(component_dir: Path, files: list[Path]) -> list[dict[str, str | int]]:
    """Return deterministic file metadata for the staged device bundle."""

    entries: list[dict[str, str | int]] = []
    for path in sorted(files):
        relative_path = path.relative_to(component_dir).as_posix()
        entries.append(
            {
                "path": relative_path,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "size": path.stat().st_size,
                "mode": f"{path.stat().st_mode & 0o777:03o}",
            }
        )
    return entries


def _content_hash(
    component_dir: Path,
    files: list[Path],
    *,
    extra_material: str = "",
) -> str:
    """Return a stable hash for a logical device-artifact group."""

    digest = hashlib.sha256()
    if extra_material:
        digest.update(extra_material.encode())
        digest.update(b"\0")
    for path in sorted(files):
        digest.update(path.relative_to(component_dir).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _bundle_hash(
    *,
    agent_version: str,
    api_version: str,
    files: list[dict[str, str | int]],
    group_hashes: dict[str, str],
) -> str:
    """Return a stable hash for the complete native-agent device bundle."""

    payload = json.dumps(
        {
            "agent_version": agent_version,
            "api_version": api_version,
            "qt5_recovery_version": QT5_RECOVERY_VERSION,
            "files": files,
            "groups": group_hashes,
            "c100x_compatible": C100X_COMPATIBLE,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _run(args: list[str]) -> None:
    try:
        subprocess.run(args, cwd=ROOT, check=True)
    except subprocess.CalledProcessError as err:
        raise BundleStageError("Native-agent ARMHF build failed") from err


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Build a HACS release zip with the native C300X agent bundle and the Smart Home panel."""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import panel_build_lock
import panel_package
import wlan_filter_package
from manifest_version import read_integration_version
from native_build_lock import validate_archive
from stage_device_agent_bundle import AGENT_BINARY, stage_bundle

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "bticino_c300x"
COMPONENT_SRC = ROOT / "custom_components" / DOMAIN
RELEASE_ROOT = ROOT / ".release"
PACKAGE_ROOT = RELEASE_ROOT / "package"
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
PACKAGE_METADATA = (
    "LICENSE",
    "NOTICE",
    "PRIVACY.md",
    "SECURITY.md",
    "docs/legal.md",
    "docs/classe-100x/1-setup.md",
    "docs/classe-100x/2-use.md",
    "docs/classe-100x/3-display.md",
    "docs/classe-100x/4-troubleshooting.md",
    "docs/classe-100x/5-update-and-removal.md",
    "docs/c100x-backup.md",
)
# A link of a packaged page to a page or picture that is not in the package
# opens the release's copy on GitHub instead.
_LINK = re.compile(r'(\]\(|\b(?:src|href)=")([^)"\s]+)')
_PICTURE_SUFFIXES = (".gif", ".jpg", ".jpeg", ".png", ".svg", ".webp")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Package the already built ARMHF agent binary.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output zip path. Defaults to .release/ha-bticino-c300x.zip.",
    )
    parser.add_argument(
        "--reuse-agent-from-release-zip",
        type=Path,
        default=None,
        help=(
            "Extract the ARMHF agent binary from an existing HACS release zip. "
            "Requires the checkout's reviewed native build lock."
        ),
    )
    parser.add_argument(
        "--panel-binary",
        type=Path,
        default=None,
        help="Package this Smart Home panel executable; it must match panel/build-lock.json.",
    )
    args = parser.parse_args()

    version = _integration_version()
    wlan = None
    panel = None
    if args.reuse_agent_from_release_zip is not None:
        try:
            wlan = _restore_agent_from_release_zip(args.reuse_agent_from_release_zip)
            panel = _panel_from_release_zip(args.reuse_agent_from_release_zip)
        except (OSError, zipfile.BadZipFile, KeyError, ValueError) as err:
            sys.stderr.write(f"Cannot reuse ARMHF agent from release zip: {err}\n")
            return 1
    elif not args.skip_build:
        try:
            sysroot = _release_sysroot()
            abi_sysroots = _abi_sysroots()
            kernel_builds = _wlan_kernel_builds()
        except ValueError as err:
            sys.stderr.write(f"{err} Use --skip-build only with a verified existing agent binary.\n")
            return 1
        if not abi_sysroots:
            sys.stderr.write(
                "C300X_ABI_SYSROOTS is not set: the agent is checked only against "
                "C300X_DEVICE_SYSROOT, not against the newer firmware system roots.\n"
            )
        env = os.environ.copy()
        env["C300X_DEVICE_SYSROOT"] = str(sysroot)
        env["C300X_ABI_SYSROOTS"] = " ".join(str(path) for path in abi_sysroots)
        _run(["make", "-C", str(ROOT / "native_agent"), "BUILD_DIR=build/armhf", "clean"], env=env)
        _run(
            ["make", "-C", str(ROOT / "native_agent"), "armhf", "armhf-abi-check"],
            env=env,
        )
        if args.panel_binary is None:
            panel_make = ["make", "-C", str(ROOT / "panel"), *_panel_make_variables()]
            # Make enumerates LVGL sources when reading the Makefile.
            for target in ("clean", "lvgl", "armhf-check"):
                _run([*panel_make, target], env=env)
        # The WLAN modules are rebuilt as well; nothing left over from an earlier build is packaged.
        shutil.rmtree(wlan_filter_package.module_dir(), ignore_errors=True)
        for profile in WLAN_PROFILES:
            _run(["sh", str(ROOT / "wlan_filter/build.sh"), profile, str(kernel_builds[profile]),
                  str(wlan_filter_package.module_dir())], env=env)
    if not AGENT_BINARY.exists():
        sys.stderr.write("Missing ARMHF agent binary. Run without --skip-build first.\n")
        return 1

    output = args.output or RELEASE_ROOT / "ha-bticino-c300x.zip"
    try:
        if args.panel_binary is not None:
            panel = panel_package.verified_files(args.panel_binary.read_bytes())
        _prepare_package(version, wlan, panel)
    except (OSError, ValueError) as err:
        sys.stderr.write(f"Cannot prepare release: {err}\n")
        return 1
    _write_zip(output)
    sys.stdout.write(f"{output}\n")
    return 0


def _integration_version() -> str:
    return read_integration_version(COMPONENT_SRC / "manifest.json")


def _prepare_package(
    version: str, wlan: dict[str, bytes] | None = None, panel: dict[str, bytes] | None = None,
) -> None:
    if wlan is None:
        wlan = wlan_filter_package.verified_files()
    # The panel executable must match panel/build-lock.json and come with its
    # notices; without both there is no release.
    if panel is None:
        panel = panel_package.verified_files()
    if PACKAGE_ROOT.exists():
        shutil.rmtree(PACKAGE_ROOT)
    shutil.copytree(
        COMPONENT_SRC,
        PACKAGE_ROOT,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "device_agent/armhf", "wlan_filter", "*.ko", "c300x-panel", "PANEL_NOTICES",
        ),
    )

    stage_bundle(PACKAGE_ROOT, version=version, skip_build=True)
    wlan_filter_package.stage(PACKAGE_ROOT, wlan)
    panel_package.stage(PACKAGE_ROOT, panel)
    _copy_package_metadata(version)


def _copy_package_metadata(version: str) -> None:
    """Include legal/security metadata in the standalone HACS zip asset."""

    for relative_name in PACKAGE_METADATA:
        source = ROOT / relative_name
        target = PACKAGE_ROOT / relative_name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        target.write_bytes(packaged_document(relative_name, version))


def packaged_document(relative_name: str, version: str) -> bytes:
    """A metadata file as the package holds it: links leaving the package point to GitHub."""

    data = (ROOT / relative_name).read_bytes()
    if not relative_name.endswith(".md"):
        return data
    manifest = json.loads((COMPONENT_SRC / "manifest.json").read_text(encoding="utf-8"))
    repository = manifest["documentation"].rstrip("/")
    packaged = set(PACKAGE_METADATA)

    def absolute(match: re.Match[str]) -> str:
        target = match.group(2)
        path, anchor = (target.split("#", 1) + [""])[:2]
        if not path or re.match(r"[a-z][a-z0-9+.-]*:", path):
            return match.group(0)
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(relative_name), path))
        if resolved in packaged or resolved.startswith("../"):
            return match.group(0)
        kind = "raw" if resolved.lower().endswith(_PICTURE_SUFFIXES) else "blob"
        url = f"{repository}/{kind}/v{version}/{resolved}" + (f"#{anchor}" if anchor else "")
        return match.group(1) + url

    return _LINK.sub(absolute, data.decode("utf-8")).encode("utf-8")


def _write_zip(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(PACKAGE_ROOT.rglob("*")):
            if path.is_file():
                archive.writestr(_zip_info(path), path.read_bytes())


def _restore_agent_from_release_zip(zip_path: Path) -> dict[str, bytes]:
    validate_archive(zip_path, root=ROOT)
    with zipfile.ZipFile(zip_path) as archive:
        wlan = wlan_filter_package.verified_files(archive)
        data = archive.read("device_agent/armhf/c300x-agent-native")
    AGENT_BINARY.parent.mkdir(parents=True, exist_ok=True)
    AGENT_BINARY.write_bytes(data)
    AGENT_BINARY.chmod(0o700)
    return wlan


def _panel_from_release_zip(zip_path: Path) -> dict[str, bytes] | None:
    """The panel of an earlier build of this release, if it matches panel/build-lock.json."""
    with zipfile.ZipFile(zip_path) as archive:
        if panel_package.BINARY_MEMBER not in archive.namelist():
            return None
        binary = archive.read(panel_package.BINARY_MEMBER)
    if not panel_package.approved(binary):
        return None
    return panel_package.verified_files(binary)


def _panel_make_variables() -> list[str]:
    """Build cache and LVGL checkout, from C300X_PANEL_CACHE and C300X_PANEL_LVGL."""
    return [f"CACHE={panel_build_lock.default_cache()}", f"LVGL={panel_build_lock.default_lvgl()}"]


def _zip_info(path: Path) -> zipfile.ZipInfo:
    relative = path.relative_to(PACKAGE_ROOT)
    info = zipfile.ZipInfo(
        filename=relative.as_posix(),
        date_time=ZIP_TIMESTAMP,
    )
    info.compress_type = zipfile.ZIP_DEFLATED
    mode = path.stat().st_mode & 0o777
    if relative.parts[0] != "device_agent":
        # Checkout umasks differ between local builds and hosted CI. Device
        # bundle modes are already fixed explicitly by the bundle stager.
        mode = 0o755 if mode & 0o111 else 0o644
    info.external_attr = (stat.S_IFREG | mode) << 16
    return info


WLAN_PROFILES = ("c300x-1.7.19", "c300x-2.0.2", "c100x-1.5.8")


def _wlan_kernel_builds() -> dict[str, Path]:
    """Kernel build directories for the WLAN modules, from C300X_WLAN_KBUILDS.

    The variable holds one PROFILE=DIRECTORY pair per firmware, separated by spaces.
    """
    builds: dict[str, Path] = {}
    for item in os.environ.get("C300X_WLAN_KBUILDS", "").split():
        profile, _, directory = item.partition("=")
        if profile not in WLAN_PROFILES or not directory or profile in builds:
            raise ValueError(f"C300X_WLAN_KBUILDS has an unexpected entry: {item}")
        builds[profile] = Path(directory).expanduser()
    missing = [profile for profile in WLAN_PROFILES if profile not in builds]
    if missing:
        raise ValueError(
            "C300X_WLAN_KBUILDS does not name a kernel build directory for "
            + ", ".join(missing) + ": release builds rebuild the WLAN modules."
        )
    for profile, path in builds.items():
        if not (path / "Module.symvers").is_file():
            raise ValueError(f"No prepared kernel build for {profile}: {path}")
    return builds


def _release_sysroot() -> Path:
    """The system root the release agent is linked against, named by C300X_DEVICE_SYSROOT."""
    explicit = os.environ.get("C300X_DEVICE_SYSROOT", "").strip()
    if not explicit:
        raise ValueError(
            "C300X_DEVICE_SYSROOT is not set: release ARMHF builds need the system root "
            "of the oldest supported firmware."
        )
    path = Path(explicit).expanduser()
    if not _is_device_sysroot(path):
        raise ValueError(f"C300X_DEVICE_SYSROOT has no lib/libc.so.6: {path}.")
    return path


def _abi_sysroots() -> list[Path]:
    """The newer firmware system roots of C300X_ABI_SYSROOTS, separated by spaces."""
    paths = [Path(item).expanduser() for item in os.environ.get("C300X_ABI_SYSROOTS", "").split()]
    for path in paths:
        if not _is_device_sysroot(path):
            raise ValueError(f"C300X_ABI_SYSROOTS names a directory without lib/libc.so.6: {path}.")
    return paths


def _is_device_sysroot(path: Path) -> bool:
    return (path / "lib" / "libc.so.6").exists()


def _run(args: list[str], *, env: dict[str, str] | None = None) -> None:
    subprocess.run(args, cwd=ROOT, check=True, env=env)


if __name__ == "__main__":
    raise SystemExit(main())

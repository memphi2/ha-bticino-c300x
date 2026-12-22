#!/usr/bin/env python3
"""Record the reviewed Smart Home panel executable and the inputs it was built from.

The agent accepts only the panel digest of panel/build-lock.json, and the
release package ships only a panel binary with that digest. The lock names the
pinned LVGL release and the cross toolchain; the system root is not recorded,
because the executable links only dynamically to the C library of the oldest
firmware and the path of a local copy is private.

After the final reviewed changes of panel/ (from the repository root):
    make -C panel clean
    make -C panel lvgl
    C300X_DEVICE_SYSROOT=/path/to/sysroot make -C panel armhf-check
    python scripts/panel_build_lock.py --generate ~/.cache/c300x-panel/build/9.6.1/armhf/c300x-panel
    python scripts/panel_build_lock.py --check ~/.cache/c300x-panel/build/9.6.1/armhf/c300x-panel

The agent compiles in the panel digest of this lock and runs no other panel.
When the digest changes, --generate says so: rebuild native_agent and
regenerate native_agent/build-lock.json (see scripts/native_build_lock.py).

A rebuild of the same sources with the same toolchain gives the same bytes, so
--check passes on any machine with that toolchain.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = Path("panel/build-lock.json")
BINARY_MEMBER = "device_agent/c300x-panel"
LVGL_URL = "https://github.com/lvgl/lvgl"
# Files of panel/ that do not reach the executable.
NOT_INPUTS = {"README.md", "build-lock.json"}
ARMHF_CC = "arm-linux-gnueabihf-gcc"
ARMHF_LD = "arm-linux-gnueabihf-ld"
REBUILD_AGENT = (
    "The panel digest changed. The agent runs only the panel digest it was built with:\n"
    "    make -C native_agent clean\n"
    "    make -C native_agent armhf armhf-abi-check\n"
    "    python scripts/native_build_lock.py --generate native_agent/build/armhf/c300x-agent-native"
)


def makefile_pins(root: Path = ROOT) -> dict[str, str]:
    """The LVGL tag and commit panel/Makefile builds against."""
    text = (root / "panel/Makefile").read_text(encoding="utf-8")
    pins = {}
    for key, name in (("tag", "LVGL_TAG"), ("commit", "LVGL_COMMIT")):
        match = re.search(rf"^{name}\s*:=\s*(\S+)\s*$", text, re.M)
        if match is None:
            raise ValueError(f"panel/Makefile does not pin {name}")
        pins[key] = match.group(1)
    return pins


def input_digest(root: Path = ROOT) -> str:
    """Hash the sorted path/content pairs of panel/, new untracked files included."""
    directory = root / "panel"
    if not directory.is_dir():
        raise ValueError("missing panel input directory")
    entries = []
    for path in sorted(directory.rglob("*")):
        if path.parent == directory and path.name in NOT_INPUTS:
            continue
        if path.is_symlink():
            raise ValueError(f"symlink panel input: {path}")
        if not path.is_file():
            continue
        entries.append([path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()])
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def read_lock(root: Path = ROOT, lock_path: Path | None = None) -> dict[str, Any]:
    """The lock, refused when it does not belong to the checked-out panel sources."""
    path = lock_path or root / LOCK_PATH
    try:
        lock = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise ValueError(f"cannot read panel build lock: {path}") from err
    if not isinstance(lock, dict) or lock.get("schema") != 1:
        raise ValueError("unsupported panel build lock")
    if lock.get("lvgl") != {"url": LVGL_URL, **makefile_pins(root)}:
        raise ValueError("panel build lock names another LVGL release than panel/Makefile")
    if lock.get("inputs_sha256") != input_digest(root):
        raise ValueError("panel build lock inputs differ from checkout")
    digest = lock.get("binary_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid panel build lock binary SHA256")
    size = lock.get("binary_size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise ValueError("invalid panel build lock binary size")
    tools = lock.get("toolchain")
    if not isinstance(tools, dict) or not all(
        isinstance(tools.get(key), str) and tools[key] for key in ("target", "cc", "ld")
    ):
        raise ValueError("panel build lock does not name its toolchain")
    return lock


def validate_binary(data: bytes, *, root: Path = ROOT, lock_path: Path | None = None) -> dict[str, Any]:
    lock = read_lock(root, lock_path)
    if len(data) != lock["binary_size"] or hashlib.sha256(data).hexdigest() != lock["binary_sha256"]:
        raise ValueError("panel executable differs from reviewed build lock")
    return lock


def validate_archive(archive: Path, *, root: Path = ROOT, lock_path: Path | None = None) -> None:
    with zipfile.ZipFile(archive) as zipped:
        if zipped.namelist().count(BINARY_MEMBER) != 1:
            raise ValueError("missing or duplicate panel executable")
        validate_binary(zipped.read(BINARY_MEMBER), root=root, lock_path=lock_path)


def lvgl_commit(lvgl: Path) -> str:
    """The commit of an LVGL checkout."""
    result = subprocess.run(["git", "-C", str(lvgl), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"not an LVGL checkout: {lvgl}")
    return result.stdout.strip()


def _first_line(command: list[str]) -> str:
    try:
        output = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as err:
        raise ValueError(f"cannot run {command[0]}") from err
    return output.splitlines()[0].strip()


def toolchain() -> dict[str, str]:
    """The cross compiler and linker that produced the executable, as they name themselves."""
    return {"target": "arm-linux-gnueabihf",
            "cc": _first_line([os.environ.get("ARMHF_CC", ARMHF_CC), "--version"]),
            "ld": _first_line([os.environ.get("ARMHF_LD", ARMHF_LD), "--version"])}


def generate(binary: Path, lvgl: Path, *, root: Path = ROOT) -> dict[str, Any]:
    data = binary.read_bytes()
    # A 32-bit little-endian ARM executable.
    if data[:6] != b"\x7fELF\x01\x01" or data[18:20] != b"\x28\x00":
        raise ValueError("panel build lock requires the 32-bit ARM executable")
    pins = makefile_pins(root)
    if lvgl_commit(lvgl) != pins["commit"]:
        raise ValueError("the LVGL checkout is not the release panel/Makefile pins")
    return {"schema": 1,
            "lvgl": {"url": LVGL_URL, **pins},
            "toolchain": toolchain(),
            "inputs_sha256": input_digest(root),
            "binary_sha256": hashlib.sha256(data).hexdigest(),
            "binary_size": len(data)}


def write_lock(binary: Path, lvgl: Path, lock_path: Path, *, root: Path = ROOT) -> None:
    """Write the lock; say on stderr when the agent must be rebuilt for a new digest."""
    lock = generate(binary, lvgl, root=root)
    try:
        previous = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = None
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    if not isinstance(previous, dict) or previous.get("binary_sha256") != lock["binary_sha256"]:
        sys.stderr.write(REBUILD_AGENT + "\n")


def default_cache() -> Path:
    return Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))


def default_lvgl() -> Path:
    return Path(os.environ.get("C300X_PANEL_LVGL", default_cache() / "lvgl"))


def default_binary(root: Path = ROOT) -> Path:
    """Where `make -C panel station` writes the executable."""
    tag = makefile_pins(root)["tag"].removeprefix("v")
    return default_cache() / "build" / tag / "armhf" / "c300x-panel"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", type=Path, metavar="BINARY")
    mode.add_argument("--check", type=Path, metavar="BINARY")
    mode.add_argument("--zip", type=Path)
    mode.add_argument("--check-inputs", action="store_true")
    parser.add_argument("--lock", type=Path, default=ROOT / LOCK_PATH)
    parser.add_argument("--lvgl", type=Path, default=None, help="The pinned LVGL checkout.")
    args = parser.parse_args()
    if args.generate:
        write_lock(args.generate, args.lvgl or default_lvgl(), args.lock)
    elif args.check:
        validate_binary(args.check.read_bytes(), lock_path=args.lock)
    elif args.zip:
        validate_archive(args.zip, lock_path=args.lock)
    else:
        read_lock(lock_path=args.lock)


if __name__ == "__main__":
    main()

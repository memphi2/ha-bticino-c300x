"""Package the separate WLAN modules, never as agent bundle inputs."""

from __future__ import annotations

import argparse
import hashlib
import re
import stat
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = {"c300x-1.7.19.ko", "c300x-2.0.2.ko", "c100x-1.5.8.ko"}
SOURCES = {"COPYING", "README.md", "SHA256SUMS", "Kbuild", "build.sh", "kernel-build.patch", "station_llc.c", "xid.h"}


def module_dir() -> Path:
    """Where build.sh writes the modules: outside the agent build that `make clean` removes."""
    return ROOT / "wlan_filter/build"


def _sources() -> dict[str, bytes]:
    """Use the exact indexed blobs, never a draft's sources or checksum list."""
    tracked = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-files", "--stage", "-z", "--", "wlan_filter/", ":(exclude)wlan_filter/build/"],
    )
    files = {}
    for row in tracked.decode().split("\0"):
        if not row:
            continue
        meta, path = row.split("\t", 1)
        mode, digest, stage = meta.split()
        name = path.removeprefix("wlan_filter/")
        if mode not in {"100644", "100755"} or stage != "0" or name not in SOURCES:
            raise ValueError(f"Unexpected wlan_filter source: {path}")
        files[name] = subprocess.check_output(["git", "-C", str(ROOT), "cat-file", "blob", digest])
    if files.keys() != SOURCES or not all(files.values()):
        raise ValueError("Incomplete wlan_filter sources in Git")
    return files


def _pins(data: bytes) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in data.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (\S+)", line)
        if not match or match[2] not in MODULES or match[2] in pins:
            raise ValueError("Invalid wlan_filter/SHA256SUMS")
        pins[match[2]] = match[1]
    if pins.keys() != MODULES:
        raise ValueError("Incomplete wlan_filter/SHA256SUMS")
    return pins


def verified_files(source: Path | zipfile.ZipFile | None = None) -> dict[str, bytes]:
    """Read verified bytes once, from local outputs, a staged release or a draft."""
    files = _sources()
    pins = _pins(files["SHA256SUMS"])
    expected = MODULES if source is None else MODULES | SOURCES
    if isinstance(source, zipfile.ZipFile):
        entries = [item for item in source.infolist()
                   if item.filename.startswith("wlan_filter/") or item.filename.endswith(".ko")]
        if (len(entries) != len(expected)
                or {item.filename for item in entries} != {f"wlan_filter/{name}" for name in expected}
                or any(stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG) for item in entries)):
            raise ValueError("Unexpected wlan_filter archive entries")
        supplied = {name: source.read(f"wlan_filter/{name}") for name in expected}
    else:
        directory = source or module_dir()
        if (directory.is_symlink() or not directory.is_dir()
                or {p.name for p in directory.iterdir()} != expected
                or any((directory / name).is_symlink() or not (directory / name).is_file() for name in expected)):
            raise ValueError(f"Missing or unexpected wlan_filter files in {directory}")
        supplied = {name: (directory / name).read_bytes() for name in expected}
    for name, digest in pins.items():
        if hashlib.sha256(supplied[name]).hexdigest() != digest:
            raise ValueError(f"wlan_filter checksum mismatch: {name}")
        files[name] = supplied[name]
    if source is not None and files != supplied:
        raise ValueError("wlan_filter sources differ from Git")
    return {f"wlan_filter/{name}": data for name, data in files.items()}


def stage(target: Path, files: dict[str, bytes]) -> None:
    (target / "wlan_filter").mkdir()
    for name, data in files.items():
        (target / name).write_bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--release", type=Path)
    args = parser.parse_args()
    stage(args.target, verified_files(args.release))

"""Synthetic, independently tracked WLAN sources and local build outputs."""

import hashlib
import subprocess


def wlan_checkout(tmp_path, monkeypatch):
    import wlan_filter_package

    root = tmp_path / "filter-checkout"
    source = root / "wlan_filter"
    source.mkdir(parents=True)
    build = root / "wlan_filter/build"
    build.mkdir(parents=True)
    for name in ("COPYING", "README.md", "Kbuild", "build.sh", "kernel-build.patch", "station_llc.c", "xid.h"):
        (source / name).write_bytes(f"original {name}\n".encode())
    pins = []
    for profile in ("c300x-1.7.19", "c300x-2.0.2", "c100x-1.5.8"):
        module = build / f"{profile}.ko"
        module.write_bytes(profile.encode())
        pins.append(f"{hashlib.sha256(module.read_bytes()).hexdigest()}  {module.name}\n")
    (source / "SHA256SUMS").write_text("".join(pins))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "--", "wlan_filter"], check=True)
    monkeypatch.setattr(wlan_filter_package, "ROOT", root)
    return root

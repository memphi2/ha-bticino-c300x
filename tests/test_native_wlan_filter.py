"""WLAN maintenance admission and packet selection, without loading a module."""

import base64
import hashlib
import json
import subprocess
import zlib
from pathlib import Path

from test_native_agent_maintenance_jobs import binary as binary
from test_native_agent_maintenance_jobs import lab as lab
from test_native_agent_maintenance_jobs import (
    maintenance_options as maintenance_options,
)
from test_native_agent_maintenance_jobs import response

from native_agent.test.smoke import TOKEN

ROOT = Path(__file__).resolve().parents[1]
PATH = "/api/v1/maintenance/wlan-filter"


def test_filter_requires_maintenance_and_matching_device(lab):
    payload = {"confirm": "set_wlan_filter", "enabled": True, "module": "AAAA"}
    for data in (None, payload):
        response(lab.request(PATH, data, headers={}), 401)
        response(lab.request(PATH, data, headers={"Authorization": "Bearer " + TOKEN}), 403)
    assert response(lab.request(PATH)) == {
        "ok": True, "supported": False, "enabled": False, "active": False,
        "profile": "", "reason": "not_supported",
    }
    for invalid in ({"enabled": True}, {**payload, "enabled": "true"}):
        response(lab.request(PATH, invalid), 400)
    assert response(lab.request(PATH, payload), 409)["error"] == "not_supported"


def test_only_null_sap_responses_match(tmp_path):
    exe = tmp_path / "xid"
    subprocess.run(["cc", "-O2", "-I", ROOT / "wlan_filter", "-x", "c", "-", "-o", exe],
                   input=b"""
#include "xid.h"
int main(void) {
    for (unsigned i = 0; i < 16777216; i++) {
        unsigned char bytes[] = {i >> 16, i >> 8, i};
        if (station_xid_response(bytes, 3) != (i == 0x1af || i == 0x1bf)) return 1;
        if (station_xid_response(bytes, 2)) return 2;
    }
    return 0;
}
""", check=True)
    subprocess.run([exe], check=True)


def test_pinned_filter_install_and_stop(tmp_path):
    exe = tmp_path / "filter"
    src = ROOT / "native_agent/src"
    subprocess.run([
        "cc", "-O2", "-ffunction-sections", "-Wl,--gc-sections",
        "-Wl,--wrap=syscall,--wrap=fopen,--wrap=uname,--wrap=c300x_sha256_file_hex",
        "-I", src, ROOT / "native_agent/test/wlan_filter_test.c",
        src / "device_profile.c", src / "json_util.c", src / "json_parse.c", src / "media_base64.c", src / "sha256.c", "-ldl", "-o", exe,
    ], check=True)
    for index, name in enumerate(("c300x-1.7.19", "c300x-2.0.2", "c100x-1.5.8")):
        path = ROOT / "wlan_filter/build" / f"{name}.ko"
        data = bytes(range(32))
        for module in (data, path.read_bytes()) if path.exists() else (data,):
            digest = hashlib.sha256(data).hexdigest() if module == data else "real"
            body = json.dumps({"module": base64.b64encode(zlib.compress(module, 9)).decode()})
            assert len(body) < 6144
            subprocess.run([exe, str(index), digest, body], cwd=tmp_path, check=True)


def test_the_module_source_names_everything_needed_to_rebuild_it():
    """GPL corresponding source: the kernel tree, its patch, the configuration and the compiler."""
    root = Path(__file__).resolve().parents[1]
    readme = " ".join((root / "wlan_filter/README.md").read_text(encoding="utf-8").split())
    for needed in ("c27010d99a3d91703ea2d1a3f9630a9dedc3f86f", "kernel-build.patch", "/proc/config.gz",
                   "HOSTCFLAGS=-fcommon", 'KCFLAGS="-march=armv7-a -Wa,-march=armv7-a"',
                   "olddefconfig vmlinux modules", "GCC 15.2.0"):
        assert needed in readme, needed
    patch = (root / "wlan_filter/kernel-build.patch").read_text(encoding="utf-8")
    assert patch.startswith("# SPDX-License-Identifier: GPL-2.0-only\n") and "diff --git" in patch
    notice = " ".join((root / "NOTICE").read_text(encoding="utf-8").split())
    assert "distributed separately" not in notice
    assert "The release package carries the three modules" in notice


def test_the_pinned_modules_belong_to_the_current_source():
    """The kernel hashes the whole source text into a module, comments included.

    Any edit below needs all three modules rebuilt with build.sh, their new
    digests in SHA256SUMS and in the agent, and then both values here.
    """
    root = Path(__file__).resolve().parents[1]

    def digest(*names):
        return hashlib.sha256(b"\0".join((root / "wlan_filter" / name).read_bytes() for name in names)).hexdigest()

    assert (digest("Kbuild", "station_llc.c", "xid.h"), digest("SHA256SUMS")) == (
        "dcd5fc4ce00ee7c3dbb08942e735c7dce9cbe1bd834ddccbe4c75bc5b26b0765",
        "4600aa1bf83a0e49946bb2a1146435190e2e9722d903018a980fc77b6c649deb",
    )
    agent = (root / "native_agent/src/wlan_filter.c").read_text(encoding="utf-8")
    for line in (root / "wlan_filter/SHA256SUMS").read_text(encoding="ascii").splitlines():
        module, name = line.split()
        profile = name.removesuffix(".ko")
        entry = agent.split(f'"{profile}"', 1)[1].split("}", 1)[0]
        assert module in entry, name

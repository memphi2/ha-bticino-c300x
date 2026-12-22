"""Own lifecycle tests, with generated portable fixtures.

Working copies and compiled probes stay in pytest's temporary directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "native_agent/src"
STOCK = "97b61ad80e67c1b3ea494956568645b93c7fe3ef359f77af9c7e2ad6dff1bf9e"
PATCHED = "baac8d478db5c4ae1baa46da963b379941d2952cfe047f3030b6a3182579821c"
STOCK_2_0_2 = "e08227abb4bbc8ec47cdb6a2cf875c1b32c70ad0a295482b5ee7d73672b7479b"
PATCHED_2_0_2 = "b8b278f801284f8e573700554054e886e5ab256c08f09a609c15bdff2bb73e1d"
MEDIA_NAME = list("b?_a?_m?d?a")
for _offset, _letter in ((1, "t"), (4, "v"), (7, "e"), (9, "i")):
    MEDIA_NAME[_offset] = _letter
MEDIA_NAME = "".join(MEDIA_NAME)
GENERATED = bytes(186932)
GENERATED_2_0_2 = bytearray(GENERATED)
GENERATED_2_0_2[0x1A0:0x1B4] = bytes(range(1, 21))
GENERATED_2_0_2 = bytes(GENERATED_2_0_2)


def replace_words(original, *, lcd=False):
    data = bytearray(original)
    data[0x14A24:0x14A28] = bytes.fromhex("327ea0e3" if lcd else "0f7da0e3")
    data[0x14DE4:0x14DE8] = bytes.fromhex("325ea0e3" if lcd else "0f5da0e3")
    return bytes(data)


HARNESS = r"""
#define _GNU_SOURCE
#define _LARGEFILE64_SOURCE 1
#include "media_geometry_patch.h"
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
static int proc_fd = -1;
int __real_open(const char *path, int flags, ...);
int __wrap_open(const char *path, int flags, ...) {
    mode_t mode = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap,flags); mode = va_arg(ap,int); va_end(ap); }
    if (!strcmp(path,"/proc/123/exe") && proc_fd >= 0) return dup(proc_fd);
    return __real_open(path,flags,mode);
}
int main(int argc, char **argv) {
    int ok = 1;
    const char *error = "";
    if (argc < 2) return 2;
    if (!strcmp(argv[1],"name")) {
        char name[32], short_name[2] = {'x','y'};
        int ok = c300x_media_geometry_process_name(name,sizeof(name));
        int short_ok = c300x_media_geometry_process_name(short_name,sizeof(short_name));
        printf("{\"name\":\"%s\",\"ok\":%d,\"short_ok\":%d,\"unchanged\":%d}\n",
            name,ok,short_ok,short_name[0]=='x' && short_name[1]=='y');
        return 0;
    }
    if (!strcmp(argv[1],"apply")) ok = c300x_media_geometry_apply(argv[2][0]-'0', &error);
    else if (!strcmp(argv[1],"running")) {
        if (argc > 2) { proc_fd = open(argv[2],O_RDONLY); if (unlink(argv[2])) return 3; }
        printf("{\"state\":%d}\n",c300x_media_geometry_running_state(argc > 2 ? 123 : getpid()));
        return 0;
    }
    printf("{\"ok\":%d,\"state\":%d,\"error\":\"%s\"}\n",
        ok,c300x_media_geometry_state(NULL),error);
    return 0;
}
"""


@pytest.fixture(
    scope="module",
    params=["generated", "generated-2.0.2"],
)
def probe(tmp_path_factory, request):
    return build_probe(tmp_path_factory.mktemp("geometry-build"), request.param, [
            f'-DC300X_MEDIA_GEOMETRY_STOCK_SHA256="{hashlib.sha256(GENERATED).hexdigest()}"',
            f'-DC300X_MEDIA_GEOMETRY_PATCHED_SHA256="{hashlib.sha256(replace_words(GENERATED)).hexdigest()}"',
            f'-DC300X_MEDIA_GEOMETRY_STOCK_SHA256_2_0_2="{hashlib.sha256(GENERATED_2_0_2).hexdigest()}"',
            f'-DC300X_MEDIA_GEOMETRY_PATCHED_SHA256_2_0_2="{hashlib.sha256(replace_words(GENERATED_2_0_2)).hexdigest()}"',
            f'-DC300X_MEDIA_GEOMETRY_LCD_SHA256="{hashlib.sha256(replace_words(GENERATED, lcd=True)).hexdigest()}"',
            f'-DC300X_MEDIA_GEOMETRY_LCD_SHA256_2_0_2="{hashlib.sha256(replace_words(GENERATED_2_0_2, lcd=True)).hexdigest()}"',
    ])


def build_probe(folder, name, defines):
    """The harness with the agent's patch code; the pins come from the defines or the source."""
    harness = folder / "probe.c"
    harness.write_text(HARNESS)
    binary = folder / f"probe-{name}"
    subprocess.run(
        [
            "gcc",
            "-std=c11",
            "-O2",
            # Fortified, open() becomes __open_2, which --wrap does not see.
            "-U_FORTIFY_SOURCE",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-pedantic",
            *defines,
            "-I",
            str(SRC),
            str(harness),
            # Built here: it reads the pins above, and the wrapped open is its own.
            str(SRC / "media_geometry_patch.c"),
            str(agent_archive()),
            "-pthread",
            "-ldl",
            "-Wl,--wrap=open",
            "-o",
            str(binary),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return binary


def variant_image(probe, *, other=False):
    second = probe.name.endswith("2.0.2") != other
    return GENERATED_2_0_2 if second else GENERATED


def overlay_env(folder, target):
    return {
        **os.environ,
        "C300X_MEDIA_GEOMETRY_TARGET": str(target),
        "C300X_OVERLAY_EMULATE": "1",
        "C300X_OVERLAY_RUN": str(folder / "overlay-run"),
        "C300X_OVERLAY_STORE": str(folder / "overlay"),
    }


@pytest.fixture
def lab(tmp_path, probe):
    original = variant_image(probe)
    target = tmp_path / "media-target"
    target.write_bytes(original)
    target.chmod(0o751)

    def run(action="state", enable=1, extra=None):
        result = subprocess.run(
            [str(probe), action, str(extra or enable)],
            check=True,
            timeout=5,
            capture_output=True,
            text=True,
            env=overlay_env(tmp_path, target),
        )
        return json.loads(result.stdout)

    return target, original, run


def patched(original):
    data = replace_words(original)
    if original not in (GENERATED, GENERATED_2_0_2):
        expected = {STOCK: PATCHED, STOCK_2_0_2: PATCHED_2_0_2}[
            hashlib.sha256(original).hexdigest()
        ]
        assert hashlib.sha256(data).hexdigest() == expected
    return data


def test_round_trip_keeps_owner_and_mode_and_writes_once(lab):
    target, original, run = lab
    before = target.stat()
    assert run("apply") == {"ok": 1, "state": 1, "error": ""}
    assert target.read_bytes() == patched(original)
    after = target.stat()
    assert (after.st_uid, after.st_gid, after.st_mode) == (before.st_uid, before.st_gid, before.st_mode)
    assert run("apply", enable=0)["state"] == 0
    assert target.read_bytes() == original
    assert target.stat().st_ino == before.st_ino
    assert run("apply", enable=0)["ok"] == 1


def test_lcd_patch_switches_both_ways_and_restores_stock(lab):
    target, original, run = lab
    for mode in (2, 1, 2):
        result = run("apply", enable=mode)
        assert result["ok"] == 1 and result["state"] == mode
        assert target.read_bytes() == replace_words(original, lcd=mode == 2)
    assert run("apply", enable=0)["state"] == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize("mutation", ["partial", "extra", "short", "unrelated", "build_id", "patched"])
def test_an_executable_that_is_no_verified_original_is_left_alone(lab, mutation):
    target, original, run = lab
    data = bytearray(original)
    if mutation == "partial":
        data[0x14A24:0x14A28] = bytes.fromhex("0f7da0e3")
    if mutation == "extra":
        data += b"x"
    if mutation == "short":
        data.pop()
    if mutation == "unrelated":
        data[123] ^= 1
    if mutation == "build_id":
        data[0x1A0] ^= 0x80
    if mutation == "patched":
        data = patched(original)
    target.write_bytes(data)
    for mode in (0, 1, 2):
        result = run("apply", enable=mode)
        assert result["ok"] == 0 and result["error"] == "geometry_target_invalid"
    assert target.read_bytes() == data


def test_a_symlink_and_an_unknown_mode_are_refused(lab):
    target, original, run = lab
    assert run("apply", enable=3)["error"] == "invalid_geometry"
    victim = target.with_name("victim")
    target.rename(victim)
    target.symlink_to(victim)
    assert run("apply")["ok"] == 0
    assert victim.read_bytes() == original


def test_held_patches_name_themselves(lab):
    target, original, run = lab
    (target.parent / "overlay").mkdir()
    (target.parent / "overlay/held").write_text("3\n")
    assert run("apply") == {"ok": 0, "state": 0, "error": "overlay_held"}
    assert target.read_bytes() == original


def test_running_helper_reads_the_running_executable_not_the_one_at_its_path(lab):
    target, original, run = lab
    target.write_bytes(patched(original))
    old = target.with_name("running-stock")
    old.write_bytes(original)
    assert run("running", extra=old)["state"] == 0
    assert not old.exists()
    assert run()["state"] == 1


def test_exact_process_name_and_short_buffer(lab):
    _, _, run = lab
    assert run("name") == {"name": MEDIA_NAME, "ok": 1, "short_ok": 0, "unchanged": 1}

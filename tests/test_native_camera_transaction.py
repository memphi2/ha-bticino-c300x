"""Fault injection for the coupled camera configuration and executable update."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive
from test_native_camera_quality import SETTINGS, STACK, WHOLE_PICTURE

ROOT = Path(__file__).resolve().parents[1]
HARNESS = r'''
#define _GNU_SOURCE
#include "camera_files.h"
#include "camera_update.h"
#include "device_file.h"
#include "overlay.h"
#include "media_geometry_patch.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static int state = 0, failed = 0;
static const char *mode, *crop_path;
enum c300x_media_geometry_state c300x_media_geometry_state(const char *path) {
    (void)path;
    return state;
}
int c300x_media_geometry_apply(int enable, const char **error) {
    state = enable;
    if (enable && !strcmp(mode,"binary")) { *error = "geometry_write_failed"; return 0; }
    if (enable && !strcmp(mode,"final_readback")) {
        if (!c300x_device_file_write(crop_path,"damaged",7)) return 0;
    }
    return 1;
}
int __real_c300x_overlay_put(const char *path, const void *data, size_t len, char *error, size_t error_len);
int __wrap_c300x_overlay_put(const char *path, const void *data, size_t len, char *error, size_t error_len) {
    if (!strcmp(path,crop_path) && ((!strcmp(mode,"crop_write") && !failed) || !strcmp(mode,"crop_stuck"))) {
        failed = 1;
        snprintf(error, error_len, "overlay_store_failed");
        return 0;
    }
    return __real_c300x_overlay_put(path,data,len,error,error_len);
}
int main(int argc, char **argv) {
    if (argc != 4 && argc != 5) return 2;
    const char *settings_path = argv[1];
    crop_path = argv[2]; mode = argv[3];
    int low = argc == 5 && !strcmp(argv[4],"low");
    int geometry_change = argc == 4;
    int crop_only = argc == 5 && !strcmp(argv[4],"crop");
    struct c300x_camera_values before, after;
    if (!c300x_camera_files_read(low,settings_path,crop_path,&before)) return 3;
    after = before;
    if (!crop_only) after.fps = 24;
    if (geometry_change || crop_only) {
        after.crop[0] = 8; after.crop[1] = 0; after.crop[2] = 704; after.crop[3] = 576;
    }
    const char *error = "";
    int ok = c300x_camera_update(low,&before,&after,0,geometry_change,settings_path,crop_path,&error);
    printf("{\"ok\":%d,\"state\":%d,\"error\":\"%s\"}\n",ok,state,error);
    return 0;
}
'''


@pytest.fixture(scope="module")
def transaction_probe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("camera-transaction")
    source = folder / "probe.c"
    source.write_text(HARNESS)
    output = folder / "probe"
    subprocess.run([
        "gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-pedantic",
        "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", "-I", str(ROOT / "native_agent/src"),
        str(source), str(agent_archive()), "-pthread", "-ldl",
        "-Wl,--wrap=c300x_overlay_put",
        "-o", str(output),
    ], capture_output=True, check=True, text=True)
    return output


def _env(folder: Path) -> dict[str, str]:
    return {**os.environ, "C300X_OVERLAY_EMULATE": "1", "C300X_OVERLAY_RUN": str(folder / "overlay-run"),
            "C300X_OVERLAY_STORE": str(folder / "overlay")}


@pytest.mark.parametrize(("fault", "error"), [
    ("crop_write", "write_failed"),
    ("binary", "geometry_write_failed"),
    ("final_readback", "target_state_mismatch"),
    ("none", ""),
])
def test_faults_restore_exact_pre_request_state(transaction_probe: Path, tmp_path: Path, fault: str, error: str) -> None:
    settings, crop = tmp_path / "settings", tmp_path / "crop"
    settings.write_text(SETTINGS)
    crop.write_text(STACK)
    settings.chmod(0o640)
    crop.chmod(0o644)
    result = subprocess.run([str(transaction_probe), str(settings), str(crop), fault],
                            capture_output=True, check=True, text=True,
                            env=_env(tmp_path))
    body = json.loads(result.stdout)
    if fault == "none":
        assert body["ok"] == 1 and body["state"] == 1
        assert settings.read_text() == SETTINGS.replace("FpsRtpH=15", "FpsRtpH=24")
        assert crop.read_text() == WHOLE_PICTURE
    else:
        assert {key: body[key] for key in ("ok", "state", "error")} == {"ok": 0, "state": 0, "error": error}
        assert settings.read_text() == SETTINGS
        assert crop.read_text() == STACK
    assert settings.stat().st_mode & 0o777 == 0o640
    assert crop.stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("profile", ["high", "low", "crop"])
def test_one_changed_file_leaves_the_other_alone(transaction_probe: Path, tmp_path: Path, profile: str) -> None:
    settings, crop = tmp_path / "settings", tmp_path / "crop"
    settings.write_text(SETTINGS)
    if profile != "low":
        crop.write_text(STACK)
    result = subprocess.run([str(transaction_probe), str(settings), str(crop), "none", profile],
                            capture_output=True, check=True, text=True, timeout=5, env=_env(tmp_path))
    assert json.loads(result.stdout) == {"ok": 1, "state": 0, "error": ""}
    stream = "L=10" if profile == "low" else "H=15"
    assert settings.read_text() == (SETTINGS if profile == "crop" else SETTINGS.replace(
        f"FpsRtp{stream}", f"FpsRtp{stream[0]}=24"))
    assert len(list((tmp_path / "overlay").glob("*.overlay"))) == 1
    if profile == "low":
        assert not crop.exists()
    else:
        assert crop.read_text() == (WHOLE_PICTURE if profile == "crop" else STACK)


def test_a_cut_that_cannot_be_written_leaves_both_files(transaction_probe: Path, tmp_path: Path) -> None:
    settings, crop = tmp_path / "settings", tmp_path / "crop"
    settings.write_text(SETTINGS)
    crop.write_text(STACK)
    result = subprocess.run([str(transaction_probe), str(settings), str(crop), "crop_stuck"],
                            capture_output=True, check=True, text=True, timeout=5, env=_env(tmp_path))
    # The cut never changed, so there is nothing of it to put back.
    assert json.loads(result.stdout)["error"] == "write_failed"
    assert settings.read_text() == SETTINGS and crop.read_text() == STACK

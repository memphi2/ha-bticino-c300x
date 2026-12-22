"""Build the smart-home panel and run its host self-tests.

The scaler test needs only a C compiler. The others need the pinned LVGL
release outside the checkout (C300X_PANEL_LVGL, or the Makefile's default
cache).
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "panel"
LVGL = Path(
    os.environ.get("C300X_PANEL_LVGL", Path.home() / ".cache/c300x-panel/lvgl")
)

SCALE_CHECK = r"""
#include "scale.h"
#include <stdio.h>
#include <string.h>
static uint32_t source[SOURCE_WIDTH * SOURCE_HEIGHT];
static uint32_t screen[SCREEN_WIDTH * SCREEN_HEIGHT];
int main(void)
{
    for (int y = 0; y < SOURCE_HEIGHT; y++)
        for (int x = 0; x < SOURCE_WIDTH; x++)
            source[y * SOURCE_WIDTH + x] = x < SOURCE_WIDTH / 2 ? 0x000000 : 0xffffff;
    memset(screen, 0x55, sizeof screen);
    /* Only the pixels whose filter reaches the changed area are written. */
    scale_area(source, screen, SCREEN_WIDTH, 10, 10, 10, 10);
    int written = 0;
    for (int i = 0; i < SCREEN_WIDTH * SCREEN_HEIGHT; i++)
        written += screen[i] != 0x55555555;
    if (written < 1 || written > 4) return 1;
    scale_area(source, screen, SCREEN_WIDTH, 0, 0, SOURCE_WIDTH - 1, SOURCE_HEIGHT - 1);
    /* Opaque, black left, white right, one blended column pair at the edge. */
    for (int y = 0; y < SCREEN_HEIGHT; y++) {
        const uint32_t *row = screen + y * SCREEN_WIDTH;
        if (row[0] != 0xff000000u || row[SCREEN_WIDTH - 1] != 0xffffffffu) return 2;
        for (int x = 1; x < SCREEN_WIDTH; x++)
            if ((row[x] & 0xff) < (row[x - 1] & 0xff)) return 3;
    }
    puts("ok");
    return 0;
}
"""


def test_scaler_writes_only_affected_pixels_and_keeps_edges(tmp_path):
    compiler = shutil.which(os.environ.get("CC", "cc"))
    if compiler is None:
        pytest.skip("no C compiler")
    (tmp_path / "check.c").write_text(SCALE_CHECK)
    binary = tmp_path / "check"
    subprocess.run(
        [compiler, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", f"-I{PANEL}",
         str(tmp_path / "check.c"), str(PANEL / "scale.c"), "-o", str(binary)],
        check=True, timeout=60,
    )
    assert subprocess.run([binary], capture_output=True, text=True, timeout=10).stdout == "ok\n"


def _make(cache, *targets, **variables):
    if not (LVGL / "lvgl.h").is_file():
        pytest.skip("LVGL 9.6.1 is not in the panel cache")
    args = [f"{key}={value}" for key, value in variables.items()]
    result = subprocess.run(
        ["make", "--no-print-directory", "-j8", "-C", str(PANEL), f"CACHE={cache}",
         f"LVGL={LVGL}", *args, *targets],
        capture_output=True, text=True, timeout=600,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    return cache / "build/9.6.1"


def test_host_panel_self_test_and_station_sized_preview(tmp_path):
    out = _make(tmp_path, "test")
    image = subprocess.run(
        [out / "host/c300x-panel-dev", "--scaled", "0"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    header = b"P6\n800 480\n255\n"
    assert image.startswith(header)
    assert len(image) == len(header) + 800 * 480 * 3


@pytest.fixture(scope="module")
def host_check(tmp_path_factory):
    out = _make(tmp_path_factory.mktemp("panel"), "host-check")
    return out / "host/c300x-panel-check"


# A one-page layout: the snapshot terminator makes the panel draw it.
SESSION = b"!E00000003000000:7:0060\n~7\tstar\tclock\nBOARD 7\n+\n"


@pytest.mark.parametrize(("end", "code", "blanked"), [
    ("eof", 8, True),
    ("sigterm", 143, True),
    # While the station shows its own video the video plane is left alone.
    ("busy", 16, False),
])
def test_station_loop_hides_gui_after_first_frame_and_restores_on_exit(
    host_check, tmp_path, end, code, blanked
):
    (tmp_path / "fb0").write_bytes(bytes(800 * 480 * 4))
    (tmp_path / "fb1").write_text("255")
    (tmp_path / "lcdsink").write_text("0")
    ours, theirs = socket.socketpair()
    with ours, subprocess.Popen(
        [host_check, "--live"], stdin=theirs, stdout=theirs, cwd=tmp_path
    ) as process:
        theirs.close()
        try:
            ours.sendall(SESSION)
            ours.settimeout(10)
            assert ours.recv(64) == b"READY\n"
            assert (tmp_path / "fb1").read_text() == "0"
            assert any((tmp_path / "fb0").read_bytes())
            if end == "eof":
                ours.shutdown(socket.SHUT_WR)
            elif end == "sigterm":
                process.send_signal(signal.SIGTERM)
            else:
                (tmp_path / "lcdsink").write_text("1")
            assert process.wait(timeout=10) == code
        finally:
            if process.poll() is None:
                process.kill()
    assert (tmp_path / "fb1").read_text() == "255"
    assert any((tmp_path / "fb0").read_bytes()) is not blanked


def test_station_loop_refuses_to_start_during_a_door_call(host_check, tmp_path):
    (tmp_path / "lcdsink").write_text("1")
    assert subprocess.run([host_check, "--live"], cwd=tmp_path, timeout=10).returncode == 16
    assert not (tmp_path / "fb1").exists()

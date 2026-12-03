"""Live camera view: what the station shows stays close to what the camera sends.

The stand-in player reads the agent's pipe like the station's decoder: a
picture at a time, at its own pace, from its own start. Each picture carries
the time the camera sent it, so the player writes down how late it shows it.
"""

from __future__ import annotations

import statistics
import struct
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from livecam_lab import PPS, SPS, fragments, interleaved, rtp
from test_native_livecam import Lab, start_lab, stop_lab
from test_native_livecam import binary as binary
from test_native_livecam import preload as preload

# A key frame every ten pictures, a picture every 50 ms: half a second apart.
GOP = 10
FILLER = 6000
PLAYER = f"""#!{sys.executable} -I
import os, sys, time
lab = os.environ["LAB"]
open(lab + "/player.pid", "w").write(str(os.getpid()))
start, pace = (float(value) for value in open(lab + "/player.conf").read().split())
time.sleep(start)
with open(sys.argv[1], "r+b") as screen:
    screen.seek(768000)
    screen.write(b"picture")
log = open(lab + "/shown.log", "a", buffering=1)
data = b""
while True:
    chunk = os.read(0, 4096)
    if not chunk:
        break
    data += chunk
    units = data.split(bytes([0, 0, 0, 1]))
    data = units.pop()
    for unit in units:
        if len(unit) > 22 and unit[0] & 0x1F in (1, 5) and unit[1:2] == b"T":
            time.sleep(pace)
            late = (time.monotonic_ns() - int(unit[2:22])) / 1e6
            log.write("%d %d %.0f\\n" % (unit[0] & 0x1F, time.monotonic_ns() // 1000000, late))
"""


def timed_frames() -> Callable[[int], bytes]:
    """Pictures of a real camera's size, each with the time it leaves the camera."""

    sequence = 0

    def frame(index: int) -> bytes:
        nonlocal sequence
        key = index % GOP == 0
        unit = (b"\x65" if key else b"\x41") + b"T%020d" % time.monotonic_ns() + b"\x22" * FILLER * (2 if key else 1)
        payloads = fragments(unit, 1400)
        if key:
            payloads.insert(0, b"\x18" + b"".join(struct.pack("!H", len(part)) + part for part in (SPS, PPS)))
        out = b""
        for at, payload in enumerate(payloads):
            out += interleaved(0, rtp(sequence, payload, marker=at == len(payloads) - 1))
            sequence += 1
        return out

    return frame


@pytest.fixture
def lab(binary: Path, preload: Path, tmp_path: Path) -> Iterator[Lab]:
    lab = start_lab(binary, preload, tmp_path)
    player = tmp_path / "c300x-livecam-test-player"
    player.write_text(PLAYER)
    player.chmod(0o700)
    try:
        yield lab
    finally:
        stop_lab(lab)


def watch(lab: Lab, start: float, pace: float, seconds: float = 6) -> tuple[list[float], dict]:
    """How late the player showed the pictures of the view's last three seconds."""

    (lab.dir / "player.conf").write_text(f"{start} {pace}")
    lab.camera(stream=[], frame=timed_frames())
    lab.ui("start", {"id": "camera.front"})
    begin = time.monotonic_ns() // 1_000_000
    time.sleep(seconds)
    status = lab.ui("status")
    shown = [line.split() for line in (lab.dir / "shown.log").read_text().splitlines()]
    late = [float(item[2]) for item in shown if int(item[1]) - begin >= (seconds - 3) * 1000]
    assert len(late) > 10, shown
    return late, status


@pytest.mark.parametrize(("start", "pace"), [(0, 0.0), (0, 0.04)])
def test_a_player_that_keeps_up_shows_each_picture_at_once(lab: Lab, start: float, pace: float) -> None:
    late, status = watch(lab, start, pace)

    # Before the delimiter the player held each picture until the next one: 50 ms.
    assert statistics.median(late) < pace * 1000 + 25, late
    assert max(late) < pace * 1000 + 150, late
    assert status["player"]["skips"] == 0, status
    assert status["player"]["dropped"] == 0, status


def test_a_player_that_starts_late_is_put_back_to_the_present(lab: Lab) -> None:
    """The decoder needs time to start; what came meanwhile is not shown late."""

    late, status = watch(lab, 1.5, 0.045)

    # Before: the 1.5 s start stayed in the pipe for the whole view.
    assert max(late) < 400, late
    player = status["player"]
    assert player["skips"] >= 1, status
    # One read shows the lag the station had.
    assert player["lag_max_ms"] >= 300, status
    assert player["queued_max"] > 50_000, status
    assert player["key_frames"] >= 5, status
    assert 0 <= player["lag_ms"] < 400, status


def test_a_player_slower_than_the_camera_lags_no_more_than_a_bound(lab: Lab) -> None:
    """It skips to the newest key frame instead of falling ever further behind."""

    late, status = watch(lab, 0, 0.07)

    # Before: 0.4 s more lag with every second, up to the pipe's 1 MiB.
    assert max(late) < 900, late
    assert status["player"]["skips"] >= 2, status
    assert status["player"]["lag_ms"] < 900, status

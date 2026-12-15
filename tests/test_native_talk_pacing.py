"""The agent's talk audio toward the station keeps the station's own pace.

The vendor app sends the station one frame every 20 ms: 50 packets a second,
each 160 timestamp units on, no marker bit. The agent's media loops send a
client's backchannel the same way, however often the station's own audio and
video wake them. The replay binary runs the real loops against a stand-in
station that records what arrives on its audio port; see
native_agent/test/ring_replay_talk_pace.h.
"""

from __future__ import annotations

import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from test_native_ring_replay import build_replay


@pytest.fixture(scope="module")
def replay_binary(tmp_path_factory) -> Path:
    return build_replay(tmp_path_factory.mktemp("talk-pacing"), False)


@dataclass
class Talk:
    """What the stand-in station received while the client talked."""

    frames: int  # Frames the client sent.
    received: int  # Different frames of those that reached the station.
    per_second: float  # Packets a second toward the station.
    media_per_wall: float  # RTP time over the agent's clock.
    gaps_ms: list[float]  # Between one packet and the next.
    delays_ms: list[float]  # From a frame's last byte at the agent to the station.
    markers: int
    sequence_gaps: int
    timestamp_steps: set[int]  # In frames of 160 units.
    payload_types_sizes: set[int]
    rows: list[tuple[int, int, int, int, int, int]]  # at_us, seq, ts, marker, tag, size
    start_us: int

    def __str__(self) -> str:
        gaps = sorted(self.gaps_ms)
        return (
            f"{self.per_second:.1f} packets/s, media/wall {self.media_per_wall:.3f}, "
            f"{self.frames - self.received} of {self.frames} frames lost, "
            f"gap median {statistics.median(gaps):.1f} p95 {gaps[int(len(gaps) * 0.95)]:.1f} max {gaps[-1]:.1f} ms, "
            f"delay median {statistics.median(self.delays_ms):.0f} max {max(self.delays_ms):.0f} ms, "
            f"{self.markers} markers, timestamp steps {sorted(self.timestamp_steps)}"
        )


def talk(binary: Path, tmp_path: Path, loop: str, *, packet_bytes: int = 160, seconds: int = 10,
         late_ms: int = 0, step_ms: int = 0, codec: str = "pcmu") -> Talk:
    (tmp_path / "cameras.xml").write_bytes((binary.parent / "camera-station/cameras.xml").read_bytes())
    (tmp_path / "doors.xml").write_text("<archive/>")
    (tmp_path / "station.xml").write_text(
        "<configuratore><setup><vdes><communication><p_default><dev>2</dev>"
        "<address>0</address></p_default></communication></vdes></setup></configuratore>"
    )
    result = subprocess.run(
        [str(binary), f"talk_pace_{loop}", str(packet_bytes), str(seconds), str(late_ms), str(step_ms), codec],
        cwd=tmp_path, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr
    lines = result.stdout.splitlines()
    feed = dict(item.split("=") for item in next(line for line in lines if line.startswith("talk_feed ")).split()[1:])
    frame_bytes, sent_bytes = int(feed["frame_bytes"]), int(feed["packet_bytes"])
    sent = [int(line.split()[1]) for line in lines if line.startswith("talk_tx ")]
    rows = [tuple(int(value) for value in line.split()[1:]) for line in lines if line.startswith("talk_rx ")]
    frames = len(sent) * sent_bytes // frame_bytes
    # A frame is whole at the agent with the packet that carries its last byte.
    whole_at = [sent[((index + 1) * frame_bytes - 1) // sent_bytes] for index in range(frames)]

    # The talk: from the first frame's packet to the last one's. Tags count on modulo 4096.
    spoken = [index for index, row in enumerate(rows) if row[4] >= 0]
    assert spoken, "no talk frame reached the station"
    window = rows[spoken[0]:spoken[-1] + 1]
    seen: set[int] = set()
    delays = []
    last = -1
    for at, _seq, _ts, _marker, tag, _size in window:
        if tag < 0:
            continue
        index = tag if last < 0 else last + ((tag - last) % 4096)
        assert index < frames and index not in seen, "a frame arrived twice or out of order"
        seen.add(index)
        last = index
        delays.append((at - whole_at[index]) / 1000)
    wall = (window[-1][0] - window[0][0]) / 1_000_000
    steps = {((b[2] - a[2]) % 2**32) for a, b in zip(window, window[1:], strict=False)}
    assert all(step % 160 == 0 for step in steps), steps
    return Talk(
        frames=frames,
        received=len(seen),
        per_second=(len(window) - 1) / wall,
        media_per_wall=((window[-1][2] - window[0][2]) % 2**32) / 8000 / wall,
        gaps_ms=[(b[0] - a[0]) / 1000 for a, b in zip(window, window[1:], strict=False)],
        delays_ms=delays,
        markers=sum(row[3] for row in rows),
        sequence_gaps=sum(1 for a, b in zip(rows, rows[1:], strict=False) if (b[1] - a[1]) % 65536 != 1),
        timestamp_steps={step // 160 for step in steps},
        payload_types_sizes={row[5] for row in window},
        rows=rows,
        start_us=int(feed["start_us"]),
    )


@pytest.mark.parametrize("loop", ["unit", "ring", "home"])
def test_ten_seconds_of_talk_reach_the_station_at_fifty_packets_a_second(replay_binary, tmp_path, loop):
    """An outdoor unit's view, an answered ring and a call with the home.

    Before, each loop sent one frame per wake-up and counted 20 ms on from
    there, and waited a fixed 20 ms for the next packet: about 40 packets a
    second in a view (39.2 on the station), a growing delay and a full queue
    that dropped a fifth of the speech.
    """
    result = talk(replay_binary, tmp_path, loop)
    assert 49 <= result.per_second <= 51, str(result)
    assert 0.99 <= result.media_per_wall <= 1.01, str(result)
    assert result.received == result.frames, str(result)
    assert result.markers == 0 and result.sequence_gaps == 0, str(result)
    assert result.timestamp_steps == {1}, str(result)
    gaps = sorted(result.gaps_ms)
    assert 19 <= statistics.median(gaps) <= 21, str(result)
    assert gaps[int(len(gaps) * 0.95)] <= 25 and gaps[-1] <= 60, str(result)
    # The frames wait for their slot, not behind a backlog.
    assert max(result.delays_ms) <= 80, str(result)
    assert result.payload_types_sizes == {160}, str(result)


def test_speex_talk_keeps_the_same_pace(replay_binary, tmp_path):
    """The default codec: Speex frames toward the station, silence as one byte."""
    result = talk(replay_binary, tmp_path, "unit", seconds=4, codec="speex")
    assert 49 <= result.per_second <= 51, str(result)
    assert 0.99 <= result.media_per_wall <= 1.01, str(result)
    assert result.received == result.frames, str(result)
    assert result.markers == 0 and result.sequence_gaps == 0 and result.timestamp_steps == {1}, str(result)
    assert result.payload_types_sizes == {20}, str(result)
    assert {row[5] for row in result.rows if row[4] < 0} == {1}


def test_home_assistants_128_ms_packets_lose_no_frame(replay_binary, tmp_path):
    """go2rtc hands the browser's G.711 on as 1024-byte packets, up to 30 ms late.

    Seven frames arrive at once about every 128 ms; the queue holds them and
    what an early packet finds still waiting.
    """
    result = talk(replay_binary, tmp_path, "unit", packet_bytes=1024, seconds=8, late_ms=30)
    assert result.received == result.frames, str(result)
    assert result.markers == 0 and result.sequence_gaps == 0, str(result)
    assert 0.99 <= result.media_per_wall <= 1.01, str(result)
    assert max(result.delays_ms) <= 240, str(result)


def burst_sizes(result: Talk, after_us: int) -> list[int]:
    """Packets that arrived back to back, less than 5 ms apart, after a moment."""
    sizes = [1]
    rows = [row for row in result.rows if row[0] >= after_us]
    for a, b in zip(rows, rows[1:], strict=False):
        if b[0] - a[0] < 5000:
            sizes[-1] += 1
        else:
            sizes.append(1)
    return sizes


def test_a_late_loop_sends_the_due_frames_back_to_back(replay_binary, tmp_path):
    """80 ms late: the four frames that came in meanwhile go out at once, none is lost."""
    result = talk(replay_binary, tmp_path, "unit", seconds=5, step_ms=80)
    assert result.received == result.frames, str(result)
    assert result.timestamp_steps == {1} and result.sequence_gaps == 0, str(result)
    assert 0.99 <= result.media_per_wall <= 1.01, str(result)
    assert 4 <= max(burst_sizes(result, result.start_us + 1_500_000)) <= 6, str(result)
    assert max(result.delays_ms[-50:]) <= 60, str(result)


def test_a_long_delay_is_not_caught_up_frame_by_frame(replay_binary, tmp_path):
    """600 ms late: a few frames at once, the rest left out, and the timestamps stay on the clock."""
    result = talk(replay_binary, tmp_path, "unit", seconds=5, step_ms=600)
    after = burst_sizes(result, result.start_us + 1_500_000)
    assert 4 <= max(after) <= 6, (after, str(result))
    assert 0.99 <= result.media_per_wall <= 1.01, str(result)
    assert result.sequence_gaps == 0, str(result)
    # One step over the slots that were left out, none of them sent later.
    assert len(result.timestamp_steps) == 2 and 20 <= max(result.timestamp_steps) <= 30, str(result)
    # The newest frames fill the slots sent at once; the stream is not behind afterwards.
    assert 22 <= result.frames - result.received <= 28, str(result)
    assert max(result.delays_ms[-50:]) <= 60, str(result)

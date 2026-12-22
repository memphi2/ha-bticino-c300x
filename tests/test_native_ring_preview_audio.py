"""The ring preview's silent audio track.

The station sends no door audio before a ring is answered, so the ring
preview (/ring-preview/<call>/<unit>) had a video track only, and a player
that maps an audio track did not start: HomeKit with sound on ran ffmpeg with
`-map 0:v:0 -map 0:a:0` and failed with "Stream map '0:a:0' matches no
streams". The preview now offers a PCMU track of silence; a client that sets
it up gets 20 ms frames of 0xFF, 50 a second, and one that sets up video only
(the card through go2rtc) gets no audio packet. The replay binary runs the
agent's ring loop against a stand-in station; see
native_agent/test/ring_replay_preview_audio.h.
"""

from __future__ import annotations

import json
import shutil
import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from test_native_ring_replay import build_replay


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def replay_build(request, tmp_path_factory) -> tuple[Path, bool]:
    return build_replay(tmp_path_factory.mktemp("ring-preview-audio"), request.param), request.param


@dataclass
class Packet:
    phase: str
    client: str
    channel: int
    at_us: int
    seq: int
    ts: int
    ssrc: int
    payload_type: int
    marker: int
    size: int
    silent: bool


def run_case(binary: Path, case: str) -> tuple[list[Packet], dict[str, str]]:
    result = subprocess.run([str(binary), case], cwd=binary.parent, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr
    packets = []
    facts = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        if fields[0] == "rx":
            phase, client, *numbers = fields[1:]
            channel, at, seq, ts, ssrc, payload_type, marker, size, silent = (int(value) for value in numbers)
            packets.append(Packet(phase, client, channel, at, seq, ts, ssrc, payload_type, marker, size, bool(silent)))
        elif len(fields) == 2:
            facts[fields[0]] = fields[1]
    return packets, facts


@pytest.mark.parametrize("case", ["ring_preview_silence", "ring_preview_silence_speex"])
def test_the_ring_preview_sends_silence_to_the_client_that_set_up_audio(replay_build, case):
    """Both station codecs: the track is the agent's own PCMU, not the station's audio."""
    packets, facts = run_case(replay_build[0], case)
    ringing = [p for p in packets if p.phase == "ringing"]
    audio = [p for p in ringing if p.client == "both" and p.channel == 2]
    video = [p for p in ringing if p.client == "both" and p.channel == 0]
    assert video, "the client that set up both tracks got no video"
    assert len(audio) > 150, len(audio)
    assert all(p.payload_type == 0 and p.size == 160 and p.silent and p.marker == 0 for p in audio)
    assert {p.ssrc for p in audio} == {int(facts["setup_ssrc"], 16)}
    assert {p.ssrc for p in audio}.isdisjoint({p.ssrc for p in video})
    assert all((b.seq - a.seq) % 65536 == 1 for a, b in zip(audio, audio[1:], strict=False))
    assert {(b.ts - a.ts) % 2**32 for a, b in zip(audio, audio[1:], strict=False)} == {160}
    # Paced on the agent's clock: 50 packets a second, the RTP clock in step with it.
    wall = (audio[-1].at_us - audio[0].at_us) / 1_000_000
    assert 49 <= (len(audio) - 1) / wall <= 51, (len(audio), wall)
    assert 0.98 <= ((audio[-1].ts - audio[0].ts) % 2**32) / 8000 / wall <= 1.02
    gaps = sorted((b.at_us - a.at_us) / 1000 for a, b in zip(audio, audio[1:], strict=False))
    assert 18 <= statistics.median(gaps) <= 22 and gaps[int(len(gaps) * 0.95)] <= 30, gaps[-10:]

    # The card's preview through go2rtc sets up video only: no audio at all.
    video_only = [p for p in ringing if p.client == "video_only"]
    assert video_only and {p.channel for p in video_only} == {0}
    assert all(p.payload_type == 96 for p in video_only)

    # Once the ring is answered the preview ends as before, and with it the silence.
    answered_at = int(facts["answered"])
    late = [p for p in packets if p.channel == 2 and p.at_us > answered_at + 300_000]
    assert not late, late[:3]


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")
# The host build is enough for an outside player.
@pytest.mark.parametrize("replay_build", [False], ids=["host"], indirect=True)
def test_a_player_that_maps_audio_and_video_starts_on_the_ring_preview(replay_build, tmp_path):
    """HomeKit's ffmpeg with sound on: UDP first (refused), then TCP, both tracks mapped."""
    replay_binary, _ = replay_build
    agent = subprocess.Popen([str(replay_binary), "ring_preview_player"], cwd=replay_binary.parent,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        url = ""
        assert agent.stdout is not None
        for line in agent.stdout:
            if line.startswith("rtsp_url "):
                url = line.split()[1]
                break
        assert url, "the case printed no URL"
        output = tmp_path / "ring.mkv"
        player = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", url,
             "-map", "0:v:0", "-map", "0:a:0", "-t", "2", "-c:v", "copy", "-c:a", "pcm_mulaw", str(output)],
            capture_output=True, text=True, timeout=30,
        )
        assert player.returncode == 0, player.stderr
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,sample_rate,width,height",
             "-of", "json", str(output)],
            check=True, capture_output=True, text=True, timeout=10,
        )
        streams = {stream["codec_type"]: stream for stream in json.loads(probe.stdout)["streams"]}
        assert streams["video"]["codec_name"] == "h264" and streams["video"]["width"] == 16
        assert streams["audio"]["codec_name"] == "pcm_mulaw" and streams["audio"]["sample_rate"] == "8000"
        silence = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(output), "-map", "0:a:0", "-f", "mulaw", "-"],
            check=True, capture_output=True, timeout=10,
        ).stdout
        assert len(silence) >= 8000 and set(silence) == {0xFF}
    finally:
        _, errors = agent.communicate("done\n", timeout=30)
    assert agent.returncode == 0, errors[-2000:]

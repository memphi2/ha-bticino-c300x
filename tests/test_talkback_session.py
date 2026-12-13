"""The talkback sender as a unit of its own: codec, host and one played sound."""

from __future__ import annotations

import asyncio
import io
import math
import struct
import threading
import types
import wave
from pathlib import Path
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import (
    ring_capture,
    ring_talkback,
    talkback_session,
)
from custom_components.bticino_c300x.const import CONF_AGENT_HOST


def tone(seconds: float = 0.2, rate: int = 22050) -> bytes:
    """A WAV as a text-to-speech engine returns it: not the station's sample rate."""

    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"".join(
            struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * index / rate)))
            for index in range(int(seconds * rate))
        ))
    return out.getvalue()


class Socket:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.closed = False

    def sendto(self, data: bytes, _target: Any) -> None:
        self.sent.append(data)

    def close(self) -> None:
        self.closed = True


class Entry:
    def __init__(self, *statuses: dict[str, Any]) -> None:
        self.statuses = list(statuses)
        self.runtime_data = types.SimpleNamespace(api=self)

    async def async_doorbell_call_status(self) -> dict[str, Any]:
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]


READY = {"answered": True, "audio_active": True, "talkback_ready": True}


@pytest.fixture
def sender(monkeypatch: pytest.MonkeyPatch) -> Socket:
    sock = Socket()
    monkeypatch.setattr(ring_talkback, "_open_talkback_socket", lambda _host: (sock, ("192.0.2.10", 40004)))
    monkeypatch.setattr(ring_talkback, "_ANNOUNCEMENT_PREROLL_SECONDS", 0.04)
    # The sender paces its packets in real time; the tests do not wait for it.
    monkeypatch.setattr(threading.Event, "wait", lambda self, _timeout=None: self.is_set())
    return sock


def headers(sock: Socket) -> list[tuple[int, int, int]]:
    """Payload type, sequence and timestamp of every packet sent."""

    return [(packet[1] & 0x7F, *struct.unpack("!HI", packet[2:8])) for packet in sock.sent]


class SpeexEncoder:
    """Stands in for libspeex, which not every PyAV build has: one packet per frame."""

    def __init__(self) -> None:
        self.frames: list[int] = []

    def open(self) -> None:
        pass

    def encode(self, frame: Any) -> list[bytes]:
        if frame is None:
            return []
        self.frames.append(frame.samples)
        return [b"speex"]


@pytest.mark.parametrize(("codec_pcmu", "payload_type"), [(True, 0), (False, 97)])
def test_a_sound_is_played_once_in_the_stations_codec(
    sender: Socket, monkeypatch: pytest.MonkeyPatch, codec_pcmu: bool, payload_type: int,
) -> None:
    speex = SpeexEncoder()
    monkeypatch.setattr(ring_talkback, "_create_speex_encoder", lambda _av: speex)
    played = asyncio.run(ring_talkback.async_play_talkback_when_ready(
        Entry(READY), "192.0.2.10", tone(0.2), threading.Event(), codec_pcmu=codec_pcmu, tail_seconds=0.1,
    ))

    assert played == pytest.approx(0.2, abs=0.03)
    sent = headers(sender)
    assert {packet[0] for packet in sent} == {payload_type}
    # Two frames of lead-in, the sound resampled to 8 kHz in 20 ms frames, five frames of tail.
    assert len(sent) in range(2 + 10 + 5, 2 + 11 + 5 + 1)
    assert [packet[1] for packet in sent] == [(sent[0][1] + index) & 0xFFFF for index in range(len(sent))]
    assert sender.sent[0][1] & 0x80 and not sender.sent[1][1] & 0x80
    if codec_pcmu:
        # µ-law is one byte a sample: every packet's time is its length.
        assert all(
            (b[2] - a[2]) & 0xFFFFFFFF == len(packet) - 12
            for a, b, packet in zip(sent, sent[1:], sender.sent, strict=False)
        )
        # The lead-in and the tail are µ-law silence; the sound is not.
        assert set(sender.sent[0][12:]) == {0xFF} and set(sender.sent[-1][12:]) == {0xFF}
        assert any(set(packet[12:]) != {0xFF} for packet in sender.sent[2:12])
    else:
        assert speex.frames[:2] == [160, 160] and speex.frames[-5:] == [160] * 5
        assert sum(speex.frames) == pytest.approx((0.04 + 0.2 + 0.1) * 8000, abs=160)
    assert sender.closed


def test_a_sound_file_plays_like_its_bytes(sender: Socket, tmp_path: Path) -> None:
    source = tmp_path / "reply.wav"
    source.write_bytes(tone(0.1))

    played = asyncio.run(ring_talkback.async_play_talkback_when_ready(
        Entry(READY), "192.0.2.10", source, threading.Event(), codec_pcmu=True,
    ))

    assert played == pytest.approx(0.1, abs=0.03)
    assert len(sender.sent) in range(2 + 5, 2 + 6 + 1)


def test_the_keepalive_of_a_capture_sends_no_tail_and_keeps_its_result(sender: Socket) -> None:
    stop = threading.Event()
    sent = sender.sendto

    def stop_after_the_sound(data: bytes, target: Any) -> None:
        sent(data, target)
        if len(sender.sent) == 2 + 5 + 3:
            stop.set()

    sender.sendto = stop_after_the_sound  # type: ignore[method-assign]
    result = asyncio.run(ring_talkback.async_keep_talkback_alive_when_ready(
        Entry(READY), "192.0.2.10", None, stop, codec_pcmu=True,
    ))

    assert result is None
    assert len(sender.sent) == 10


def test_nothing_is_sent_while_the_agent_does_not_admit_the_talkback(
    sender: Socket, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ring_talkback, "_TALKBACK_READY_TIMEOUT_SECONDS", 0.05)

    with pytest.raises(ring_talkback.TalkbackNotReadyError):
        asyncio.run(ring_talkback.async_play_talkback_when_ready(
            Entry({**READY, "talkback_ready": False}), "192.0.2.10", tone(), threading.Event(),
        ))

    assert sender.sent == [] and not sender.closed


def test_playing_waits_for_the_agent_and_a_stop_ends_it_early(sender: Socket) -> None:
    stop = threading.Event()
    sent = sender.sendto

    def stop_in_the_sound(data: bytes, target: Any) -> None:
        sent(data, target)
        if len(sender.sent) == 5:
            stop.set()

    sender.sendto = stop_in_the_sound  # type: ignore[method-assign]
    entry = Entry({**READY, "audio_active": False}, READY)
    played = asyncio.run(ring_talkback.async_play_talkback_when_ready(
        entry, "192.0.2.10", tone(0.5), stop, codec_pcmu=True, tail_seconds=1.0,
    ))

    assert entry.statuses == [READY]
    assert len(sender.sent) == 5
    assert played == pytest.approx(0.06)
    assert sender.closed


def test_a_sound_that_cannot_be_read_is_an_error_and_closes_the_socket(sender: Socket) -> None:
    with pytest.raises(HomeAssistantError, match="playback failed"):
        asyncio.run(ring_talkback.async_play_talkback_when_ready(
            Entry(READY), "192.0.2.10", b"no sound at all", threading.Event(), codec_pcmu=True,
        ))

    assert sender.closed


def test_the_capture_takes_codec_and_host_from_the_session() -> None:
    assert ring_capture._async_talkback_codec_is_pcmu is talkback_session.async_talkback_codec_is_pcmu
    assert ring_capture._agent_host is talkback_session.agent_host


def test_the_host_is_the_configured_agent_host() -> None:
    entry = types.SimpleNamespace(data={CONF_AGENT_HOST: " 192.0.2.10 "}, options={})
    assert talkback_session.agent_host(entry) == "192.0.2.10"
    entry.data[CONF_AGENT_HOST] = " "
    with pytest.raises(HomeAssistantError, match="agent host is not configured"):
        talkback_session.agent_host(entry)


@pytest.mark.parametrize(("status", "cached", "read", "pcmu"), [
    ({"bridge": {"device_audio_codec": "PCMU/8000"}}, "speex", None, True),
    ({"running_audio_codec": "speex"}, "pcmu", None, False),
    ({"bridge": {"talkback_codec": "speex/8000"}}, None, None, False),
    ({}, "pcmu", None, True),
    ({"bridge": {"device_audio_codec": "unknown"}}, None, {"running_state": "pcmu"}, True),
])
def test_the_codec_is_the_one_the_station_runs(
    status: dict[str, Any], cached: str | None, read: dict[str, Any] | None, pcmu: bool,
) -> None:
    reads: list[None] = []

    async def audio_codec_status() -> dict[str, Any]:
        reads.append(None)
        assert read is not None
        return read

    entry = types.SimpleNamespace(runtime_data=types.SimpleNamespace(
        api=types.SimpleNamespace(async_audio_codec_status=audio_codec_status),
        event_state=types.SimpleNamespace(audio_codec=cached),
    ))

    assert asyncio.run(talkback_session.async_talkback_codec_is_pcmu(entry, status)) is pcmu
    assert entry.runtime_data.event_state.audio_codec == ("pcmu" if pcmu else "speex")
    assert len(reads) == (read is not None)


@pytest.mark.parametrize("read", [RuntimeError("maintenance denied"), {"running_state": "restart_pending"}, None])
def test_an_unknown_codec_is_never_guessed(read: Any) -> None:
    async def audio_codec_status() -> Any:
        if isinstance(read, Exception):
            raise read
        return read

    entry = types.SimpleNamespace(runtime_data=types.SimpleNamespace(
        api=types.SimpleNamespace(async_audio_codec_status=audio_codec_status),
        event_state=types.SimpleNamespace(audio_codec=None),
    ))

    with pytest.raises(HomeAssistantError, match="talkback codec is unknown"):
        asyncio.run(talkback_session.async_talkback_codec_is_pcmu(entry, {}))
    assert entry.runtime_data.event_state.audio_codec is None


def test_a_missing_encoder_is_known_before_anything_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ring_talkback.talkback_encoder_available(True) is True

    def no_speex(_av: Any) -> Any:
        raise HomeAssistantError("Speex encoding is not available on Home Assistant")

    monkeypatch.setattr(ring_talkback, "_create_speex_encoder", no_speex)
    assert ring_talkback.talkback_encoder_available(False) is False
    monkeypatch.setattr(ring_talkback, "_create_speex_encoder", lambda _av: SpeexEncoder())
    assert ring_talkback.talkback_encoder_available(False) is True

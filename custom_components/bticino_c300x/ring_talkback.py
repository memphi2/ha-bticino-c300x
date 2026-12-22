"""HA-side C300X ring-call talkback helpers."""

from __future__ import annotations

import asyncio
import io
import random
import socket
import struct
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from homeassistant.exceptions import HomeAssistantError

if TYPE_CHECKING:
    from av.audio.frame import AudioFrame

_TALKBACK_RTP_PORT = 40004
_TALKBACK_READY_TIMEOUT_SECONDS = 5.0
_TALKBACK_SAMPLE_RATE = 8000
_TALKBACK_FRAME_SAMPLES = 160
_ANNOUNCEMENT_PREROLL_SECONDS = 1.0
# RTP payload types the agent relays verbatim to the device. Speex is the stock
# codec (dynamic PT 97); when the device runs native PCMU the talkback must be
# G.711 µ-law (PT 0) or the device receive pipeline cannot decode it.
_TALKBACK_SPEEX_PAYLOAD_TYPE = 97
_TALKBACK_PCMU_PAYLOAD_TYPE = 0


class TalkbackNotReadyError(HomeAssistantError):
    """The agent did not open the answered call's talkback to this host in time."""


def talkback_encoder_available(codec_pcmu: bool) -> bool:
    """Whether this Home Assistant can encode the station's codec; not every PyAV has Speex."""

    try:
        import av

        _create_talkback_encoder(av, codec_pcmu=codec_pcmu)
    except Exception:  # noqa: BLE001 - whatever stops the encoder, it cannot be used
        return False
    return True


async def async_play_talkback_when_ready(
    entry: Any,
    host: str,
    source: Path | bytes,
    stop_event: threading.Event,
    *,
    codec_pcmu: bool = False,
    tail_seconds: float = 0.0,
    before_play: Callable[[], Awaitable[None]] | None = None,
) -> float:
    """Wait for ring-call talkback, play one sound and return the seconds played.

    The sound follows a second of silence and is followed by ``tail_seconds``
    of it, so the unit plays its first and last word before the call ends.
    """

    await _async_wait_talkback_ready(entry)
    if before_play is not None:
        await before_play()
    try:
        return await _async_run_talkback_worker(
            host, source, stop_event, codec_pcmu=codec_pcmu, keep_alive=False,
            tail_seconds=tail_seconds,
        )
    except HomeAssistantError:
        raise
    except Exception as err:
        raise HomeAssistantError("C300X talkback playback failed") from err


async def async_keep_talkback_alive_when_ready(
    entry: Any,
    host: str,
    source: Path | None,
    stop_event: threading.Event,
    *,
    codec_pcmu: bool = False,
) -> None:
    """Wait for ring-call talkback, optionally play an announcement, then keep it alive."""

    await _async_wait_talkback_ready(entry)
    try:
        await _async_run_talkback_worker(host, source, stop_event, codec_pcmu=codec_pcmu)
    except HomeAssistantError:
        raise
    except Exception as err:
        raise HomeAssistantError("C300X talkback keepalive failed") from err


async def _async_wait_talkback_ready(entry: Any) -> None:
    deadline = asyncio.get_running_loop().time() + _TALKBACK_READY_TIMEOUT_SECONDS
    last_status: Mapping[str, Any] | None = None
    while asyncio.get_running_loop().time() < deadline:
        status = await entry.runtime_data.api.async_doorbell_call_status()
        last_status = status if isinstance(status, Mapping) else None
        if (
            last_status is not None
            and last_status.get("answered") is True
            and last_status.get("audio_active") is True
            and last_status.get("talkback_ready") is True
        ):
            return
        await asyncio.sleep(0.2)
    raise TalkbackNotReadyError(
        "C300X talkback was not ready for announcement playback"
    )


async def _async_run_talkback_worker(
    host: str, source: Path | bytes | None, stop_event: threading.Event,
    *, codec_pcmu: bool, keep_alive: bool = True, **sender: Any,
) -> float:
    """Do not release capture ownership until the executor has closed its socket."""
    worker = asyncio.create_task(asyncio.to_thread(
        _keep_talkback_alive_sync, host, source, stop_event,
        codec_pcmu=codec_pcmu, keep_alive=keep_alive, **sender,
    ))
    try:
        return await asyncio.shield(worker) or 0.0
    except asyncio.CancelledError:
        stop_event.set()
        # Repeated cancellation (caller, timeout, unload) must not detach the
        # thread. Shield its task until cooperative shutdown really completes.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        with suppress(Exception):
            worker.result()
        raise


def _keep_talkback_alive_sync(
    host: str,
    source: Path | bytes | None,
    stop_event: threading.Event,
    *,
    codec_pcmu: bool = False,
    keep_alive: bool = True,
    tail_seconds: float = 0.0,
) -> float:
    """Send the source, then silence while ``keep_alive``; the seconds of source sent.

    A source is a sound file or its bytes. ``tail_seconds`` of silence follow
    a source that is not kept alive.
    """

    try:
        import av
        from av.audio.fifo import AudioFifo
        from av.audio.resampler import AudioResampler
    except ImportError as err:
        raise HomeAssistantError("PyAV is not installed on Home Assistant") from err

    if stop_event.is_set():
        if source is not None:
            raise HomeAssistantError("C300X announcement playback never started")
        return 0.0
    sequence = random.randrange(0, 65536)
    timestamp = random.randrange(0, 2**32)
    ssrc = random.randrange(1, 2**32)
    marker = True
    payload_type = (
        _TALKBACK_PCMU_PAYLOAD_TYPE if codec_pcmu else _TALKBACK_SPEEX_PAYLOAD_TYPE
    )
    sock, target = _open_talkback_socket(host)
    try:
        encoder = _create_talkback_encoder(av, codec_pcmu=codec_pcmu)
        fifo = AudioFifo()
        resampler = AudioResampler(
            format="s16", layout="mono", rate=_TALKBACK_SAMPLE_RATE,
        )
        sequence, timestamp, marker = _send_talkback_silence_preroll(
            av,
            encoder,
            sock,
            target,
            sequence,
            timestamp,
            ssrc,
            marker,
            payload_type=payload_type,
            stop_event=stop_event,
        )
        announcement_start = sequence, timestamp
        if source is not None and not stop_event.is_set():
            sound = io.BytesIO(source) if isinstance(source, bytes) else str(source)
            with av.open(sound, "r") as container:
                audio_stream = next(
                    (stream for stream in container.streams if stream.type == "audio"),
                    None,
                )
                if audio_stream is None:
                    raise HomeAssistantError("C300X announcement file has no audio stream")
                audio_frame_type = getattr(av, "AudioFrame", None)
                for decoded_frame in container.decode(audio_stream):
                    if stop_event.is_set():
                        break
                    if isinstance(audio_frame_type, type) and not isinstance(
                        decoded_frame,
                        audio_frame_type,
                    ):
                        continue
                    audio_frame = cast("AudioFrame", decoded_frame)
                    for resampled in resampler.resample(audio_frame):
                        fifo.write(resampled)
                        sequence, timestamp, marker = _send_ready_talkback_frames(
                            encoder,
                            fifo,
                            sock,
                            target,
                            sequence,
                            timestamp,
                            ssrc,
                            marker,
                            payload_type=payload_type,
                            stop_event=stop_event,
                        )
                missing = -fifo.samples % _TALKBACK_FRAME_SAMPLES
                if missing and not stop_event.is_set():
                    # The end of the sound rarely fills a frame. Silence fills
                    # it: the station takes only packets of full length.
                    fifo.write(_new_silence_frame(av, missing))
                sequence, timestamp, marker = _send_ready_talkback_frames(
                    encoder,
                    fifo,
                    sock,
                    target,
                    sequence,
                    timestamp,
                    ssrc,
                    marker,
                    payload_type=payload_type,
                    stop_event=stop_event,
                )
        if source is not None and (sequence, timestamp) == announcement_start:
            raise HomeAssistantError("C300X announcement playback never started")
        played = ((timestamp - announcement_start[1]) & 0xFFFFFFFF) / _TALKBACK_SAMPLE_RATE
        tail_frames = 0 if keep_alive else int(
            tail_seconds * _TALKBACK_SAMPLE_RATE / _TALKBACK_FRAME_SAMPLES
        )
        while (keep_alive or tail_frames > 0) and not stop_event.is_set():
            tail_frames -= 1
            frame = _new_silence_frame(av)
            sequence, timestamp, marker = _send_encoded_talkback_frame(
                encoder,
                frame,
                sock,
                target,
                sequence,
                timestamp,
                ssrc,
                marker,
                payload_type=payload_type,
                stop_event=stop_event,
            )
        if stop_event.is_set():
            return played
        for packet in encoder.encode(None):
            if stop_event.is_set():
                break
            payload = bytes(packet)
            if not payload:
                continue
            rtp = _build_talkback_rtp_packet(
                payload, sequence, timestamp, ssrc, marker, payload_type=payload_type
            )
            sock.sendto(rtp, target)
            sequence = (sequence + 1) & 0xFFFF
            timestamp = (
                timestamp + max(1, int(getattr(packet, "duration", None) or _TALKBACK_FRAME_SAMPLES))
            ) & 0xFFFFFFFF
            marker = False
        return played
    finally:
        sock.close()


def _new_silence_frame(av_module: Any, samples: int = _TALKBACK_FRAME_SAMPLES) -> Any:
    frame = av_module.AudioFrame(
        format="s16",
        layout="mono",
        samples=samples,
    )
    frame.sample_rate = _TALKBACK_SAMPLE_RATE
    frame.planes[0].update(bytes(frame.planes[0].buffer_size))
    return frame


def _send_talkback_silence_preroll(
    av_module: Any,
    encoder: Any,
    sock: socket.socket,
    target: tuple[Any, ...],
    sequence: int,
    timestamp: int,
    ssrc: int,
    marker: bool,
    *,
    payload_type: int = _TALKBACK_SPEEX_PAYLOAD_TYPE,
    stop_event: threading.Event | None = None,
) -> tuple[int, int, bool]:
    frames = int(_ANNOUNCEMENT_PREROLL_SECONDS * _TALKBACK_SAMPLE_RATE / _TALKBACK_FRAME_SAMPLES)
    for _ in range(frames):
        if stop_event is not None and stop_event.is_set():
            break
        frame = _new_silence_frame(av_module)
        sequence, timestamp, marker = _send_encoded_talkback_frame(
            encoder,
            frame,
            sock,
            target,
            sequence,
            timestamp,
            ssrc,
            marker,
            payload_type=payload_type,
            stop_event=stop_event,
        )
    return sequence, timestamp, marker


def _talkback_host_for_socket(host: str) -> str:
    """Return the agent host in a form accepted by socket APIs."""

    host = str(host or "").strip()
    if host.startswith("[") and "]" in host:
        host = host[1 : host.index("]")]
    return host.replace("%25", "%")


def _open_talkback_socket(host: str) -> tuple[socket.socket, tuple[Any, ...]]:
    """Open a UDP talkback socket for IPv4 or IPv6 agent hosts."""

    try:
        infos = socket.getaddrinfo(
            _talkback_host_for_socket(host),
            _TALKBACK_RTP_PORT,
            type=socket.SOCK_DGRAM,
        )
    except OSError as err:
        raise HomeAssistantError("C300X talkback target could not be resolved") from err

    last_error: Exception | None = None
    for family, socktype, proto, _canonname, target in infos:
        try:
            return socket.socket(family, socktype, proto), target
        except OSError as err:
            last_error = err
    raise HomeAssistantError("C300X talkback socket could not be opened") from last_error


def _send_ready_talkback_frames(
    encoder: Any,
    fifo: Any,
    sock: socket.socket,
    target: tuple[Any, ...],
    sequence: int,
    timestamp: int,
    ssrc: int,
    marker: bool,
    *,
    payload_type: int = _TALKBACK_SPEEX_PAYLOAD_TYPE,
    stop_event: threading.Event | None = None,
) -> tuple[int, int, bool]:
    while fifo.samples >= _TALKBACK_FRAME_SAMPLES:
        if stop_event is not None and stop_event.is_set():
            break
        frame = fifo.read(_TALKBACK_FRAME_SAMPLES)
        if frame is None:
            break
        sequence, timestamp, marker = _send_encoded_talkback_frame(
            encoder,
            frame,
            sock,
            target,
            sequence,
            timestamp,
            ssrc,
            marker,
            payload_type=payload_type,
            stop_event=stop_event,
        )
    return sequence, timestamp, marker


def _send_encoded_talkback_frame(
    encoder: Any,
    frame: Any,
    sock: socket.socket,
    target: tuple[Any, ...],
    sequence: int,
    timestamp: int,
    ssrc: int,
    marker: bool,
    *,
    payload_type: int = _TALKBACK_SPEEX_PAYLOAD_TYPE,
    stop_event: threading.Event | None = None,
) -> tuple[int, int, bool]:
    samples = max(1, int(getattr(frame, "samples", _TALKBACK_FRAME_SAMPLES) or _TALKBACK_FRAME_SAMPLES))
    for packet in encoder.encode(frame):
        if stop_event is not None and stop_event.is_set():
            break
        payload = bytes(packet)
        if not payload:
            continue
        rtp = _build_talkback_rtp_packet(
            payload, sequence, timestamp, ssrc, marker, payload_type=payload_type
        )
        sock.sendto(rtp, target)
        sequence = (sequence + 1) & 0xFFFF
        timestamp = (
            timestamp + max(1, int(getattr(packet, "duration", None) or samples))
        ) & 0xFFFFFFFF
        marker = False
        if stop_event is None:
            time.sleep(samples / _TALKBACK_SAMPLE_RATE)
        else:
            stop_event.wait(samples / _TALKBACK_SAMPLE_RATE)
    return sequence, timestamp, marker


def _create_talkback_encoder(av_module: Any, *, codec_pcmu: bool) -> Any:
    """Return an opened, configured talkback encoder for the device codec."""

    encoder = (
        _create_pcmu_encoder(av_module)
        if codec_pcmu
        else _create_speex_encoder(av_module)
    )
    encoder.sample_rate = _TALKBACK_SAMPLE_RATE
    encoder.layout = "mono"
    encoder.format = "s16"
    encoder.time_base = Fraction(1, _TALKBACK_SAMPLE_RATE)
    if not codec_pcmu:
        # Speex-only knob; pcm_mulaw has no VBR and rejects unknown options.
        encoder.options = {"vbr": "on"}
    encoder.open()
    return encoder


def _create_speex_encoder(av_module: Any) -> Any:
    """Return a Speex encoder using the codec name available in this runtime."""

    last_error: Exception | None = None
    for codec_name in ("speex", "libspeex"):
        try:
            return av_module.CodecContext.create(codec_name, "w")
        except Exception as err:  # noqa: BLE001
            last_error = err
    raise HomeAssistantError("Speex encoding is not available on Home Assistant") from last_error


def _create_pcmu_encoder(av_module: Any) -> Any:
    """Return a G.711 µ-law (PCMU) encoder for native-PCMU device talkback."""

    try:
        return av_module.CodecContext.create("pcm_mulaw", "w")
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(
            "PCMU encoding is not available on Home Assistant"
        ) from err


def _build_talkback_rtp_packet(
    payload: bytes,
    sequence: int,
    timestamp: int,
    ssrc: int,
    marker: bool,
    *,
    payload_type: int = _TALKBACK_SPEEX_PAYLOAD_TYPE,
) -> bytes:
    marker_payload = (payload_type & 0x7F) | (0x80 if marker else 0)
    header = struct.pack("!BBHII", 0x80, marker_payload, sequence, timestamp, ssrc)
    return header + payload

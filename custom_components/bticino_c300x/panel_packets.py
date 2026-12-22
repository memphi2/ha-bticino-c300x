"""Shared panel packet framing and conversion for live streams and clips."""

import io
import re
from time import monotonic
from types import SimpleNamespace

import av

from .panel_sound import audio_packets, converter


class CameraClosed(ConnectionError):
    """The provider ended the session. Only known reason codes enter diagnostics."""

    def __init__(self, reason):
        self.reason = (
            reason
            if reason
            in (
                "doorbell_media_closed",
                "doorbell_video_stopped",
                "view_taken_over",
                "agent_idle_reconcile",
                "view_unit_retry_wait",
                "no_stream_source",
                "no_video_track",
                "unsupported_codec",
                "unsupported_resolution",
            )
            else "provider_closed"
        )
        super().__init__(self.reason)


def packet(index, codec, width, height, payload, ratio=0):
    if len(payload) > 2_097_152:
        raise ValueError
    return (
        f"%{index} {codec} {width} {height} {ratio} {len(payload)}\n".encode() + payload
    )


def dimensions(w, h, aspect, *, resize=False):
    if not (16 <= w <= 4096 and 16 <= h <= 4096 and w * h <= 4096 * 2160):
        raise ValueError
    if not resize and (w > 1920 or h > 1088):
        raise ValueError
    scale = min(1.0, 704 / w, 400 / h)
    width, height = (max(16, round(x * scale / 16) * 16) for x in (w, h))
    ratio = float(aspect or w / h)
    if not 0.1 <= ratio <= 10:
        raise ValueError
    return width, height, ratio


def _decoder_headers(codec, extra, picture):
    """Supply Annex B parameter sets advertised separately by an RTSP server."""
    if not extra or not extra.startswith((b"\x00\x00\x01", b"\x00\x00\x00\x01")):
        return b""
    required = (7, 8) if codec == "H" else (32, 33, 34)

    def headers(data):
        result = {}
        for nal in re.split(rb"\x00\x00\x00?\x01", data)[1:]:
            if not nal:
                continue
            kind = nal[0] & 31 if codec == "H" else (nal[0] >> 1) & 63
            if kind not in required:
                break
            result[kind] = nal
        return result

    advertised = headers(extra)
    present = headers(picture)
    if not advertised or all(k in present for k in required):
        return b""
    return b"".join(
        b"\x00\x00\x00\x01" + advertised[k]
        for k in required
        if k in advertised and k not in present
    )


# The compressed formats the station's panel decodes itself.
PANEL_CODECS = frozenset({"H", "J"})


def _scaled(frame, index, width, height, ratio):
    """One decoded picture of a feed too large to pass on, as a JPEG."""
    rgb = frame.reformat(width=width, height=height, format="rgb24")
    with io.BytesIO() as data:
        rgb.to_image().save(data, "JPEG", quality=78)
        return packet(index, "J", width, height, data.getvalue(), round(ratio * 10000))


def packets(container, index, stop, resize, *, continuation=False):
    if not container.streams.video:
        raise CameraClosed("no_video_track")
    track = container.streams.video[0]
    codec = {"h264": "H", "hevc": "V", "mjpeg": "J"}.get(track.codec_context.name)
    if not codec:
        raise CameraClosed("unsupported_codec")
    w, h = track.codec_context.width, track.codec_context.height
    try:
        width, height, ratio = dimensions(
            w, h, track.display_aspect_ratio, resize=resize
        )
    except ValueError:
        raise CameraClosed("unsupported_resolution") from None
    # The station's panel decodes H.264 and JPEG only: H.265 is decoded
    # here and sent as JPEG pictures, like a feed too large to pass on.
    scale = resize and (w > 1920 or h > 1088 or codec not in PANEL_CODECS)
    if codec not in PANEL_CODECS and not scale:
        raise CameraClosed("unsupported_codec")
    if scale:
        # Bound the output rate and keep only the current frame in the executor.
        track.codec_context.thread_count = 2
        due = 0.0
    bsf = (
        None
        if scale or codec == "J"
        else av.BitStreamFilterContext(track.codec_context.name + "_mp4toannexb", track)
    )
    started = continuation
    audio = getattr(container.streams, "audio", ())[:1]
    pcm = converter() if audio else None
    for compressed in container.demux(track, *audio):
        if stop.is_set():
            break
        if audio and compressed.stream == audio[0]:
            if pcm is not None and started:
                try:
                    yield from audio_packets(compressed, pcm)
                except (ValueError, av.error.FFmpegError):
                    pcm = None
            continue
        if scale:
            for frame in compressed.decode():
                now = monotonic()
                if now >= due:
                    due = now + 0.1
                    yield compressed, _scaled(frame, index, width, height, ratio)
                    started = True
            continue
        if not compressed.size or not (
            started or compressed.is_keyframe or codec == "J"
        ):
            continue
        # The filter takes the packet over; keep its timing for pacing.
        timing = SimpleNamespace(
            dts=compressed.dts, pts=compressed.pts, time_base=compressed.time_base
        )
        for part in bsf.filter(compressed) if bsf else [compressed]:
            if part.size:
                data = bytes(part)
                if not started and codec != "J":
                    data = (
                        _decoder_headers(codec, track.codec_context.extradata, data)
                        + data
                    )
                started = True
                yield (
                    timing,
                    packet(index, codec, width, height, data, round(ratio * 10000)),
                )

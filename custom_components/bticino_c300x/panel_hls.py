"""Consume the HA camera's shared fragmented MP4 output without a second HTTP client."""

import asyncio
import io
from threading import Event
from time import monotonic
from urllib.parse import urlsplit

import av
from homeassistant.components.camera import Camera

from .panel_packets import packets
from .panel_sound import Samples


def use_provider(entity, source):
    """Use HA for playlists and providers that manage their own source."""
    if not source:
        # The default creator would only ask for the same missing URL again.
        return entity.stream is not None or (
            getattr(entity.async_create_stream, "__func__", None)
            is not Camera.async_create_stream
        )
    url = urlsplit(source)
    return url.path.lower().endswith(".m3u8") or url.scheme.lower() not in (
        "http",
        "https",
        "rtsp",
        "rtsps",
        "rtmp",
        "rtmps",
    )


async def fragments(stream, failed):
    """Follow one stream generation. Skip obsolete segments after a slow reader."""
    output = stream.add_provider("hls")
    await stream.start()
    sequence = generation = None
    while not failed.is_set():
        segment = output.last_segment
        if segment is not None and (sequence is None or segment.sequence >= sequence):
            if generation is not None and generation != segment.stream_id:
                return
            generation = segment.stream_id
            sequence = segment.sequence
            part = 0
            while not failed.is_set():
                if part < len(segment.parts):
                    output.idle_timer.awake()
                    yield segment.init, segment.parts[part].data, part == 0
                    part += 1
                elif segment.complete:
                    sequence += 1
                    break
                elif output.last_segment is not segment:
                    break
                elif not await output.part_recv(10):
                    raise TimeoutError
        elif not await output.part_recv(10):
            raise TimeoutError


class Playback:
    """One clock for video and sound, including fragments with separate track runs."""

    def __init__(self):
        self.origin = None

    async def wait(self, stamp):
        if stamp is None:
            return
        now = monotonic()
        if self.origin is None or not -0.75 < self.origin + stamp - now < 2:
            self.origin = now - stamp
        elif (delay := self.origin + stamp - now) > 0:
            await asyncio.sleep(delay)


def unpack(init, data, first, index, stop, delay):
    if len(init) + len(data) > 16 * 1024 * 1024:
        raise ValueError
    with av.open(
        io.BytesIO(init + data), format="mp4", options={"enable_drefs": "0"}
    ) as container:
        result = []
        size = 0
        for part, chunk in packets(
            container, index, stop, False, continuation=not first
        ):
            size += len(chunk)
            if size > 24 * 1024 * 1024 or len(result) >= 2048:
                raise ValueError
            stamp = None
            if part is not None and part.time_base:
                ts = (
                    part.pts
                    if isinstance(chunk, Samples) or part.dts is None
                    else part.dts
                )
                if ts is not None:
                    stamp = float(ts * part.time_base)
                    if not isinstance(chunk, Samples):
                        stamp += delay
            result.append((stamp, chunk))
        result.sort(key=lambda row: row[0] if row[0] is not None else -1)
        return result


async def play(view, stream, index):
    """Only keep the provider awake while the panel is showing this camera."""
    if view.report is not None:
        view.report["transport"] = "ha_hls"
    stop = Event()
    clock = Playback()
    shown = False
    try:
        async with asyncio.timeout(15) as deadline:
            async for init, data, first in fragments(stream, view.failed):
                frames = await view.hass.async_add_executor_job(
                    unpack, init, data, first, index, stop, view.delay
                )
                for stamp, chunk in frames:
                    await clock.wait(stamp)
                    if view.failed.is_set():
                        return
                    await view.send(chunk)
                    if not isinstance(chunk, Samples):
                        shown = True
                        deadline.reschedule(asyncio.get_running_loop().time() + 12)
                del frames
            if not shown and not view.failed.is_set():
                raise ConnectionError("HLS ended before video")
    finally:
        stop.set()

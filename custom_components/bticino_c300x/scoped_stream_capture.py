"""Take one HA-local still from a fixed camera's existing HLS output, without starting media."""

from __future__ import annotations

import asyncio
import logging
import weakref
from io import BytesIO
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import uuid4

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from PIL import Image

from .config_snapshots import snapshot_options
from .scoped_media_index import MediaOrigin
from .snapshot_capture import _draw_stamp

if TYPE_CHECKING:
    from collections.abc import Callable

    from .snapshots import StreamSnapshots

_LOGGER = logging.getLogger(__name__)
_MAX_FRAGMENT_BYTES = 2 * 1024 * 1024
_MAX_PENDING = 4


def _origin(url: str) -> MediaOrigin | None:
    parsed = urlsplit(url)
    parts = parsed.path.split("/")
    if (parsed.scheme != "rtsp" or not parsed.netloc or parsed.query or parsed.fragment
            or len(parts) != 4 or parts[3] != "video"):
        return None
    if parts[1] == "outdoor-units":
        origin = MediaOrigin(unit_id=parts[2])
    elif parts[1] == "cameras":
        origin = MediaOrigin(source_id=parts[2])
    else:
        return None
    return origin if origin.fields() is not None else None


def _keyframe_fragment(provider: Any, cursor: tuple[int, int]) -> tuple[bytes, bytes] | None:
    for segment in reversed(provider.get_segments()):
        for pos in range(len(segment.parts) - 1, -1, -1):
            if (segment.sequence, pos) <= cursor:
                return None
            part = segment.parts[pos]
            if (part.has_keyframe and part.data and segment.init
                    and len(part.data) + len(segment.init) <= _MAX_FRAGMENT_BYTES):
                return segment.init, part.data
    return None


def _decode(fragment: tuple[bytes, bytes], size: tuple[int, int], stamp: str | None) -> bytes | None:
    import av

    # Only the fMP4 muxed in HA memory is admitted; the decoder opens no URLs.
    with av.open(BytesIO(b"".join(fragment)), mode="r", format="mp4", options={"protocol_whitelist": "pipe"}) as media:
        if not media.streams.video:
            return None
        track = media.streams.video[0]
        codec = track.codec_context
        if codec.name != "h264" or not 0 < codec.width <= 1920 or not 0 < codec.height <= 1080:
            return None
        codec.thread_count = 1
        for frame in media.decode(track):
            if frame.key_frame:
                rgb = frame.reformat(width=size[0], height=size[1], format="rgb24")
                image: Image.Image = rgb.to_image()  # type: ignore[no-untyped-call]
                if stamp:
                    _draw_stamp(image, stamp)
                out = BytesIO()
                image.save(out, format="JPEG", quality=85)
                return out.getvalue()
    return None


class ScopedStreamCapture:
    def __init__(self, owner: StreamSnapshots) -> None:
        self.owner = owner
        self._pending: dict[Any, asyncio.Task[None]] = {}
        self._seen: weakref.WeakSet[Any] = weakref.WeakSet()
        self._generation = 0

    @property
    def tasks(self) -> list[asyncio.Task[None]]:
        return list(self._pending.values())

    def cancel(self) -> None:
        self._generation += 1
        for task in self._pending.values():
            task.cancel()

    def watch(self, stream: Any, source: str, still_current: Callable[[], bool]) -> None:
        if (self.owner.closed or self.owner.capture.blocked or not self.owner.enabled
                or len(self._pending) >= _MAX_PENDING or stream in self._pending):
            return
        origin = _origin(source)
        if origin is None:
            return
        initial = stream.outputs().get("hls")
        if initial is not None and initial in self._seen:
            return
        # A reused HA Stream may still have keyframes from the previous
        # playback. Only parts delivered after this request are eligible.
        cursor = (-1, -1)
        if initial is not None and (segments := initial.get_segments()):
            cursor = segments[-1].sequence, len(segments[-1].parts) - 1
        generation = self._generation

        def current() -> bool:
            return (generation == self._generation and not self.owner.closed and self.owner.enabled
                    and still_current() and stream.source == source
                    and not stream.get_diagnostics().get("update_source"))

        async def acquire() -> None:
            try:
                options = snapshot_options(self.owner.entry)
                await asyncio.sleep(options.delay_seconds)
                if (not current() or (provider := stream.outputs().get("hls")) is None
                        or provider.idle or (initial is not None and initial is not provider)
                        or provider in self._seen):
                    return
                self._seen.add(provider)
                fragment = _keyframe_fragment(provider, cursor)
                # Wait for data from this reader only. Never create a provider,
                # prolong its idle timer or call Stream.start()/async_get_image().
                async with asyncio.timeout(8):
                    while fragment is None and current() and not provider.idle and stream.outputs().get("hls") is provider:
                        await provider.part_recv()
                        fragment = _keyframe_fragment(provider, cursor)
                if not fragment or not current() or provider.idle or stream.outputs().get("hls") is not provider:
                    return
                stamp = dt_util.now().strftime("%Y-%m-%d %H:%M:%S") if options.timestamp else None
                data = await self.owner.disk_job(_decode, fragment, options.size, stamp)
                def owned() -> bool:
                    return current() and not provider.idle and stream.outputs().get("hls") is provider

                if data and owned():
                    await self.owner.save(data, uuid4().hex, is_current=owned, origin=origin)
            except (HomeAssistantError, OSError, TimeoutError, ValueError):
                # A failed archival still does not interrupt or restart the viewer.
                _LOGGER.debug("No source-bound HLS image saved")

        # Cancellation before the first coroutine step skips its finally block.
        task = self._pending[stream] = asyncio.create_task(acquire())
        task.add_done_callback(lambda _: self._pending.pop(stream, None))

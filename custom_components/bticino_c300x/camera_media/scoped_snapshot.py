"""Passive source-bound snapshot acquisition and JPEG conversion."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from io import BytesIO
from typing import TYPE_CHECKING
from uuid import uuid4

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from PIL import Image

from .._api_media import MAX_SCOPED_SNAPSHOT_BYTES
from ..api_errors import C300XAgentApiConnectionError, C300XAgentApiError
from ..config_snapshots import SnapshotOptions
from ..snapshot_capture import CAPTURE_TIMEOUT, _draw_stamp
from ..snapshot_store import MAX_SNAPSHOT_BYTES, MAX_SNAPSHOT_PIXELS

if TYPE_CHECKING:
    from ..api import C300XAgentApi
    from ..scoped_media_index import MediaOrigin
    from ..snapshots import StreamSnapshots

_LOGGER = logging.getLogger(__name__)
_START_CODE = re.compile(rb"\x00\x00\x00?\x01")
_READY_POLL_INTERVAL = 0.5


def _check_idr(content: bytes) -> None:
    if not 0 < len(content) <= MAX_SCOPED_SNAPSHOT_BYTES or not _START_CODE.match(content):
        raise ValueError("Expected bounded H.264 Annex B")
    sps = pps = idr = False
    for index, match in enumerate(_START_CODE.finditer(content)):
        offset = match.end()
        if index >= 128 or offset >= len(content):
            raise ValueError("Invalid H.264 snapshot NAL units")
        kind = content[offset] & 31
        if kind == 5:
            if not (sps and pps):
                raise ValueError("H.264 IDR lacks preceding parameter sets")
            idr = True
        elif kind in (7, 8):
            if idr:
                raise ValueError("Unexpected H.264 parameter set after IDR")
            sps |= kind == 7
            pps |= kind == 8
        elif kind not in (6, 9, 12):
            raise ValueError("Unexpected NAL in H.264 snapshot")
    if not idr:
        raise ValueError("Missing H.264 IDR")


def scoped_jpeg(
    content: bytes, size: tuple[int, int], stamp: str | None, stock_outdoor_aspect: bool = False,
) -> bytes:
    """Decode one bounded, complete intra frame with no stream or demuxer."""
    import av  # noqa: PLC0415

    _check_idr(content)
    decoder = av.CodecContext.create("h264", "r")
    decoder.thread_count = 1
    # H.264 coded height is macroblock-aligned, including for a 1080p picture.
    decoder.options = {"max_pixels": str(1920 * 1088), "err_detect": "explode"}
    try:
        decoder.open()
        if decoder.options:
            raise ValueError("H.264 decoder did not apply limits")
        frames = decoder.decode(av.Packet(content)) + decoder.decode(None)
        if len(frames) != 1:
            raise ValueError("Expected one H.264 snapshot frame")
        frame = frames[0]
        if (not frame.key_frame or frame.is_corrupt or not 0 < frame.width <= 1920
                or not 0 < frame.height <= 1080 or frame.width * frame.height > MAX_SNAPSHOT_PIXELS):
            raise ValueError("Invalid H.264 snapshot frame")
        to_image: Callable[[], Image.Image] = frame.to_image
        image = to_image()
        luma = image.convert("L").resize((32, 32), Image.Resampling.BOX).histogram()
        if sum(luma[:6]) >= 1020:
            raise ValueError("Blank video snapshot")
        if stock_outdoor_aspect and image.size == (400, 288):
            # The dual-stream C300X displays its stock raster in a 5:3 window.
            scale = min(size[0] // 5, size[1] // 3)
            image = image.resize((scale * 5, scale * 3), Image.Resampling.LANCZOS)
        else:
            image.thumbnail(size, Image.Resampling.LANCZOS)
        image.info.clear()
        if stamp is not None:
            _draw_stamp(image, stamp)
        output = BytesIO()
        image.save(output, format="JPEG", quality=85)
    except av.FFmpegError as err:
        raise ValueError("Cannot decode scoped video snapshot") from err
    jpeg = output.getvalue()
    if len(jpeg) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Scoped JPEG exceeds image limit")
    return jpeg


async def async_capture_scoped_snapshot(
    manager: StreamSnapshots, api: C300XAgentApi, origin: MediaOrigin,
    options: SnapshotOptions, is_current: Callable[[], bool], *, stock_outdoor_aspect: bool = False,
) -> None:
    """Skip if the offer ends or the source does not have a usable cached frame."""
    try:
        async with asyncio.timeout(CAPTURE_TIMEOUT) as readiness:
            while is_current():
                try:
                    content, ready_generation = await api.async_scoped_video_snapshot(origin)
                    if not is_current():
                        return
                    await manager.disk_job(scoped_jpeg, content, (64, 64), None)
                    if readiness.expired():
                        return
                    break
                except C300XAgentApiConnectionError as err:
                    if (err.http_status, err.agent_state) != (409, "scoped_snapshot_unavailable"):
                        raise
                except ValueError:
                    pass
                await asyncio.sleep(_READY_POLL_INTERVAL)
            else:
                return
        if not is_current():
            return
        await asyncio.sleep(options.delay_seconds)
        if not is_current():
            return
        async with asyncio.timeout(CAPTURE_TIMEOUT) as limit:
            while is_current():
                try:
                    content, generation = await api.async_scoped_video_snapshot(origin)
                    if generation != ready_generation or not is_current() or limit.expired():
                        return
                    stamp = dt_util.now().strftime("%Y-%m-%d %H:%M:%S") if options.timestamp else None
                    jpeg = await manager.disk_job(scoped_jpeg, content, options.size, stamp, stock_outdoor_aspect)
                    break
                except ValueError:
                    await asyncio.sleep(_READY_POLL_INTERVAL)
            else:
                return
            if not is_current() or limit.expired():
                return

            def writing() -> None:
                if limit.expired():
                    raise TimeoutError
                limit.reschedule(None)

            await manager.save(
                jpeg, f"scoped:{generation}:{uuid4().hex}", origin=origin, is_current=is_current, writing=writing,
            )
    except (C300XAgentApiError, HomeAssistantError, ImportError, OSError, ValueError, TimeoutError) as err:
        _LOGGER.debug("Scoped video snapshot skipped: %s", type(err).__name__)

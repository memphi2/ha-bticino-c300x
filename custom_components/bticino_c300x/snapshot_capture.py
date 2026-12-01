"""Event-driven reads of an already active doorbell framebuffer."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from io import BytesIO
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from aiohttp import ClientConnectionError
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from .api_errors import C300XAgentApiConnectionError, C300XAgentApiError
from .capabilities import entry_maintenance_action_is_advertised
from .config_snapshots import snapshot_options
from .const import EVENT_AGENT_EVENT_RECEIVED
from .entity import entry_video_enabled, supports_capability
from .event_payload import agent_event_key, ring_media_closed, ring_press_seq
from .media_owner import STATION, station_image_owners, unit_owner
from .snapshot_store import MAX_SNAPSHOT_BYTES

if TYPE_CHECKING:
    from .snapshots import StreamSnapshots

_LOGGER = logging.getLogger(__name__)
# The agent returns at most the 800x480 display as a 24-bit BMP.
MAX_FRAMEBUFFER_PIXELS = 800 * 480
MAX_FRAMEBUFFER_BYTES = 54 + MAX_FRAMEBUFFER_PIXELS * 3
CAPTURE_TIMEOUT = 12
RETRY_DELAY = 1
# The agent reads the display at most once per 2 s, counted from when a read
# arrived there; HA counts from the answer, which comes no earlier.
READ_INTERVAL = 2.1
MAX_ATTEMPTS = 3


def _draw_stamp(image: Image.Image, text: str) -> None:
    """Write the capture time into the lower right corner, readable on any picture."""

    draw = ImageDraw.Draw(image)
    size = max(10, image.height // 24)
    font: Any
    try:
        font = ImageFont.load_default(size)
    except (OSError, TypeError, ValueError):
        # Pillow without FreeType only has its small built-in bitmap font.
        font = ImageFont.load_default()
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    margin = max(2, size // 3)
    position = (
        max(0, image.width - right - margin),
        max(0, image.height - bottom - margin),
    )
    draw.text(
        position, text, font=font, fill=(255, 255, 255),
        stroke_width=max(1, size // 12), stroke_fill=(0, 0, 0),
    )


def framebuffer_jpeg(content: bytes, content_type: str, stamp: str | None = None) -> bytes:
    """Validate a bounded BMP and encode a metadata-free JPEG on the executor.

    The agent already delivered the configured size; the pixels are not rescaled.
    ``stamp`` is the capture time to write into the image, if that is switched on.
    """

    if (content_type.partition(";")[0].strip().lower() != "image/bmp"
            or not content or len(content) > MAX_FRAMEBUFFER_BYTES):
        raise ValueError("Expected a bounded BMP framebuffer")
    try:
        with Image.open(BytesIO(content)) as image:
            if image.format != "BMP" or image.width * image.height > MAX_FRAMEBUFFER_PIXELS:
                raise ValueError("Invalid framebuffer dimensions or format")
            image.load()
            rgb = image.convert("RGB")
            rgb.info.clear()
            if stamp:
                _draw_stamp(rgb, stamp)
            output = BytesIO()
            rgb.save(output, format="JPEG", quality=85)
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as err:
        raise ValueError("Invalid framebuffer") from err
    result = output.getvalue()
    if len(result) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Converted framebuffer exceeds image limit")
    return result


class SnapshotCapture:
    """One delayed acquisition per physical ring/view/stream cycle, no polling."""

    def __init__(self, manager: StreamSnapshots) -> None:
        self.manager = manager
        self.blocked = False
        self.generation = 0
        self.task: asyncio.Task[None] | None = None
        self.pending: tuple[int, str] | None = None
        self.identity: str | None = None
        self.stream_key: str | None = None
        self.ring_seen = False
        # The call of the ring this cycle belongs to, when the agent named it.
        self.ring_call: str | None = None
        # The call (and press) this capture was started for, when an event
        # named one. A capture that a ring joins later keeps none.
        self.bound_call: tuple[str, int | None] | None = None
        # A view frame of the bound call's unit was seen during the capture.
        self.frame_seen = False
        self.last_ring: str | None = None
        self.visitor_id: str | None = None
        self.unsubscribe: Any = None
        # Why the last visitor image could not be taken; None after a success.
        self.last_failure: str | None = None
        self.warned: set[str] = set()
        # Set while the capture waits out its delay; a door unlock ends the wait.
        self.hurry: asyncio.Event | None = None
        self.read_at: float | None = None

    def start(self) -> None:
        """Subscribe only after persisted settings and preview have loaded."""

        if not self._supported() or self.unsubscribe is not None:
            return
        bus = getattr(self.manager.hass, "bus", None)
        if bus is not None:
            self.unsubscribe = bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._event)

    @callback
    def _event(self, event: Any) -> None:
        if event.data.get("entry_id") != self.manager.entry.entry_id:
            return
        key = agent_event_key(event.data)
        if key == "agent_restarted" or (
            # A view that closes while the visitor rings keeps the ring's image.
            key == "doorbell_media_closed"
            and (not self.ring_seen or ring_media_closed(event.data, self.ring_call))
        ):
            self.cancel()
        elif key == "doorbell_pressed":
            stamp = event.data.get("source_event_id") or event.data.get("event_at")
            if stamp and stamp == self.last_ring:
                return
            self.last_ring = stamp
            if self.identity is not None and (self.ring_seen or self._has_ring_high()):
                self.cancel()
            from .visitor_journal import visit_id

            visitor = visit_id(event.data)
            if self.identity is not None:
                if self.visitor_id is None:
                    # An image already requested for an open stream belongs to this ring.
                    self.visitor_id = visitor
                # Whether its frame shows this ring's unit is not known.
                self.bound_call = None
            self.ring_seen = True
            self.ring_call = event.data.get("call_id")
            self._request(visitor, _bound(event.data, ring_press_seq(event.data)))
        elif key == "doorbell_view_requested":
            call, where = _bound(event.data, None), _view_where(event.data)
            if self.identity is not None and self.bound_call is not None and (
                call is None or call[0] != self.bound_call[0]
            ):
                # The station switched to another view while the capture
                # waited: its frame need not show the call's unit.
                self.bound_call = None
            self._request(call=call)
            if where is not None and self.bound_call is not None:
                if _frame_shows(self.manager.entry, self.bound_call, where):
                    self.frame_seen = True
                else:
                    # A view frame of another address (a camera, another unit)
                    # under the same call: the display no longer shows its unit.
                    self.bound_call = None
        elif key == "door_unlock_started" and self.hurry is not None:
            # The visitor is let in: take the pending image now, not after the delay.
            self.hurry.set()

    @callback
    def capture_requested(self, session_key: str) -> None:
        """Join a ring cycle or request one image for an actual HA stream start."""

        if not session_key:
            return
        self._request()
        if self.identity is not None:
            self.stream_key = session_key

    @callback
    def capture_ended(self, session_key: str) -> None:
        """Ignore stale stream-close notifications for an older session."""

        if session_key == self.stream_key:
            self.cancel()

    def _request(
        self, visitor_id: str | None = None, call: tuple[str, int | None] | None = None,
    ) -> None:
        if (self.blocked or self.manager.closed or not self._supported()
                or self.identity is not None or not self._may_save(call)):
            return
        self.identity = uuid4().hex
        self.visitor_id = visitor_id
        self.bound_call = call
        self.frame_seen = False
        self.generation += 1
        if self.task is not None and not self.task.done():
            # Keep only the newest request while cancelled executor work drains.
            self.pending = (self.generation, self.identity)
        else:
            self._launch(self.generation, self.identity)

    def _launch(self, generation: int, identity: str) -> None:
        self.task = asyncio.create_task(self._capture(generation, identity))
        self.task.add_done_callback(self._completed)

    def _completed(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            _LOGGER.error("Unexpected snapshot acquisition failure: %s", error)
        if self.task is not task:
            return
        self.task = None
        pending, self.pending = self.pending, None
        if pending is not None and self._current(pending[0]):
            self._launch(*pending)

    async def _settle(self, delay: float) -> None:
        """Wait the delay after a usable frame, or until a door unlock during it.

        Pulled forward, the image is still this cycle's one image; only the
        agent's read interval since the last display read is kept.
        """

        hurry = self.hurry = asyncio.Event()
        waits = (asyncio.ensure_future(asyncio.sleep(delay)), asyncio.ensure_future(hurry.wait()))
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
            if self.hurry is hurry:
                self.hurry = None
        if hurry.is_set() and not waits[0].done() and self.read_at is not None:
            await asyncio.sleep(max(0.0, self.read_at + READ_INTERVAL - asyncio.get_running_loop().time()))

    def cancel(self) -> None:
        self.generation += 1
        self.identity = None
        self.stream_key = None
        self.ring_seen = False
        self.ring_call = None
        self.bound_call = None
        self.pending = None
        if self.task is not None and not self.task.done():
            self.task.cancel()

    def close(self) -> None:
        self.blocked = True
        self.cancel()
        if self.unsubscribe is not None:
            self.unsubscribe()
            self.unsubscribe = None

    def _current(self, generation: int) -> bool:
        return (generation == self.generation and not self.blocked
                and not self.manager.closed and self._supported())

    def owner(self) -> str | None:
        """The device the capture under way belongs to; None while not known yet."""

        if self.identity is None:
            return None
        if (unit := self._unit()) is not None:
            return unit_owner(unit)
        return STATION if self.bound_call is None else None

    def _unit(self) -> str | None:
        """The unit the image shows, as far as the station proved it.

        A view counts only once a frame of its unit was seen: HA's own
        on-demand view starts without one, and the agent holds back the
        station's view frames shortly after such a start, so a switch to a
        camera there would go unseen.
        """

        unit = capture_unit(self.manager.entry, self.bound_call)
        if unit is None or self.frame_seen:
            return unit
        from .call_sync import entry_call_registry

        registry = entry_call_registry(self.manager.entry)
        call = registry.call(self.bound_call[0]) if registry is not None and self.bound_call else None
        return unit if call is not None and call.kind == "ring" else None

    def _may_save(self, call: tuple[str, int | None] | None) -> bool:
        """Skip the device read when the image would not be kept.

        The station takes every display image: without its switch nothing is
        read. A unit the call already names must save too; a call whose unit
        is not named yet may still name one.
        """

        if not self.manager.saves(STATION):
            return False
        unit = capture_unit(self.manager.entry, call)
        return unit is None or self.manager.saves(unit_owner(unit))

    def _supported(self) -> bool:
        entry = self.manager.entry
        return entry_video_enabled(entry) and supports_capability(entry, "doorbell_video")

    def _has_ring_high(self) -> bool:
        return entry_maintenance_action_is_advertised(self.manager.entry, "sip_video_high")

    async def _read_frame(
        self, generation: int, size: tuple[int, int], limit: asyncio.Timeout, *, probe: bool = False,
    ) -> tuple[bytes, str] | None:
        loop = asyncio.get_running_loop()
        for attempt in range(MAX_ATTEMPTS):
            if not self._current(generation):
                return None
            throttled = False
            try:
                try:
                    frame = await self.manager.entry.runtime_data.api.async_doorbell_snapshot(*size)
                except C300XAgentApiConnectionError as err:
                    throttled = err.http_status == 429
                    raise
                finally:
                    # The agent counts its interval from when a read arrived,
                    # which is no later than its answer; a refused read does not count.
                    if not throttled:
                        self.read_at = loop.time()
                if probe and self._current(generation) and not limit.expired():
                    await self.manager.disk_job(framebuffer_jpeg, *frame)
                return frame
            except ValueError:
                if not probe or attempt == MAX_ATTEMPTS - 1 or limit.expired():
                    raise
            except (C300XAgentApiError, ClientConnectionError, OSError, TimeoutError) as err:
                retry = isinstance(err, (C300XAgentApiConnectionError, ClientConnectionError, OSError, TimeoutError))
                retry = retry or getattr(err, "status", None) in (409, 503)
                if not retry or attempt == MAX_ATTEMPTS - 1 or limit.expired():
                    raise
            # The two-second agent throttle also applies after the readiness read.
            wait: float = RETRY_DELAY
            if throttled:
                wait = max(wait, READ_INTERVAL if self.read_at is None else self.read_at + READ_INTERVAL - loop.time())
            await asyncio.sleep(wait)
        return None

    async def _capture(self, generation: int, identity: str) -> None:
        # Where a failure happens decides its cause: "agent" until the station
        # delivered the image, "convert" and "save" while HA turns it into a
        # JPEG and stores it, "stored" once it is kept (only the visit link
        # is left, nothing counts as failed any more).
        stage = "agent"
        try:
            options = snapshot_options(self.manager.entry)
            image = None
            if self.ring_seen and self._has_ring_high():
                from .camera_media.ring_snapshot import (
                    RingSnapshotChanged,
                    async_ring_snapshot,
                )

                try:
                    image = await async_ring_snapshot(
                        self.manager, options, lambda: self._current(generation), self._settle,
                    )
                except RingSnapshotChanged:
                    return
                if not self._current(generation):
                    return
            if image is None and options.delay_seconds:
                async with asyncio.timeout(CAPTURE_TIMEOUT) as readiness:
                    frame = await self._read_frame(generation, (64, 64), readiness, probe=True)
                    if frame is None or readiness.expired():
                        return
                if not self._current(generation):
                    return
            if image is None:
                await self._settle(options.delay_seconds)
            # The configurable settling delay is separate from the bounded
            # acquisition budget: retries, conversion and the wait for the store.
            async with asyncio.timeout(CAPTURE_TIMEOUT) as limit:
                if image is None:
                    frame = await self._read_frame(generation, options.size, limit)
                    if frame is None or not self._current(generation):
                        return
                    stage = "convert"
                    stamp = (
                        dt_util.now().strftime("%Y-%m-%d %H:%M:%S")
                        if options.timestamp else None
                    )
                    image = await self.manager.disk_job(framebuffer_jpeg, *frame, stamp)
                unit = self._unit()
                if not self._current(generation) or not self.manager.shows(station_image_owners(unit)):
                    return
                stage = "save"
                def writing() -> None:
                    # A limit that fired without ending the capture (its
                    # cancellation was swallowed) ends it here: nothing is
                    # stored late. Otherwise a write the store has begun cannot
                    # be abandoned: the limit ends there, and the image counts
                    # as what the store reports.
                    if limit.expired():
                        raise TimeoutError
                    limit.reschedule(None)

                item = await self.manager.save(
                    image, identity, is_current=lambda: self._current(generation),
                    writing=writing, unit=unit,
                )
            stage = "stored"
            self._failed(None)
            if self._current(generation) and self.manager.journal is not None:
                async with asyncio.timeout(CAPTURE_TIMEOUT):
                    # Read now: a ring during the settling delay adopts this image.
                    await self.manager.journal.attach_snapshot(self.visitor_id, item.name, image)
        except asyncio.CancelledError:
            raise
        except (C300XAgentApiError, ClientConnectionError, OSError, TimeoutError, ValueError) as err:
            # Failed reads must never replace a previously useful preview.
            _LOGGER.debug("C300X visitor image failed while %s", stage, exc_info=True)
            if stage == "agent":
                self._failed(snapshot_failure_cause(err))
            elif stage == "convert":
                self._failed("invalid_image" if isinstance(err, ValueError) else "save_failed")
            elif stage == "save" and self._current(generation):
                # A capture that went stale while storing is no failure.
                self._failed("save_failed")

    def _failed(self, cause: str | None) -> None:
        """Record the outcome; warn once per cause until an image succeeds again."""

        if cause is None:
            self.warned.clear()
        elif cause not in self.warned:
            self.warned.add(cause)
            _LOGGER.warning(
                "C300X visitor image could not be taken (%s); the last image is kept",
                cause,
            )
        if cause != self.last_failure:
            self.last_failure = cause
            self.manager.notify()


_VIEW_FRAME = "*8*1#5#4#"


def _bound(data: Any, press_seq: int | None) -> tuple[str, int | None] | None:
    call_id = data.get("call_id")
    return (call_id, press_seq) if isinstance(call_id, str) else None


def _view_where(data: Any) -> str | None:
    """The address a view frame (*8*1#5#4#<where>*...##) shows; None for other frames."""

    payload = data.get("data")
    raw = payload.get("raw") if isinstance(payload, Mapping) else None
    if not isinstance(raw, str) or not raw.startswith(_VIEW_FRAME):
        return None
    return raw[len(_VIEW_FRAME):].partition("*")[0] or None


def _frame_shows(entry: Any, bound: tuple[str, int | None], where: str) -> bool:
    """Whether a view frame's address is the unit of the bound call.

    A unit's id is its address with '_' for '#'; a unit the station named
    may also be known by its address or its unqualified action address.
    """

    from .call_sync import entry_call_registry

    registry = entry_call_registry(entry)
    call = registry.call(bound[0]) if registry is not None else None
    if call is None or call.unit is None:
        return False
    unit = registry.unit(call.unit) if registry is not None else None
    return where.replace("#", "_") == call.unit or (
        unit is not None and where in (unit.where, unit.action_where)
    )


def capture_unit(entry: Any, bound: tuple[str, int | None] | None) -> str | None:
    """The outdoor unit of the call a station capture was started for.

    Only a unit the station named by its caller or view frame, for that call
    and that press, counts; a pending or default-fallback call gives none.
    The call must still be the station's current ring or view: an ended or
    superseded one no longer is what the display shows.
    """

    from ._api_calls import valid_unit_id
    from .call_sync import entry_call_registry

    registry = entry_call_registry(entry) if bound is not None else None
    call = registry.call(bound[0]) if registry is not None and bound is not None else None
    if (call is None or bound is None or call.attribution != "caller_frame"
            or call.press_seq != bound[1] or registry is None or registry.current_call_id != call.call_id):
        return None
    return valid_unit_id(call.unit)


def snapshot_failure_cause(err: BaseException) -> str:
    """Name why a visitor image failed, from the agent's answer where it gives one."""

    text = str(err)
    for code in ("snapshot_unavailable", "snapshot_throttled", "invalid_snapshot_size"):
        if code in text:
            return code
    if isinstance(err, ValueError):
        return "invalid_image"
    if isinstance(err, (C300XAgentApiConnectionError, ClientConnectionError, OSError, TimeoutError)):
        return "agent_unreachable"
    return "agent_error"

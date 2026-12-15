"""Home Assistant lifecycle for retained images and event-driven acquisition."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .capture_transcript import RingTranscriber
from .config_snapshots import snapshot_options
from .const import DATA_STREAM_SNAPSHOTS, DOMAIN
from .media_owner import (
    STATION,
    indexed_image_owners,
    scope_owner,
    station_image_owners,
)
from .scoped_media_index import MediaOrigin, ScopedMediaIndex
from .snapshot_capture import SnapshotCapture
from .snapshot_identity import describe_snapshot
from .snapshot_store import SnapshotStore, StoredSnapshot
from .visitor_ai import VisitorDescriber
from .visitor_journal import VisitorJournal

if TYPE_CHECKING:
    from .entry_types import BticinoC300XConfigEntry

SIGNAL_SNAPSHOT_CHANGED = f"{DOMAIN}_snapshot_changed"
_LOGGER = logging.getLogger(__name__)


def snapshot_url(entry_id: str, name: str) -> str:
    """Return the authenticated local media endpoint."""

    return f"/api/{DOMAIN}/snapshots/{quote(entry_id, safe='')}/{quote(name, safe='')}"


class StreamSnapshots:
    """Serialize disk work and cache the latest JPEG for camera still requests."""

    def __init__(self, hass: Any, entry: BticinoC300XConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store = SnapshotStore(hass, entry.entry_id)
        self.scoped_index = ScopedMediaIndex(hass, entry.entry_id)
        self.lock = asyncio.Lock()
        # The "Save images" switch of each device, by owner (see media_owner),
        # as stored; a device without a saved state saves.
        self.devices: dict[str, bool] = {}
        # Devices with a turn to off under way: no display read starts for
        # them meanwhile, whether the turn is written or not. Counted, as
        # turns overlap.
        self.pausing: dict[str, int] = {}
        self.default_on = True
        self.settings = Store[dict[str, Any]](
            hass, 1, f"{DOMAIN}.snapshots.{entry.entry_id}",
            private=True, atomic_writes=True,
        )
        self.latest: StoredSnapshot | None = None
        self.latest_owners: tuple[str, ...] = (STATION,)
        self.image: bytes | None = None
        self.closed = False
        self.journal: VisitorJournal | None = None
        self.describer: VisitorDescriber | None = None
        self.transcriber: RingTranscriber | None = None
        self.capture = SnapshotCapture(self)
        self._jobs: set[asyncio.Future[Any]] = set()
        self._cancel_retention: Callable[[], None] | None = None

    def capture_requested(self, session_key: str) -> None:
        self.capture.capture_requested(session_key)

    def capture_ended(self, session_key: str) -> None:
        self.capture.capture_ended(session_key)

    async def disk_job(self, function: Any, *args: Any) -> Any:
        """Keep serialization intact until a cancelled executor job finishes."""

        if self.closed:
            raise ValueError("Snapshot manager is closed")
        return await self._finish_job(self.hass.async_add_executor_job(function, *args))

    async def _finish_job(self, work: Awaitable[Any], *, track: bool = True) -> Any:
        """Finish admitted work before cancellation can release its lock."""

        job = asyncio.ensure_future(work)
        if track:
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)
        try:
            return await asyncio.shield(job)
        except asyncio.CancelledError:
            # Executor threads cannot be cancelled. Do not release the caller's
            # lock while that thread can still mutate the store.
            while not job.done():
                try:
                    await asyncio.shield(job)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not job.cancelled():
                job.exception()
            raise

    async def async_load_settings(self) -> None:
        """Restore entry-local state before publishing the manager or hooks."""

        async with self.lock:
            data = await self.settings.async_load()
            if data is None:
                return
            devices = data.get("devices", {}) if isinstance(data, dict) else None
            if isinstance(devices, dict) and all(
                isinstance(key, str) and isinstance(value, bool) for key, value in devices.items()
            ):
                self.devices = dict(devices)
                self.default_on = data.get("default") is not False
            else:
                # A corrupt saved preference must not enable capture unexpectedly.
                self.default_on = False

    def saves(self, owner: str) -> bool:
        """Whether the device ``owner`` saves images and shows the ones it has."""

        return not self.closed and self.devices.get(owner, self.default_on)

    def reads(self, owner: str) -> bool:
        """Whether a display read may start for the device ``owner``."""

        return self.saves(owner) and not self.pausing.get(owner)

    def stores(self, owners: tuple[str, ...]) -> bool:
        """Whether every switch an image needs is on as stored: whether it is saved."""

        return all(self.saves(owner) for owner in owners)

    def shows(self, owners: tuple[str, ...]) -> bool:
        """Whether every switch an image needs is on (see media_owner), none turning off."""

        return all(self.reads(owner) for owner in owners)

    def image_shown(self, name: str) -> bool:
        """Whether a stored image may be shown anywhere: every switch it needs is on."""

        return self.shows(indexed_image_owners(self.entry, self.scoped_index, name))

    async def async_set_saving(self, owner: str, enabled: bool) -> None:
        """Persist and publish one device's switch without reloading the entry.

        The whole turn runs under the lock: the store is written first, then
        the switch changes in memory, so both always say the same. A turn
        cancelled before its write, or whose write fails, changes neither; one
        whose write has begun completes. A capture whose store waits for the
        lock meanwhile sees the new state there.

        A turn to off pauses the device at once, until it ends: its images
        hide everywhere (and come back when the write fails), and a ring while
        it waits or writes must not read the display for a device being
        switched off. Only a station capture under way that belongs to this
        device ends. Any other store goes on and save() judges it by the
        stored switch: one that gets the lock before the turn is written (the
        pause only hides it), one after a turn to off that failed is written,
        one after a turn to off that succeeded is refused. A written one then
        shows or hides as every image of its device does: the files of a
        device switched off stay, hidden.
        """

        if not isinstance(enabled, bool) or not isinstance(owner, str):
            raise ValueError("Snapshot enabled state must be a boolean")

        async def turn() -> None:
            devices = {**self.devices, owner: enabled}
            await self.settings.async_save(
                {"devices": devices, **({} if self.default_on else {"default": False})}
            )
            self.devices = devices
            if not pause:
                # A turn to off tells when its pause ends.
                self.notify()

        # Whatever is stored now: an earlier turn to on may still be written.
        pause = not enabled and not self.closed
        if pause:
            self.pausing[owner] = self.pausing.get(owner, 0) + 1
            self.notify()
            if owner == STATION or self.capture.owner() == owner:
                # The station takes every display image.
                self.capture.cancel()
        try:
            async with self.lock:
                if self.closed:
                    raise ValueError("Stream images are closed")
                if enabled != self.saves(owner):
                    await self._finish_job(turn())
        finally:
            if pause:
                if (left := self.pausing[owner] - 1) > 0:
                    self.pausing[owner] = left
                else:
                    del self.pausing[owner]
                    self.notify()

    @property
    def preview(self) -> bytes | None:
        """Never return a disabled or expired image, even between cleanup ticks."""

        options = snapshot_options(self.entry)
        if (self.closed or not self.shows(self.latest_owners) or self.latest is None
                or self.latest.captured_at <= time.time() - options.retention_days * 86400):
            return None
        return self.image

    async def refresh(self, _now: Any = None) -> None:
        """Run retention even when saving and previews are switched off."""

        if self.journal is not None and not self.closed:
            self.journal.prune()
        async with self.lock:
            if self.closed:
                return
            try:
                items = await self.disk_job(
                    self.store.items, snapshot_options(self.entry).retention_days
                )
                if self.closed:
                    return
                latest = next((item for item in items if item.station_preview), None)
                if latest is not None:
                    # A station image of a unit's call shows while that unit saves.
                    self.latest_owners = indexed_image_owners(self.entry, self.scoped_index, latest.name)
                if latest != self.latest:
                    self.image = (
                        await self.disk_job(
                            self.store.read, latest.name, snapshot_options(self.entry).retention_days
                        ) if latest else None
                    )
                    if self.closed:
                        self.image = None
                        return
                    self.latest = latest
                    self.notify()
            except (OSError, ValueError):
                self.latest = None
                self.image = None
                _LOGGER.warning("Could not read C300X stream images", exc_info=True)

    async def save(
        self, content: bytes, session: str, *, is_current: Callable[[], bool] | None = None,
        writing: Callable[[], None] | None = None, origin: MediaOrigin | None = None,
        unit: str | Callable[[], str | None] | None = None,
    ) -> StoredSnapshot:
        """Store one image per capture identity without device I/O.

        ``writing`` is called once the store is about to write. Up to then the
        caller only waits and may give up; from then on the executor work runs
        to its end whatever the caller does, so its result is the outcome.
        ``unit`` is the outdoor unit a station capture shows: the image stays
        the station's and is also listed in that unit's history. Given as a
        callable, it is decided under the lock, right before the write, from
        what the station showed until then.
        """

        fields = origin.fields() if origin is not None else None
        async with self.lock:
            if callable(unit):
                unit = unit()
            owners = (
                (scope_owner(self.entry, *next(iter(fields.items()))),) if fields
                else station_image_owners(unit)
            )
            options = snapshot_options(self.entry)
            # The stored switches decide; a turn to off under way only hides.
            if not self.stores(owners) or (is_current is not None and not is_current()):
                raise ValueError("Stream images are disabled")
            if writing is not None:
                writing()
            def store_current() -> StoredSnapshot:
                # Executor jobs may wait behind unrelated HA work. Recheck at
                # execution time, not just when submitting the job.
                if not self.stores(owners) or (is_current is not None and not is_current()):
                    raise ValueError("Snapshot capture is no longer current")
                previous = (
                    {item.name for item in self.store.items(options.retention_days)}
                    if is_current is not None or origin is not None else set()
                )
                item = (
                    self.store.save(content, session, options.retention_days, scoped=True)
                    if origin is not None else self.store.save(content, session, options.retention_days)
                )
                if origin is not None and item.name in previous:
                    raise ValueError("Cannot assign a source to an existing snapshot")
                if is_current is not None and not is_current():
                    # A worker already writing cannot be cancelled. Roll back
                    # only its new artifact, never a deduplicated older image.
                    if item.name not in previous:
                        (self.store.root / item.name).unlink(missing_ok=True)
                    raise ValueError("Snapshot capture became stale during storage")
                return item

            if origin is not None:
                async def store_scoped() -> StoredSnapshot:
                    item = cast(StoredSnapshot, await self.disk_job(store_current))
                    try:
                        identity = await self.disk_job(
                            describe_snapshot, self.hass, self.entry.entry_id, item.name, content, options.retention_days,
                        )
                        if not identity or self.closed:
                            raise ValueError("Scoped snapshot no longer matches acquisition")
                        await self.scoped_index.add(
                            "image", item.captured_at, origin, identity, is_current=is_current,
                            retention_days=options.retention_days,
                        )
                    except (HomeAssistantError, OSError, ValueError):
                        # Only this newly written scoped artifact belongs to the failed attempt.
                        await self.hass.async_add_executor_job((self.store.root / item.name).unlink, True)
                        raise
                    self.notify()
                    return item

                return cast(StoredSnapshot, await self._finish_job(store_scoped()))
            item = cast(StoredSnapshot, await self.disk_job(store_current))
            if unit is not None and not self.closed:
                await self._finish_job(self._attribute(item, content, unit, options.retention_days))
            if not self.closed:
                image = await self.disk_job(
                    self.store.read, item.name, options.retention_days
                )
                if not self.closed and (is_current is None or is_current()):
                    self.latest = item
                    # As recorded: an attribution that failed leaves it the station's.
                    self.latest_owners = indexed_image_owners(self.entry, self.scoped_index, item.name)
                    self.image = image
                    self.notify()
            return item

    async def _attribute(self, item: StoredSnapshot, content: bytes, unit: str, days: int) -> None:
        """Prove a stored station capture for its unit; it stays the station's either way."""

        try:
            identity = await self.disk_job(describe_snapshot, self.hass, self.entry.entry_id, item.name, content, days)
            if not identity or self.closed:
                raise ValueError("Station capture no longer matches its acquisition")
            await self.scoped_index.add(
                "image", item.captured_at, MediaOrigin(unit_id=unit), identity, retention_days=days,
            )
        except (HomeAssistantError, OSError, ValueError):
            _LOGGER.debug("C300X station image not listed for its outdoor unit", exc_info=True)

    def description(self, name: str) -> str | None:
        """What the AI Task said the stored image ``name`` shows, if it described it."""

        return self.journal.media_descriptions().get(name) if self.journal is not None else None

    def notify(self) -> None:
        if not self.closed:
            async_dispatcher_send(self.hass, SIGNAL_SNAPSHOT_CHANGED, self.entry.entry_id)
            if self.journal is not None:
                self.journal.invalidate()

    def close(self) -> None:
        self.closed = True
        if self.journal is not None:
            self.journal.close()
        if self.describer is not None:
            self.describer.close()
        if self.transcriber is not None:
            self.transcriber.close()
        self.capture.close()
        self.image = None
        self.latest = None
        if self._cancel_retention is not None:
            self._cancel_retention()
            self._cancel_retention = None

    async def async_shutdown(self) -> None:
        """Drain admitted work before another manager can use this directory."""

        self.close()

        async def drain() -> None:
            jobs = [*self._jobs, *(self.describer.tasks if self.describer is not None else ()),
                    *(self.transcriber.tasks if self.transcriber is not None else ())]
            if self.capture.task is not None:
                jobs.append(self.capture.task)
            if jobs:
                await asyncio.gather(*jobs, return_exceptions=True)
            # Wait for disk-job callers to unwind their critical sections too.
            async with self.lock:
                pass
            if self.journal is not None:
                await self.journal.shutdown()

        await self._finish_job(drain(), track=False)


def get_snapshots(hass: Any, entry_id: str) -> StreamSnapshots | None:
    return cast(
        StreamSnapshots | None,
        getattr(hass, "data", {}).get(DOMAIN, {}).get(DATA_STREAM_SNAPSHOTS, {}).get(entry_id),
    )


async def async_setup_snapshots(hass: Any, entry: BticinoC300XConfigEntry) -> None:
    """Own the retention timer at entry scope, independent of card connections."""

    managers = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_STREAM_SNAPSHOTS, {})
    await async_shutdown_snapshots(hass, entry.entry_id)
    manager = StreamSnapshots(hass, entry)
    await manager.async_load_settings()
    try:
        await manager.scoped_index.load()
    except (HomeAssistantError, OSError, ValueError):
        _LOGGER.warning("Could not load C300X scoped media index", exc_info=True)
    manager.journal = VisitorJournal(hass, entry)
    try:
        await manager.journal.load()
    except (HomeAssistantError, OSError, ValueError):
        _LOGGER.warning("Could not load C300X visitor journal", exc_info=True)
        manager.journal = None
    if manager.journal is not None:
        # The cameras show the description with the image it belongs to.
        manager.describer = VisitorDescriber(
            hass, entry, manager.journal,
            lambda: async_dispatcher_send(hass, SIGNAL_SNAPSHOT_CHANGED, entry.entry_id),
        )
        manager.journal.on_snapshot = manager.describer.snapshot_attached
    # A recording is transcribed for its caller even while the journal is not readable.
    manager.transcriber = RingTranscriber(hass, entry, manager.journal)
    managers[entry.entry_id] = manager

    def unload() -> None:
        manager.close()

    entry.async_on_unload(unload)
    manager._cancel_retention = async_track_time_interval(hass, manager.refresh, timedelta(hours=1))
    await manager.refresh()
    if manager.journal is not None:
        manager.journal.start()
    manager.capture.start()


async def async_shutdown_snapshots(hass: Any, entry_id: str) -> None:
    """Keep the closed manager discoverable until its executor work is drained."""

    manager = get_snapshots(hass, entry_id)
    if manager is None:
        return
    try:
        await manager.async_shutdown()
    finally:
        managers = hass.data.get(DOMAIN, {}).get(DATA_STREAM_SNAPSHOTS, {})
        if managers.get(entry_id) is manager:
            managers.pop(entry_id, None)

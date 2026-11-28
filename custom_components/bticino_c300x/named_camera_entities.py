"""Read-only HA camera entities for a station's named TVCC and VDE sources."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.stream import CONF_RTSP_TRANSPORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api_errors import C300XAgentApiError
from .camera_media.ha_compat import CameraEntityFeature
from .camera_media.ha_stream import async_stop_retired_stream
from .camera_media.rtsp_url import station_source_url
from .camera_media.scoped_source import ScopedSourceCamera, source_runtime_online
from .card_targets import schedule_card_offer_sync
from .const import SIGNAL_AGENT_INFO_CHANGED, SIGNAL_CONNECTION_STATE_CHANGED
from .entity import entry_video_enabled
from .entry_types import BticinoC300XConfigEntry
from .identity import station_device_identifier, station_id_known, station_unique_id
from .inventory_devices import registered_device_info
from .unit_entity import DeviceInfo

_LOGGER = logging.getLogger(__name__)


@callback
def track_named_cameras(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, add: AddEntitiesCallback,
) -> None:
    """Start independent catalog discovery without delaying platform setup."""
    if not station_id_known(entry) or not entry_video_enabled(entry):
        return
    catalog = _Catalog(hass, entry, add)
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_AGENT_INFO_CHANGED, catalog.agent_changed))
    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_CONNECTION_STATE_CHANGED, catalog.connection_changed))
    entry.async_on_unload(catalog.close)
    catalog.refresh()


class _Catalog:
    """One background read per entry, on setup, reconnect or an explicit update."""

    def __init__(
        self, hass: HomeAssistant, entry: BticinoC300XConfigEntry, add: AddEntitiesCallback,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._runtime = entry.runtime_data
        self._add = add
        self._entities: dict[str, _NamedCamera] = {}
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._was_online = self.online

    @property
    def online(self) -> bool:
        return (not self._closed and self._runtime.capabilities.get("unit_stream") is True
                and source_runtime_online(self.entry, self._runtime))

    @callback
    def close(self) -> None:
        self._closed = True
        self._cancel_read()

    def _cancel_read(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    @callback
    def connection_changed(self, entry_id: str) -> None:
        if entry_id != self.entry.entry_id or self.online == self._was_online:
            return
        self._was_online = self.online
        if self.online:
            self.refresh()
        else:
            self._cancel_read()
            self._apply({})

    @callback
    def agent_changed(self, entry_id: str) -> None:
        if entry_id != self.entry.entry_id:
            return
        if self.online and self._was_online:
            # A restarted agent can have different sources without a connection edge.
            self._cancel_read()
            self._apply({})
            self.refresh()
        else:
            self.connection_changed(entry_id)

    def refresh(self) -> asyncio.Task[None] | None:
        if not self.online:
            return None
        if self._task is None or self._task.done():
            self._task = self.entry.async_create_background_task(
                self.hass, self._read(), f"named_cameras_{self.entry.entry_id}", eager_start=False,
            )
        return self._task

    async def _read(self) -> None:
        try:
            catalog = await self._runtime.api.async_video_sources()
        except C300XAgentApiError as err:
            _LOGGER.debug("Named camera catalog unavailable: %s", type(err).__name__)
            sources = {}
        else:
            # async_video_sources already validated the type, address and canonical ID.
            sources = {item["id"]: item for item in catalog["items"] if item["executable"] is True}
        if self.online and self._task is asyncio.current_task():
            self._apply(sources)

    def _apply(self, sources: dict[str, dict[str, Any]]) -> None:
        for source_id, entity in self._entities.items():
            entity.set_source(sources.get(source_id))
        new = {key: _NamedCamera(self, item) for key, item in sources.items() if key not in self._entities}
        if new:
            self._entities.update(new)
            self._add(new.values())


class _NamedCamera(ScopedSourceCamera):
    """One executable source, on its verified accessory or otherwise the station."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, catalog: _Catalog, source: dict[str, Any]) -> None:
        super().__init__()
        self._catalog = catalog
        self._source_id: str = source["id"]
        self._attr_unique_id = station_unique_id(catalog.entry, f"camera_{self._source_id}")
        self._attr_device_info = (
            registered_device_info(catalog.entry, source["type"], source["where"], unique_id=self._attr_unique_id)
            or DeviceInfo(identifiers={station_device_identifier(catalog.entry)})
        )
        self._attr_extra_state_attributes = {"source_id": self._source_id, "source_type": source["type"]}
        self._attr_name = source["name"] or self._source_id
        self._attr_available = True
        self.stream_options[CONF_RTSP_TRANSPORT] = "tcp"
        self._added = False
        self._provider_lock = asyncio.Lock()

    def set_source(self, item: dict[str, Any] | None) -> None:
        present = item is not None
        name = (item["name"] or self._source_id) if item is not None else self._attr_name
        if self._attr_name == name and self._attr_available == present:
            return
        membership_changed = self._attr_available != present
        self._attr_name = name
        self._attr_available = present
        if not present and self.stream is not None:
            stream, self.stream = self.stream, None
            self._catalog.entry.async_create_background_task(
                self._catalog.hass, async_stop_retired_stream(stream), f"stop_named_camera_{self.unique_id}", eager_start=False,
            )
        if self._added:
            self.async_write_ha_state()
            if membership_changed:
                schedule_card_offer_sync(self.hass, self._catalog.entry)
                self._catalog.entry.async_create_background_task(
                    self.hass, self._refresh_provider(), f"named_camera_provider_{self.unique_id}", eager_start=False,
                )

    async def _refresh_provider(self) -> None:
        # Deregistration closes this camera's provider sessions. Re-register on recovery.
        async with self._provider_lock:
            if self._added:
                await self.async_refresh_providers()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._added = True
        schedule_card_offer_sync(self.hass, self._catalog.entry)

    async def async_will_remove_from_hass(self) -> None:
        self._added = False
        await super().async_will_remove_from_hass()

    @property
    def available(self) -> bool:
        return self._live_source() is not None and super().available

    @property
    def entity_picture(self) -> None:  # type: ignore[override]
        return None

    async def async_update(self) -> None:
        if (task := self._catalog.refresh()) is not None:
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # A restart/disconnect retires the read, not an HA caller waiting for it.
                caller = asyncio.current_task()
                if not task.cancelled() or caller is None or caller.cancelling():
                    raise

    def _source(self) -> str | None:
        if not self._attr_available or not self._catalog.online:
            return None
        return station_source_url(self._catalog.entry, f"/cameras/{self._source_id}/video")

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> None:
        """The station has no named-source still endpoint."""
        return None

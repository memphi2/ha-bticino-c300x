"""Call sensor, door button, door contact, camera and last visitor image of an outdoor unit."""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.components.button import ButtonEntity
from homeassistant.components.image import ImageEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.stream.const import CONF_RTSP_TRANSPORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .agent_contracts import OutdoorUnit
from .call_registry import SIGNAL_OUTDOOR_UNITS_CHANGED
from .call_sync import entry_call_registry
from .camera_media.ha_compat import CameraEntityFeature
from .camera_media.ha_stream import async_stop_retired_stream
from .camera_media.rtsp_url import station_source_url
from .camera_media.scoped_source import ScopedSourceCamera, source_runtime_online
from .capabilities import locks_for_capabilities
from .capture_history import CLOCK_TOLERANCE
from .config_snapshots import snapshot_options
from .const import SIGNAL_AGENT_INFO_CHANGED
from .entry_types import BticinoC300XConfigEntry
from .media_history_scoped import Scope
from .scoped_camera_stills import async_scoped_camera_image
from .scoped_media_index import scoped_media_items
from .snapshot_identity import read_snapshot, valid_snapshot
from .unit_entity import C300XUnitEntity

CALL_STATES = ["idle", "ringing", "answered", "viewing"]


class C300XUnitCallSensor(C300XUnitEntity, SensorEntity):
    """What this outdoor unit is doing: idle, ringing, answered or viewing."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = CALL_STATES
    _attr_should_poll = False
    _attr_translation_key = "call"

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "call")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._listen_calls(self.async_write_ha_state)

    def _state(self) -> tuple[str, str | None]:
        registry = self._calls
        return registry.unit_state(self.unit_id) if registry is not None else ("idle", None)

    @property
    def native_value(self) -> str:
        return self._state()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state, call_id = self._state()
        registry = self._calls
        call = registry.call(call_id) if registry is not None else None
        return {
            "call_id": call_id,
            "attribution": call.attribution if call is not None else None,
            "answered_by": call.answered_by if call is not None else None,
        }


class C300XUnitDoorContactBinarySensor(C300XUnitEntity, BinarySensorEntity):
    """This outdoor unit's door contact: on while the door is open.

    The agent reports it from the station's door frames; after an agent
    restart the state is unknown until the next frame.
    """

    _attr_device_class = BinarySensorDeviceClass.DOOR
    _attr_should_poll = False
    _attr_translation_key = "door_contact"

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "door_contact")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        from .call_registry import SIGNAL_DOORS_CHANGED

        @callback
        def changed(entry_id: str) -> None:
            if entry_id == self._entry.entry_id:
                self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_DOORS_CHANGED, changed))

    @property
    def is_on(self) -> bool | None:
        registry = self._calls
        unit = registry.unit(self.unit_id) if registry is not None else None
        state = unit.door.state if unit is not None and unit.door is not None else None
        return None if state is None else state == "open"


def door_lock_unit(entry: BticinoC300XConfigEntry, activation: Mapping[str, Any]) -> str | None:
    """The known outdoor unit whose door lock this activation is, else None.

    That unit's door button opens the lock and has its name; the lock gets
    no button of its own on the station.
    """

    registry = entry_call_registry(entry)
    unit = activation.get("unit")
    if activation.get("type") != "lock" or registry is None or unit not in registry.units:
        return None
    return str(unit)


def _lock_name(entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> str | None:
    """The name of this unit's lock: its activation's, as on the station's display.

    Else the name the agent reports for the lock's address.
    """

    activations = getattr(entry.runtime_data, "activations", None)
    items = activations.get("items") if isinstance(activations, dict) else None
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("name") and door_lock_unit(entry, item) == unit.id:
            return str(item["name"])
    locks = locks_for_capabilities(getattr(entry.runtime_data, "capabilities", {}))
    return next((lock["name"] for lock in locks if lock["id"] == unit.lock_where), None)


class _UnitCardControl(C300XUnitEntity):
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_OUTDOOR_UNITS_CHANGED, self._inventory_changed))

    @callback
    def _inventory_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id:
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        registry = self._calls
        unit = registry.unit(self.unit_id) if registry is not None else None
        return {"unit_id": self.unit_id, "on_demand_supported": unit is not None and unit.on_demand_supported}


class C300XUnitDoorButton(_UnitCardControl, ButtonEntity):
    """Opens the lock of this outdoor unit."""

    _attr_translation_key = "door"

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "door")
        name = _lock_name(entry, unit)
        # Door unlock without a name, and for a lock with the unit's own
        # name: the displayed name starts with the unit's.
        if name and name != unit.name:
            self._attr_name = name

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The same for every unit: its lock's bus address and that lock's name, else the unit's."""

        registry = self._calls
        unit = registry.units.get(self.unit_id, self._unit) if registry is not None else self._unit
        return {**super().extra_state_attributes, "lock_address": unit.lock_where,
                "lock_name": _lock_name(self._entry, unit) or unit.name or None}

    async def async_press(self) -> None:
        from .executor import async_unlock_door
        from .use_cases.common import raise_agent_command_failed

        await raise_agent_command_failed(
            async_unlock_door(self.hass, self._entry, self.unit_id), entry=self._entry,
        )


class C300XUnitCamera(_UnitCardControl, ScopedSourceCamera):
    """Live video and retained stills of exactly this entrance."""

    _attr_should_poll = False
    _attr_translation_key = "unit_camera"

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        ScopedSourceCamera.__init__(self)
        C300XUnitEntity.__init__(self, entry, unit, "camera")
        self._runtime = entry.runtime_data
        self.stream_options[CONF_RTSP_TRANSPORT] = "tcp"
        self.content_type = "image/jpeg"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes = super().extra_state_attributes
        registry = self._calls
        if registry is not None and (unit := registry.unit(self.unit_id)) is not None:
            attributes["bus_address"] = unit.where
        return attributes

    def _source(self) -> str | None:
        if not source_runtime_online(self._entry, self._runtime):
            return None
        registry = self._calls
        unit = registry.unit(self.unit_id) if registry is not None else None
        if unit is None or unit.unit_stream_supported is not True:
            return None
        return station_source_url(self._entry, f"/outdoor-units/{unit.id}/video")

    @property
    def supported_features(self) -> CameraEntityFeature:
        return CameraEntityFeature.STREAM if self._live_source() else CameraEntityFeature(0)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._last_source = self._live_source()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_AGENT_INFO_CHANGED, self._agent_info_changed))
        self._listen_calls(self.async_write_ha_state)

    @callback
    def _sync_source(self, entry_id: str) -> bool:
        if entry_id != self._entry.entry_id or self._last_source == (source := self._live_source()):
            return False
        self._last_source = source
        self._close_fixed_offers()
        if self.stream is not None:
            stream, self.stream = self.stream, None
            self._entry.async_create_background_task(
                self.hass, async_stop_retired_stream(stream), f"stop_unit_stream_{self.unit_id}",
            )
        return True

    @callback
    def _agent_info_changed(self, entry_id: str) -> None:
        if self._sync_source(entry_id):
            self.async_write_ha_state()

    @callback
    def _inventory_changed(self, entry_id: str) -> None:
        self._sync_source(entry_id)
        super()._inventory_changed(entry_id)

    @callback
    def _handle_c300x_connection_state_changed(self, entry_id: str) -> None:
        self._sync_source(entry_id)
        super()._handle_c300x_connection_state_changed(entry_id)

    @property
    def is_streaming(self) -> bool:
        return self._has_current_call()

    def _has_current_call(self) -> bool:
        registry = self._calls
        call = registry.current_call if registry is not None else None
        return call is not None and call.unit == self.unit_id

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None,
    ) -> bytes | None:
        return await async_scoped_camera_image(self.hass, self._entry, Scope("unit_id", self.unit_id))


class C300XUnitLastVisitorImage(C300XUnitEntity, ImageEntity):
    """The latest kept image of a call at this outdoor unit."""

    _attr_content_type = "image/jpeg"
    _attr_should_poll = False
    _attr_translation_key = "last_visitor"

    def __init__(self, hass: HomeAssistant, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        ImageEntity.__init__(self, hass)
        C300XUnitEntity.__init__(self, entry, unit, "last_visitor")
        self._visitor_image: tuple[float, str, dict[str, Any]] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        from .visitor_journal import EVENT_JOURNAL_CHANGED

        @callback
        def changed(event: Any) -> None:
            if event.data.get("entry_id") == self._entry.entry_id:
                self._refresh()

        self.async_on_remove(self.hass.bus.async_listen(EVENT_JOURNAL_CHANGED, changed))
        from .snapshots import SIGNAL_SNAPSHOT_CHANGED

        @callback
        def snapshot_changed(entry_id: str) -> None:
            if entry_id == self._entry.entry_id:
                self._refresh()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_SNAPSHOT_CHANGED, snapshot_changed))
        self._refresh(write=False)

    @callback
    def _refresh(self, *, write: bool = True) -> None:
        image = _unit_image(self.hass, self._entry, self.unit_id)
        if image == self._visitor_image:
            return
        self._visitor_image = image
        stamp = datetime.fromtimestamp(image[0], UTC) if image is not None else None
        if stamp is not None and stamp == self._attr_image_last_updated:
            # Different stored bytes can share a capture timestamp.
            stamp += timedelta(microseconds=1)
        self._attr_image_last_updated = stamp
        if write:
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        return await async_last_visitor_image(self.hass, self._entry, self.unit_id)


def _unit_image(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, unit_id: str,
) -> tuple[float, str, dict[str, Any]] | None:
    from .visitor_journal import get_journal

    journal = get_journal(hass, entry.entry_id)
    if journal is None or journal.closed or journal.entry is not entry:
        return None
    journal.prune()
    now = time.time()
    cutoff = now - snapshot_options(entry).retention_days * 86400
    for row in scoped_media_items(hass, entry.entry_id):
        if row.get("kind") != "image" or row.get("unit_id") != unit_id or row.get("source_id") is not None:
            continue
        key, at = row.get("visit_id"), row.get("at")
        if not isinstance(key, str) or not isinstance(at, (float, int)) or not cutoff < at <= now + CLOCK_TOLERANCE:
            continue
        visit = journal.records.get(key)
        if (visit is not None and visit.get("unit") == unit_id and visit.get("caller_source")
                and (identity := valid_snapshot(row.get("identity"))) is not None):
            return at, key, identity
    return None


async def async_last_visitor_image(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, unit_id: str,
) -> bytes | None:
    """The image of the latest visit at this unit that kept one, while retained."""

    from .snapshots import get_snapshots

    manager = get_snapshots(hass, entry.entry_id)
    if manager is None or manager.closed or manager.entry is not entry or (image := _unit_image(hass, entry, unit_id)) is None:
        return None
    try:
        content: bytes | None = await manager.disk_job(
            read_snapshot, hass, entry.entry_id, image[2], snapshot_options(entry).retention_days,
        )
    except (OSError, ValueError):
        return None
    if manager.closed or get_snapshots(hass, entry.entry_id) is not manager or _unit_image(hass, entry, unit_id) != image:
        return None
    return content

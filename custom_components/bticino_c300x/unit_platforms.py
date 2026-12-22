"""Call sensor, door button, door contact and camera of an outdoor unit."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.stream.const import CONF_RTSP_TRANSPORT
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .agent_contracts import Call, OutdoorUnit
from .call_registry import SIGNAL_OUTDOOR_UNITS_CHANGED
from .call_sync import entry_call_registry
from .camera_media.ha_compat import (
    CameraEntityFeature,
    WebRTCSendMessage,
    native_camera_capabilities,
)
from .camera_media.ha_stream import async_stop_retired_stream
from .camera_media.rtsp_url import station_source_url
from .camera_media.scoped_source import ScopedSourceCamera
from .camera_media.source_runtime import source_runtime_online
from .capabilities import locks_for_capabilities
from .const import CONF_NATIVE_TWO_WAY_AUDIO, SIGNAL_AGENT_INFO_CHANGED
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry
from .media_history_scoped import Scope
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
        ScopedSourceCamera.__init__(self, entry, Scope("unit_id", unit.id))
        C300XUnitEntity.__init__(self, entry, unit, "camera")
        self._runtime = entry.runtime_data
        self.stream_options[CONF_RTSP_TRANSPORT] = "tcp"
        self.content_type = "image/jpeg"
        self._refresh_talk()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from .assignments import assigned_actions

        attributes = {**super().extra_state_attributes, **self._still_metadata}
        attributes.update(assigned_actions(getattr(self, "hass", None), self._entry, self.unit_id))
        registry = self._calls
        if registry is not None and (unit := registry.unit(self.unit_id)) is not None:
            attributes["bus_address"] = unit.where
            attributes["video"] = unit.video
        call = registry.current_call if registry is not None else None
        if call is not None and self._ring_preview_source(call.call_id):
            attributes["ring_preview_call_id"] = call.call_id
        return attributes

    def _confirmed_ringing_call(self) -> Call | None:
        registry = self._calls
        call = registry.current_call if registry is not None else None
        if (registry is None or registry.unit(self.unit_id) is None or call is None
                or call.unit != self.unit_id or call.kind != "ring"
                or call.state != "ringing" or call.attribution != "caller_frame"):
            return None
        return call

    def _ring_preview_source(self, call_id: str) -> str | None:
        if (self._source_removed or not source_runtime_online(self._entry, self._runtime)
                or self._runtime.capabilities.get("ring_preview_scoped") is not True):
            return None
        call = self._confirmed_ringing_call()
        if call is None or call.call_id != call_id or call.press_seq != 1 or self._video() is False:
            return None
        return station_source_url(self._entry, f"/ring-preview/{call_id}/{self.unit_id}")

    def _plain_source(self) -> str | None:
        """While this unit rings, the ring preview: the agent refuses the unit's live view then."""
        if (call := self._confirmed_ringing_call()) is not None:
            if self._video() is False:
                # No door audio until answer, and no video to preview.
                return None
            if preview := self._ring_preview_source(call.call_id):
                return preview
        return self._live_source()

    async def async_ring_preview_offer(
        self, call_id: str, offer: str, session_id: str, send_message: WebRTCSendMessage,
    ) -> None:
        """Attach without falling back to the fixed camera's on-demand source."""
        await self._async_fixed_offer(
            offer, session_id, send_message, lambda: self._ring_preview_source(call_id), save_still=False,
        )

    def _video(self) -> bool | None:
        registry = self._calls
        unit = registry.unit(self.unit_id) if registry is not None else None
        return unit.video if unit is not None else None

    async def async_handle_async_webrtc_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage,
    ) -> None:
        """A unit without a camera talks over the same WebRTC session, with no still to keep."""
        await self._async_fixed_offer(
            offer_sdp, session_id, send_message, self._live_source, save_still=self._video() is not False,
        )

    def _source(self) -> str | None:
        if not source_runtime_online(self._entry, self._runtime):
            return None
        registry = self._calls
        unit = registry.unit(self.unit_id) if registry is not None else None
        if unit is None or unit.unit_stream_supported is not True:
            return None
        return station_source_url(self._entry, f"/outdoor-units/{unit.id}/video")

    def _talks(self) -> bool:
        return self._runtime.capabilities.get("unit_stream_talk") is True and self._live_source() is not None

    @callback
    def _refresh_talk(self) -> None:
        capabilities = native_camera_capabilities(
            enabled=entry_config_value(self._entry, CONF_NATIVE_TWO_WAY_AUDIO, False) is True,
            supported=self._talks(), audio_path=True,
        )
        if capabilities is not None:
            self._attr_camera_entity_capabilities = capabilities

    @property
    def supported_features(self) -> CameraEntityFeature:
        return CameraEntityFeature.STREAM if self._plain_source() else CameraEntityFeature(0)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._last_source = self._live_source()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_AGENT_INFO_CHANGED, self._agent_info_changed))
        self._listen_calls(self._ring_state_changed)
        from .assignments import track_assigned_buttons

        track_assigned_buttons(self, self._entry, self.unit_id)

    @callback
    def _ring_state_changed(self) -> None:
        self._close_retired_fixed_offers()
        self.async_write_ha_state()

    @callback
    def _sync_source(self, entry_id: str) -> bool:
        if entry_id == self._entry.entry_id:
            self._refresh_talk()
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
        if entry_id == self._entry.entry_id:
            self._sync_source(entry_id)
            self._ring_state_changed()

    @callback
    def _inventory_changed(self, entry_id: str) -> None:
        self._sync_source(entry_id)
        if entry_id == self._entry.entry_id:
            self._close_retired_fixed_offers()
        super()._inventory_changed(entry_id)

    @callback
    def _handle_c300x_connection_state_changed(self, entry_id: str) -> None:
        self._sync_source(entry_id)
        if entry_id == self._entry.entry_id:
            self._close_retired_fixed_offers()
        super()._handle_c300x_connection_state_changed(entry_id)

    @property
    def is_streaming(self) -> bool:
        return self._has_current_call()

    def _has_current_call(self) -> bool:
        registry = self._calls
        call = registry.current_call if registry is not None else None
        return call is not None and call.unit == self.unit_id

"""Station events: rings, a door opened, the stair light switched on.

A unit's ``door`` fires ``opened`` with the bus frame of its lock, whatever
opened it (a button, the station, the app); the station's ``stair_light``
fires ``activated`` with every stair light frame. The station's
``intercom_call`` follows a call between indoor units: ``incoming`` or
``outgoing`` when it starts, ``peer_identified`` when the other unit becomes
known later, ``answered`` and ``ended``.

Rings: the station ringing, and the outdoor unit a visitor rang at.

The station's ``ring`` fires at once with every press. The unit's
``doorbell`` fires when the agent has named the call's unit, with the same
call id: on ``call.caller_identified``, or at once for a press whose unit is
known. A press during a live call is the same call and rings both again. A unit the station had not listed fires when its entity is added.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.components.event import (
    DoorbellEventType,
    EventDeviceClass,
    EventEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from ._api_calls import valid_call_id
from .agent_contracts import Call, OutdoorUnit
from .call_sync import entry_call_registry
from .const import EVENT_AGENT_EVENT_RECEIVED
from .entity import C300XEntity, supports_capability
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key, intercom_call_event, ring_press_seq
from .stair_light import (
    STAIR_LIGHT_ON,
    bus_stair_light_address,
    configured_stair_light_seconds,
    entry_stair_light_timer,
)
from .unit_entity import C300XUnitEntity, async_track_outdoor_units
from .video import resolve_doorbell_camera_entity_id

if TYPE_CHECKING:
    from homeassistant.core import Event

PARALLEL_UPDATES = 0
DOOR_OPENED = "opened"
STAIR_LIGHT_ACTIVATED = "activated"
STAIR_LIGHT_DEACTIVATED = "deactivated"
INTERCOM_CALL_EVENT_TYPES = ["incoming", "outgoing", "peer_identified", "answered", "ended"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the station's ring, stair light and intercom call, and each outdoor unit's ring and door."""

    rings = supports_capability(entry, "doorbell_events")
    outcomes = rings and supports_capability(entry, "calls")
    doors = supports_capability(entry, "locks")
    entities: list[EventEntity] = []
    if supports_capability(entry, "display_navigation"):
        entities.append(C300XDisplayWakeEventEntity(entry))
    if rings:
        entities.append(C300XStationRingEventEntity(entry))
    if supports_capability(entry, "star_key"):
        entities.append(C300XStarKeyEventEntity(entry))
    if supports_capability(entry, "floor_bell"):
        entities.append(C300XFloorBellEventEntity(entry))
    if supports_capability(entry, "stair_light"):
        entities.append(C300XStairLightEventEntity(entry))
    if supports_capability(entry, "intercom_calls"):
        entities.append(C300XIntercomCallEventEntity(entry))
    if entities:
        async_add_entities(entities)
    if not (rings or doors):
        return

    def build(unit: OutdoorUnit) -> list[EventEntity]:
        unit_entities: list[EventEntity] = []
        if rings:
            unit_entities.append(C300XUnitDoorbellEventEntity(entry, unit))
        if outcomes:
            unit_entities.append(C300XUnitCallOutcomeEventEntity(entry, unit))
        if doors:
            unit_entities.append(C300XUnitDoorEventEntity(entry, unit))
        return unit_entities

    async_track_outdoor_units(hass, entry, async_add_entities, build)


class C300XUnitCallOutcomeEventEntity(EventEntity, C300XUnitEntity):
    """Report only the entrance confirmed for this press, never the default."""

    _attr_translation_key = "call_outcome"
    _attr_event_types = ["answered", "ended", "missed"]
    _attr_should_poll = False

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "call_outcome")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._agent_event))

    @callback
    def _agent_event(self, event: Event) -> None:
        data = event.data
        if data.get("entry_id") != self._entry.entry_id or data.get("unit") != self.unit_id:
            return
        key = agent_event_key(data)
        if key not in ("call_answered", "call_ended", "call_missed"):
            return
        call_id = valid_call_id(data.get("call_id"))
        press = ring_press_seq(data)
        raw = data.get("data")
        if call_id is None or press is None or not isinstance(raw, Mapping):
            return
        if key != "call_missed" and (
            raw.get("call_id") != call_id or raw.get("unit") != self.unit_id
            or raw.get("attribution") != "caller_frame" or raw.get("kind", "ring") != "ring"
        ):
            return
        attrs: dict[str, Any] = {
            "call_id": call_id, "press_seq": press, "unit": self.unit_id,
            "unit_name": self._unit.name or None,
        }
        duration = raw.get("duration_ms")
        if type(duration) is int and duration >= 0:
            attrs["duration_ms"] = duration
        source = raw.get("answered_by")
        if source in ("ha", "app", "display", "station", "answering_machine"):
            attrs["answered_by"] = source
        if key == "call_ended" and isinstance(raw.get("reason"), str):
            attrs["reason"] = raw["reason"]
        self._trigger_event(key.removeprefix("call_"), attrs)
        self.async_write_ha_state()


class _StationFrameEvent(EventEntity):
    """Fires one event type for one agent event of this entry."""

    _attr_should_poll = False
    _entry: BticinoC300XConfigEntry
    _agent_event_key: str

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._agent_event))

    @callback
    def _agent_event(self, event: Event) -> None:
        data = event.data
        if data.get("entry_id") != self._entry.entry_id or agent_event_key(data) != self._agent_event_key:
            return
        fired = self._frame_event(data)
        if fired is not None:
            if self._agent_event_key in ("door_unlock_started", "stair_light_activated") and "source" in data:
                fired[1]["source"] = data["source"]
            self._trigger_event(*fired)
            self.async_write_ha_state()

    def _frame_event(self, data: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
        """The event type and attributes to fire; the entity's one type unless it has several."""

        attributes = self._frame_attributes(data)
        return None if attributes is None else (self._attr_event_types[0], attributes)

    def _frame_attributes(self, data: Mapping[str, Any]) -> dict[str, Any] | None:
        raise NotImplementedError


class C300XDisplayWakeEventEntity(_StationFrameEvent, C300XEntity):
    """Observed wake, not a claim about physical panel brightness."""

    _attr_translation_key = "display_wake"
    _attr_event_types = ["wake"]
    _agent_event_key = "display_wake"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "display_wake")

    def _frame_attributes(self, data: Mapping[str, Any]) -> dict[str, Any]:
        return {}


class C300XStarKeyEventEntity(_StationFrameEvent, C300XEntity):
    """Press and release of the monitor's star key."""

    _attr_translation_key = "star_key"
    _attr_event_types = ["pressed", "released"]

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "star_key")

    @callback
    def _agent_event(self, event: Event) -> None:
        if event.data.get("entry_id") != self._entry.entry_id:
            return
        key = agent_event_key(event.data)
        if key in ("star_key_pressed", "star_key_released"):
            self._trigger_event(key.removeprefix("star_key_"), {})
            self.async_write_ha_state()


class C300XFloorBellEventEntity(_StationFrameEvent, C300XEntity):
    """The wired floor bell connected to this indoor station."""

    _attr_device_class = EventDeviceClass.DOORBELL
    # Off by default: few stations have a floor bell wired, and a second
    # doorbell event on the station device lets HomeKit link the station
    # camera to this one instead of Station ring.
    _attr_entity_registry_enabled_default = False
    _attr_event_types = [DoorbellEventType.RING]
    _attr_translation_key = "floor_bell"
    _agent_event_key = "floor_bell_pressed"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "floor_bell")

    def _frame_attributes(self, data: Mapping[str, Any]) -> dict[str, Any]:
        return {}


class C300XUnitDoorEventEntity(_StationFrameEvent, C300XUnitEntity):
    """This outdoor unit's door was opened, by whatever opened it."""

    _attr_event_types = [DOOR_OPENED]
    _attr_translation_key = "door"
    _agent_event_key = "door_unlock_started"

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "door_event")

    def _frame_attributes(self, data: Mapping[str, Any]) -> dict[str, Any] | None:
        # The agent names the unit of the lock's address; call_id is set
        # while the unit has a live call.
        if data.get("unit") != self.unit_id:
            return None
        return {"call_id": data.get("call_id")}


class C300XStairLightEventEntity(_StationFrameEvent, C300XEntity):
    """The stair light was switched on, from the station, the app or Home Assistant."""

    _attr_event_types = [STAIR_LIGHT_ACTIVATED]
    _attr_translation_key = "stair_light"
    _agent_event_key = "stair_light_activated"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "stair_light_event")
        if configured_stair_light_seconds(entry):
            self._attr_event_types = [STAIR_LIGHT_ACTIVATED, STAIR_LIGHT_DEACTIVATED]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (timer := entry_stair_light_timer(self._entry)) is not None:
            self.async_on_remove(timer.subscribe(self._stair_light_changed))

    @callback
    def _stair_light_changed(self, address: str, on: bool) -> None:
        if not on:
            self._trigger_event(STAIR_LIGHT_DEACTIVATED, {"address": address, STAIR_LIGHT_ON: False})
            self.async_write_ha_state()

    def _frame_attributes(self, data: Mapping[str, Any]) -> dict[str, Any] | None:
        frame = data.get("data")
        address = frame.get("address") if isinstance(frame, Mapping) else None
        if entry_stair_light_timer(self._entry) is not None and bus_stair_light_address(address) is not None:
            return {"address": address, STAIR_LIGHT_ON: True}
        return {"address": address}


class C300XIntercomCallEventEntity(_StationFrameEvent, C300XEntity):
    """A call between indoor units: placed, the other unit named, answered, ended.

    Each agent event ``intercom.call`` fires one event; the attributes are
    those of the call at that moment (native_agent/API.md, Intercom calls).
    """

    _attr_event_types = INTERCOM_CALL_EVENT_TYPES
    _attr_translation_key = "intercom_call"
    _agent_event_key = "intercom_call"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "intercom_call")

    def _frame_event(self, data: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
        return intercom_call_event(data)


class _RingEvent(EventEntity):
    """Rings with their call id, from the agent events on the bus."""

    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = [DoorbellEventType.RING]
    _attr_should_poll = False
    _entry: BticinoC300XConfigEntry

    def _init_ring(self) -> None:
        self._last_ring_at: str | None = None
        self._last_call_id: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._restore_last_ring()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._agent_event))

    async def _restore_last_ring(self) -> None:
        """The last ring survives a restart.

        Home Assistant restores the event, but these attributes are the
        entity's own.
        """

        state = await self.async_get_last_state()
        if state is None or self._last_ring_at is not None:
            return
        ring_at = state.attributes.get("last_ring_at")
        call_id = state.attributes.get("call_id")
        self._last_ring_at = ring_at if isinstance(ring_at, str) and ring_at else None
        self._last_call_id = call_id if isinstance(call_id, str) else None

    @callback
    def _agent_event(self, event: Event) -> None:
        data = event.data
        if data.get("entry_id") != self._entry.entry_id:
            return
        call_id = data.get("call_id")
        if not isinstance(call_id, str):
            return
        attributes = self._ring_attributes(agent_event_key(data), data)
        if attributes is not None:
            self._ring(call_id, attributes, data.get("event_at"))

    def _ring(self, call_id: str, attributes: dict[str, Any], ring_at: Any) -> None:
        self._last_call_id = call_id
        self._last_ring_at = ring_at
        self._trigger_event(DoorbellEventType.RING, {"call_id": call_id, **attributes})
        self.async_write_ha_state()

    def _ring_attributes(self, key: str | None, data: Mapping[str, Any]) -> dict[str, Any] | None:
        raise NotImplementedError

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hass = getattr(self, "hass", None)
        return {
            "call_id": self._last_call_id,
            "last_ring_at": self._last_ring_at,
            "camera_entity_id": resolve_doorbell_camera_entity_id(hass, self._entry) if hass else None,
        }


class C300XStationRingEventEntity(_RingEvent, C300XEntity):
    """Report the entrance immediately only if this press already identifies it."""

    _attr_translation_key = "ring"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        C300XEntity.__init__(self, entry, "ring")
        self._init_ring()

    def _ring_attributes(self, key: str | None, data: Mapping[str, Any]) -> dict[str, Any] | None:
        if key != "doorbell_pressed":
            return None
        press = ring_press_seq(data)
        attributes = {"unit": data.get("unit"), **({"press_seq": press} if press is not None else {})}
        registry = entry_call_registry(self._entry)
        if registry and press is not None:
            call = registry.call(data["call_id"])
            if call and call.press_seq == press and call.attribution == "caller_frame" and call.unit == data.get("unit"):
                attributes["unit_name"] = registry.unit_name(call.unit)
        return attributes


class C300XUnitDoorbellEventEntity(_RingEvent, C300XUnitEntity):
    """A visitor rang at this outdoor unit."""

    _attr_translation_key = "doorbell_event"

    def __init__(self, entry: BticinoC300XConfigEntry, unit: OutdoorUnit) -> None:
        C300XUnitEntity.__init__(self, entry, unit, "doorbell")
        self._init_ring()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._claim_rings()

    @callback
    def _claim_rings(self) -> None:
        """Listen for this unit's rings, and fire those that came before."""

        registry = self._calls
        if registry is None:
            return
        unit_id = self.unit_id
        registry.ring_listeners.add(unit_id)
        self.async_on_remove(lambda: registry.ring_listeners.discard(unit_id))
        for call in registry.take_waiting_rings(unit_id):
            self._ring(call.call_id, self._call_attributes(call), dt_util.utcnow().isoformat())

    def _ring_attributes(self, key: str | None, data: Mapping[str, Any]) -> dict[str, Any] | None:
        # call_sync names the unit that rings, once per unit and press.
        if data.get("ring_unit_id") != self.unit_id:
            return None
        registry = self._calls
        return self._call_attributes(registry.call(data["call_id"]) if registry is not None else None)

    def _call_attributes(self, call: Call | None) -> dict[str, Any]:
        result = {
            "unit": self.unit_id,
            "unit_name": self._unit.name or None,
            "attribution": call.attribution if call is not None else None,
        }
        return {**result, "press_seq": call.press_seq} if call is not None and call.press_seq is not None else result

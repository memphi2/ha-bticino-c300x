"""Binary sensors: the Home Call and the door contacts of the outdoor units."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api_errors import C300XAgentApiError
from .const import EVENT_AGENT_EVENT_RECEIVED, SIGNAL_AGENT_INFO_CHANGED
from .device_user import media_user_attributes
from .entity import C300XEntity, supports_capability
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .event_types import HA_HOME_CALL_EVENTS
from .media_status import home_call_payload as _home_call_payload
from .unit_entity import async_track_outdoor_units
from .unit_platforms import C300XUnitDoorContactBinarySensor
from .value_parsing import optional_int as _optional_int

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Home Call sensor and the door contact of each outdoor unit that has one."""

    entities: list[BinarySensorEntity] = []
    if supports_capability(entry, "display_navigation"):
        entities.append(C300XScreenBinarySensor(entry))
    if supports_capability(entry, "home_call"):
        entities.append(C300XHomeCallActiveBinarySensor(entry))
    async_add_entities(entities)
    if supports_capability(entry, "outdoor_units"):
        async_track_outdoor_units(
            hass, entry, async_add_entities,
            lambda unit: [C300XUnitDoorContactBinarySensor(entry, unit)],
            wants=lambda unit: unit.door is not None,
        )


class C300XScreenBinarySensor(C300XEntity, BinarySensorEntity):
    """Read the GUI screen state, never infer it from wakes or commands."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "screen_on"
    _attr_should_poll = True
    _refresh_on_reconnect = True
    _attr_is_on: bool | None = None

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "screen_on")
        self._reading = 0

    @property
    def available(self) -> bool:
        return super().available and self._attr_is_on is not None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._screen_changed))
        await self.async_update()

    @callback
    def _handle_c300x_connection_state_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id and not super().available:
            self._reading += 1
            self._attr_is_on = None
        super()._handle_c300x_connection_state_changed(entry_id)

    @callback
    def _screen_changed(self, event: Event) -> None:
        if event.data.get("entry_id") == self._entry.entry_id and agent_event_key(event.data) == "display_screen_changed":
            self._reading += 1
            self.async_schedule_update_ha_state(force_refresh=True)

    async def async_update(self) -> None:
        self._reading += 1
        reading = self._reading
        try:
            state = await self._entry.runtime_data.api.async_screen_on()
        except C300XAgentApiError:
            if reading == self._reading:
                self._attr_is_on = None
            return
        if reading == self._reading:
            self._attr_is_on = state if super().available else None


class C300XHomeCallActiveBinarySensor(C300XEntity, BinarySensorEntity):
    """Home-call state from native agent SIP events."""

    _attr_should_poll = False
    _attr_translation_key = "home_call_active"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "home_call_active")
        self._restarts = self._restart_count()
        self._running = False
        self._active = False
        self._answered = False
        self._rtp_proxy = False
        self._target_audio_port: int | None = None
        self._rtp_packets = 0
        self._rtcp_packets = 0
        self._last_error: str | None = None

    @property
    def is_on(self) -> bool:
        """Return true while the native agent reports a home call."""

        return self._running or self._active or self._answered

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return native home-call metadata."""

        attributes: dict[str, Any] = {
            "phase": self._phase,
            "answered": self._answered,
            "rtp_proxy": self._rtp_proxy,
            "rtp_packets": self._rtp_packets,
            "rtcp_packets": self._rtcp_packets,
            **media_user_attributes(self._entry),
        }
        if self._target_audio_port is not None:
            attributes["target_audio_port"] = self._target_audio_port
        if self._last_error:
            attributes["last_error"] = self._last_error
        return attributes

    @property
    def _phase(self) -> str:
        if self._answered:
            return "answered"
        if self._running or self._active:
            return "ringing"
        return "idle"

    async def async_added_to_hass(self) -> None:
        """Subscribe to native agent event updates."""

        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL_AGENT_INFO_CHANGED, self._handle_agent_restarted,
        ))
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_AGENT_EVENT_RECEIVED,
                self._handle_agent_event,
            )
        )

    def _restart_count(self) -> int:
        return int(getattr(getattr(self._entry.runtime_data, "diagnostics", None), "agent_restart_count", 0) or 0)

    @callback
    def _handle_agent_restarted(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id and self._restart_count() != self._restarts:
            self._restarts = self._restart_count()
            self._apply_status({})
            self.async_write_ha_state()

    @callback
    def _handle_agent_event(self, event: Event) -> None:
        if event.data.get("entry_id") != self._entry.entry_id:
            return
        event_type = agent_event_key(event.data)
        if event_type == "agent_restarted":
            self._apply_status({})
            self.async_write_ha_state()
            return
        if event_type not in HA_HOME_CALL_EVENTS:
            return
        payload = _home_call_payload(event.data)
        if event_type == "home_call_ended":
            self._apply_status(
                {
                    **payload,
                    "running": False,
                    "active": False,
                    "answered": False,
                    "rtp_proxy": False,
                    "target_audio_port": 0,
                }
            )
        elif event_type == "home_call_answered":
            self._apply_status(
                {
                    **payload,
                    "running": payload.get("running", True),
                    "active": payload.get("active", True),
                    "answered": payload.get("answered", True),
                }
            )
        else:
            self._apply_status(
                {
                    **payload,
                    "running": payload.get("running", True),
                    "active": payload.get("active", True),
                    "answered": payload.get("answered", False),
                }
            )
        self.async_write_ha_state()

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._running = bool(status.get("running"))
        self._active = bool(status.get("active"))
        self._answered = bool(status.get("answered"))
        self._rtp_proxy = bool(status.get("rtp_proxy"))
        self._target_audio_port = _optional_int(status.get("target_audio_port"))
        self._rtp_packets = _optional_int(status.get("rtp_packets"), 0) or 0
        self._rtcp_packets = _optional_int(status.get("rtcp_packets"), 0) or 0
        self._last_error = (
            str(status["last_error"]) if status.get("last_error") else None
        )

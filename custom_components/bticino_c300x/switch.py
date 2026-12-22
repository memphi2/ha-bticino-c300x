"""Switches for BTicino C300X."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import C300XAgentApiError
from .assist_support import entry_assist_satellite_supported
from .assist_switch import C300XAssistListeningToneSwitch
from .capabilities import ringer_mute_supported
from .const import EVENT_AGENT_EVENT_RECEIVED, SIGNAL_SETTING_STATE
from .entity import C300XEntity, supports_capability
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .setup_reads import RINGER_STATUS, async_setup_read
from .switch_busy_tone import C300XSoftBusyToneSwitch
from .switch_display import C300XTouchToneSwitch
from .switch_save_images import async_add_save_images_switches
from .switch_wifi import C300XWifiPowerSaveSwitch

PARALLEL_UPDATES = 1
SCAN_INTERVAL = timedelta(minutes=5)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C300X switches."""

    entities: list[SwitchEntity] = []
    if supports_capability(entry, "touch_tone"):
        entities.append(C300XTouchToneSwitch(entry))
    if supports_capability(entry, "wifi"):
        entities.append(C300XWifiPowerSaveSwitch(entry))
    if supports_capability(entry, "busy_tone"):
        entities.append(C300XSoftBusyToneSwitch(entry))
    if entry_assist_satellite_supported(entry):
        entities.append(C300XAssistListeningToneSwitch(entry))
    async_add_save_images_switches(hass, entry, entities, async_add_entities)
    if ringer_mute_supported(entry.runtime_data.capabilities):
        entities.append(C300XRingerMuteSwitch(entry))
    if supports_capability(entry, "answering_machine"):
        entities.append(C300XAnsweringMachineSwitch(entry))
    async_add_entities(entities)


class C300XRingerMuteSwitch(C300XEntity, SwitchEntity):
    """Mute or unmute the C300X ringer."""

    _attr_should_poll = False
    _attr_translation_key = "ringer_mute"
    _refresh_on_reconnect = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "ringer_mute")
        self._muted: bool | None = None
        self._attr_available = True
        self._state_generation = 0

    @property
    def is_on(self) -> bool | None:
        """Return whether the ringer is muted."""

        return self._muted

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Mute the ringer."""

        await self._set_muted(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Unmute the ringer."""

        await self._set_muted(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh ringer mute state."""

        await self._async_read(self._entry.runtime_data.api.async_ringer_status)

    async def _async_read(self, read: Callable[[], Awaitable[dict[str, Any]]]) -> None:
        generation = self._state_generation
        try:
            status = await read()
        except C300XAgentApiError:
            if generation == self._state_generation:
                self._attr_available = False
            return
        if generation == self._state_generation:
            self._apply_status(status)

    async def _set_muted(self, muted: bool) -> None:
        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_set_ringer_muted(muted)
        except C300XAgentApiError as err:
            raise HomeAssistantError(f"C300X ringer mute update failed: {err}") from err
        if generation == self._state_generation:
            self._state_generation += 1
            self._apply_status(status)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._muted = status.get("muted")
        self._attr_available = isinstance(self._muted, bool) and status.get("available") is not False

    async def async_added_to_hass(self) -> None:
        """Subscribe to push state updates."""

        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, SIGNAL_SETTING_STATE, self._handle_setting_state,
        ))
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_AGENT_EVENT_RECEIVED,
                self._handle_agent_event,
            )
        )
        # After the subscriptions: a push during the read supersedes it. The
        # volume number starts from the same answer of the station.
        api = self._entry.runtime_data.api
        await self._async_read(
            lambda: async_setup_read(self._entry, RINGER_STATUS, api.async_ringer_status)
        )

    @callback
    def _handle_agent_event(self, event: Any) -> None:
        event_type = agent_event_key(event.data)
        self._handle_setting_state(event.data.get("entry_id"), event_type, event.data.get("data", {}))

    @callback
    def _handle_setting_state(self, entry_id: str, event_type: str | None, data: Any) -> None:
        if entry_id != self._entry.entry_id or not isinstance(data, Mapping):
            return
        if event_type not in {"ringer_muted", "ringer_unmuted"}:
            return
        self._state_generation += 1
        self._muted = event_type == "ringer_muted"
        self._attr_available = data.get("available") is not False
        self.async_write_ha_state()


class C300XAnsweringMachineSwitch(C300XEntity, SwitchEntity):
    """Enable or disable the C300X answering machine."""

    # Message events report saved messages, not the switch on the display.
    _attr_should_poll = True
    _refresh_on_reconnect = True
    _attr_translation_key = "answering_machine"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "answering_machine")
        self._enabled: bool | None = None
        self._greeting_message_enabled: bool | None = None
        self._attr_available = True

    @property
    def is_on(self) -> bool | None:
        """Return whether the answering machine is enabled."""

        return self._enabled

    @property
    def extra_state_attributes(self) -> dict[str, bool | None]:
        """Return answering-machine status metadata."""

        return {"greeting_message_enabled": self._greeting_message_enabled}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the answering machine."""

        await self._set_enabled(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the answering machine."""

        await self._set_enabled(False)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh answering-machine state."""

        try:
            status = await self._entry.runtime_data.api.async_answering_machine_status()
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._apply_status(status)

    async def async_added_to_hass(self) -> None:
        """Read the state once Home Assistant uses the switch."""

        await super().async_added_to_hass()
        await self.async_update()

    async def _set_enabled(self, enabled: bool) -> None:
        try:
            status = await self._entry.runtime_data.api.async_set_answering_machine_enabled(
                enabled
            )
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X answering machine update failed") from err
        self._apply_status(status)

    def _apply_status(self, status: dict[str, Any]) -> None:
        self._enabled = status.get("enabled")
        self._greeting_message_enabled = status.get("greeting_message_enabled")
        self._attr_available = True

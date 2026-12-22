"""Number entities for BTicino C300X."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.components.number import NumberEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from ._api_device import CALL_VOLUME_FIELDS
from .api import C300XAgentApiError
from .brightness import async_setup_brightness
from .const import EVENT_AGENT_EVENT_RECEIVED, SIGNAL_SETTING_STATE
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .setup_reads import RINGER_STATUS, async_setup_read
from .value_parsing import ringer_volume as _coerce_active_ringer_volume

if TYPE_CHECKING:
    from homeassistant.core import Event

PARALLEL_UPDATES = 1
SCAN_INTERVAL = timedelta(minutes=5)
_RINGER_VOLUME_MIN = 0
_RINGER_VOLUME_MAX = 10
_RINGER_VOLUME_STEP = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C300X number entities."""

    if _supports_ringer_volume(entry):
        volume = C300XRingerVolumeNumber(entry)
        status = await volume.async_read_at_setup()
        calls = _CallVolumes(entry)
        entities: list[NumberEntity] = [volume]
        for key in CALL_VOLUME_FIELDS:
            value = status.get(key)
            if type(value) is int and 0 <= value <= 10:
                entities.append(C300XCallVolumeNumber(calls, key, value))
        async_add_entities(entities)
    await async_setup_brightness(entry, async_add_entities)


class _CallVolumes:
    """Share one GUI read across the two consecutive HA number polls."""

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        self.entry = entry
        self.lock = asyncio.Lock()
        self.levels: dict[str, int] = {}
        self.until = 0.0
        self.generation = 0
        self.last_event: Event | None = None

    def invalidate(self) -> None:
        self.generation += 1
        self.until = 0.0

    async def read(self, key: str) -> int | None:
        async with self.lock:
            if monotonic() < self.until:
                return self.levels.get(key)
            # A call can end during a poll; HA coalesces the second update.
            for _ in range(2):
                if not self.entry.runtime_data.connection_state.available:
                    break
                generation = self.generation
                try:
                    self.levels = await self.entry.runtime_data.api.async_call_volumes()
                except C300XAgentApiError:
                    self.levels = {}
                if generation == self.generation:
                    self.until = monotonic() + 1
                    return self.levels.get(key)
            return None


class C300XCallVolumeNumber(C300XEntity, NumberEntity):
    """Saved conversation level, independent of ringtone and SIP volume."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = True
    _attr_native_min_value = 0
    _attr_native_max_value = 10
    _attr_native_step = 1
    _refresh_on_reconnect = True

    def __init__(self, calls: _CallVolumes, key: str, value: int) -> None:
        super().__init__(calls.entry, key)
        self._calls = calls
        self._key = key
        self._attr_translation_key = key
        self._attr_native_value = value

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._call_changed))

    @callback
    def _call_changed(self, event: Event) -> None:
        if event.data.get("entry_id") != self._entry.entry_id:
            return
        key = agent_event_key(event.data)
        payload = event.data.get("data")
        if key == "call_ended" or (
            key == "intercom_call" and isinstance(payload, Mapping) and payload.get("phase") == "ended"
        ):
            # HA can start the first entity's refresh before notifying its sibling.
            if self._calls.last_event is not event:
                self._calls.last_event = event
                self._calls.invalidate()
            self.async_schedule_update_ha_state(force_refresh=True)

    @callback
    def _handle_c300x_connection_state_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id and not self._entry.runtime_data.connection_state.available:
            self._calls.invalidate()
            self._attr_available = False
            self._attr_native_value = None
        super()._handle_c300x_connection_state_changed(entry_id)

    async def async_update(self) -> None:
        if not self._entry.runtime_data.connection_state.available:
            return
        value = await self._calls.read(self._key)
        self._attr_available = value is not None
        self._attr_native_value = value

    async def async_set_native_value(self, value: float) -> None:
        level = _coerce_active_ringer_volume(value)
        if level is None:
            raise HomeAssistantError("Conversation volume must be an integer from 0 to 10")
        async with self._calls.lock:
            self._calls.invalidate()
            generation = self._calls.generation
            try:
                levels = await self._entry.runtime_data.api.async_set_call_volume(self._key, level)
            except C300XAgentApiError as err:
                self._attr_available = False
                self.async_write_ha_state()
                raise HomeAssistantError("Conversation volume update failed") from err
            if generation != self._calls.generation:
                return
            self._attr_native_value = levels[self._key]
            self._attr_available = True
            self.async_write_ha_state()


class C300XRingerVolumeNumber(C300XEntity, NumberEntity):
    """Set the C300X ringer volume."""

    _attr_should_poll = False
    _attr_translation_key = "ringer_volume"
    _refresh_on_reconnect = True
    _attr_native_min_value = _RINGER_VOLUME_MIN
    _attr_native_max_value = _RINGER_VOLUME_MAX
    _attr_native_step = _RINGER_VOLUME_STEP

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "ringer_volume")
        self._volume: int | None = None
        self._attr_available = True
        self._state_generation = 0

    @property
    def native_value(self) -> int | None:
        """Return the current ringer volume."""

        return self._volume

    async def async_set_native_value(self, value: float) -> None:
        """Set the ringer volume."""

        volume = _coerce_active_ringer_volume(value)
        if volume is None:
            raise HomeAssistantError("Ringer volume must be between 0 and 10")
        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_set_ringer_volume(volume)
        except C300XAgentApiError as err:
            if generation == self._state_generation:
                await self.async_update()
            self.async_write_ha_state()
            raise HomeAssistantError("C300X ringer volume update failed") from err
        if generation == self._state_generation:
            self._state_generation += 1
            self._apply_status(status)
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Refresh ringer volume through the agent read-only endpoint."""

        await self._async_read(self._entry.runtime_data.api.async_ringer_status)

    async def async_read_at_setup(self) -> Mapping[str, Any]:
        """Start from the answer the mute switch reads as well."""

        api = self._entry.runtime_data.api
        return await self._async_read(
            lambda: async_setup_read(self._entry, RINGER_STATUS, api.async_ringer_status)
        )

    async def _async_read(self, read: Callable[[], Awaitable[Mapping[str, Any]]]) -> Mapping[str, Any]:
        generation = self._state_generation
        try:
            status = await read()
        except C300XAgentApiError:
            if generation == self._state_generation:
                self._attr_available = False
            return {}
        if generation == self._state_generation:
            self._apply_status(status)
        return status

    def _apply_status(self, status: Mapping[str, Any]) -> None:
        volume = _coerce_active_ringer_volume(status.get("volume"))
        self._volume = volume
        self._attr_available = volume is not None and status.get("available") is not False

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

    @callback
    def _handle_agent_event(self, event: Event) -> None:
        self._handle_setting_state(event.data.get("entry_id"), agent_event_key(event.data), event.data)

    @callback
    def _handle_setting_state(self, entry_id: str | None, event_type: str | None, data: Any) -> None:
        if entry_id != self._entry.entry_id or not isinstance(data, Mapping):
            return
        if event_type != "ringer_volume_changed":
            return
        if data.get("available") is False:
            self._state_generation += 1
            self._attr_available = False
            self.async_write_ha_state()
            return
        volume = _coerce_active_ringer_volume(data.get("volume"))
        if volume is None:
            return
        self._state_generation += 1
        self._volume = volume
        self._attr_available = True
        self.async_write_ha_state()


def _supports_ringer_volume(entry: BticinoC300XConfigEntry) -> bool:
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    ringer = capabilities.get("ringer") if isinstance(capabilities, Mapping) else None
    return (
        isinstance(ringer, Mapping)
        and ringer.get("supported") is True
        and ringer.get("volume") is True
    )

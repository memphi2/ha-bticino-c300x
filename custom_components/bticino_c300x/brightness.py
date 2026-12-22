"""Transient C300X display brightness, available only while lit."""

import asyncio
from datetime import datetime, timedelta
from time import monotonic

from homeassistant.components.number import NumberEntity
from homeassistant.const import EntityCategory
from homeassistant.core import Event, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from .api_errors import C300XAgentApiError
from .const import EVENT_AGENT_EVENT_RECEIVED
from .device_profile import C300X, entry_profile
from .entity import C300XEntity, supports_capability
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key


async def async_setup_brightness(entry: BticinoC300XConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    """Probe the panel even in standby, without waking it."""
    if not supports_capability(entry, "display_navigation") or entry_profile(entry).model != C300X:
        return
    try:
        maximum, level = await entry.runtime_data.api.async_brightness()
    except C300XAgentApiError:
        return
    async_add_entities([C300XBrightness(entry, maximum, level)])


class C300XBrightness(C300XEntity, NumberEntity):
    """Adjust a lit panel without changing its power state."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "brightness"
    _attr_icon = "mdi:brightness-6"
    _attr_native_min_value = 1
    _attr_native_step = 1
    _attr_should_poll = True
    _refresh_on_reconnect = True

    def __init__(self, entry: BticinoC300XConfigEntry, maximum: int, level: int | None) -> None:
        super().__init__(entry, "brightness")
        self._attr_native_max_value = maximum
        self._attr_native_value = level
        self._io = asyncio.Lock()
        self._generation = 0
        self._last_read = float("-inf")

    @property
    def available(self) -> bool:
        return super().available and self._attr_native_value is not None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._screen_changed))
        if not self._entry.pref_disable_polling:
            self.async_on_remove(async_track_time_interval(self.hass, self._check_lit, timedelta(minutes=1)))

    @callback
    def _check_lit(self, _now: datetime) -> None:
        # The platform already checks every fifth minute, including in standby.
        if self.available and not self._io.locked() and monotonic() - self._last_read >= 55:
            self.async_schedule_update_ha_state(force_refresh=True)

    @callback
    def _handle_c300x_connection_state_changed(self, entry_id: str) -> None:
        if entry_id == self._entry.entry_id and not super().available:
            self._generation += 1
            self._attr_native_value = None
        super()._handle_c300x_connection_state_changed(entry_id)

    @callback
    def _screen_changed(self, event: Event) -> None:
        if event.data.get("entry_id") == self._entry.entry_id and agent_event_key(event.data) == "display_screen_changed":
            self._generation += 1
            self._attr_native_value = None
            self.async_write_ha_state()
            self.async_schedule_update_ha_state(force_refresh=True)

    async def async_update(self) -> None:
        async with self._io:
            # HA coalesces a screen event that arrives during a platform read.
            for _ in range(2):
                if not super().available:
                    return
                generation = self._generation
                try:
                    maximum, level = await self._entry.runtime_data.api.async_brightness()
                except C300XAgentApiError:
                    self._attr_native_value = None
                    return
                if generation == self._generation:
                    self._last_read = monotonic()
                    self._attr_native_max_value = maximum
                    self._attr_native_value = level
                    return

    async def async_set_native_value(self, value: float) -> None:
        if isinstance(value, bool) or not 1 <= value <= self.native_max_value or int(value) != value:
            raise HomeAssistantError("Invalid panel brightness")
        generation = self._generation
        async with self._io:
            if not self.available or generation != self._generation:
                raise HomeAssistantError("Panel brightness unavailable")
            try:
                maximum, level = await self._entry.runtime_data.api.async_brightness(int(value))
            except C300XAgentApiError as err:
                self._attr_native_value = None
                self.async_write_ha_state()
                raise HomeAssistantError("Panel brightness not confirmed") from err
            if generation == self._generation:
                self._attr_native_max_value = maximum
                self._attr_native_value = level
                self.async_write_ha_state()

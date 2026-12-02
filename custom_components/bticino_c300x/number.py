"""Number entities for BTicino C300X."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.components.number import NumberEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import C300XAgentApiError
from .const import EVENT_AGENT_EVENT_RECEIVED, SIGNAL_SETTING_STATE
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key
from .setup_reads import RINGER_STATUS, async_setup_read
from .value_parsing import ringer_volume as _coerce_active_ringer_volume

if TYPE_CHECKING:
    from homeassistant.core import Event

PARALLEL_UPDATES = 1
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
        await volume.async_read_at_setup()
        async_add_entities([volume])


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

    async def async_read_at_setup(self) -> None:
        """Start from the answer the mute switch reads as well."""

        api = self._entry.runtime_data.api
        await self._async_read(
            lambda: async_setup_read(self._entry, RINGER_STATUS, api.async_ringer_status)
        )

    async def _async_read(self, read: Callable[[], Awaitable[Mapping[str, Any]]]) -> None:
        generation = self._state_generation
        try:
            status = await read()
        except C300XAgentApiError:
            if generation == self._state_generation:
                self._attr_available = False
            return
        if generation == self._state_generation:
            self._apply_status(status)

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

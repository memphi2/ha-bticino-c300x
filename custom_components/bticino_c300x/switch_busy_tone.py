"""The agent's soft busy tone, laid over the station's own."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .api_errors import C300XAgentApiError
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error

_HELD = ("overlay_held", "overlay_takeover_pending")


class C300XSoftBusyToneSwitch(C300XEntity, SwitchEntity):
    """Off is the station's own busy tone; on, the station plays a soft two-note tone instead."""

    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "soft_busy_tone"
    _refresh_on_reconnect = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "soft_busy_tone")
        self._attr_is_on = None
        self._state_generation = 0

    def _apply(self, status: dict[str, bool]) -> None:
        self._attr_is_on = status["soft"]
        self._attr_available = status["supported"] or status["soft"]

    async def async_update(self) -> None:
        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_busy_tone_status()
        except C300XAgentApiError:
            if generation == self._state_generation:
                self._attr_available = False
            return
        # An acknowledged write supersedes a read already in flight.
        if generation == self._state_generation:
            self._apply(status)

    async def async_added_to_hass(self) -> None:
        """Read the state once Home Assistant uses the switch."""

        await super().async_added_to_hass()
        await self.async_update()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, soft: bool) -> None:
        try:
            status = await self._entry.runtime_data.api.async_set_busy_tone(soft)
        except C300XAgentApiError as err:
            if getattr(err, "agent_state", None) in _HELD:
                raise home_assistant_error("soft_busy_tone_held", entry=self._entry) from err
            raise home_assistant_error("soft_busy_tone_failed", entry=self._entry) from err
        self._state_generation += 1
        self._apply(status)
        self.async_write_ha_state()

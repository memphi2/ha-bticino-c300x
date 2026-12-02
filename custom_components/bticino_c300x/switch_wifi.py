"""The Wi-Fi power save setting the agent applies on the station."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .api_errors import C300XAgentApiError
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error


class C300XWifiPowerSaveSwitch(C300XEntity, SwitchEntity):
    """On is the stock behaviour; off makes the agent keep power save off."""

    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "wifi_power_save"
    _refresh_on_reconnect = True

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "wifi_power_save")
        self._attr_is_on = None
        self._state_generation = 0

    def _apply(self, status: dict[str, Any]) -> None:
        self._attr_is_on = status["power_save_setting"]
        self._attr_available = True

    async def async_update(self) -> None:
        generation = self._state_generation
        try:
            status = await self._entry.runtime_data.api.async_wifi_status()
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

    async def _set(self, enabled: bool) -> None:
        try:
            status = await self._entry.runtime_data.api.async_set_wifi_power_save(enabled)
        except C300XAgentApiError as err:
            if (getattr(err, "http_status", None), getattr(err, "agent_state", None)) == (
                503, "wifi_worker_unavailable",
            ):
                # Saved on the station; written once its Wi-Fi worker runs.
                self._state_generation += 1
                self._attr_is_on = enabled
                self.async_write_ha_state()
                raise home_assistant_error("wifi_power_save_pending", entry=self._entry) from err
            raise home_assistant_error("wifi_power_save_failed", entry=self._entry) from err
        self._state_generation += 1
        self._apply(status)
        self.async_write_ha_state()

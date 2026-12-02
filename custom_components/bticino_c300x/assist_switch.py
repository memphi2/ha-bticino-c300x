"""The Listening tone setting of a station that is an Assist satellite.

Home Assistant keeps it, like the two selects of the satellite: the station
plays the tone only when a start of the microphone asks for it.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import RestoreEntity

from .assist_support import ASSIST_LISTENING_TONE_KEY
from .const import DOMAIN
from .entity import C300XEntity, entry_entity_unique_id
from .entry_types import BticinoC300XConfigEntry


def assist_listening_tone(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> bool:
    """True unless the station's Listening tone switch is off.

    A switch the user disabled, or one not loaded yet, reads as on: the default.
    """

    entity_id = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, entry_entity_unique_id(entry, ASSIST_LISTENING_TONE_KEY),
    )
    state = hass.states.get(entity_id) if entity_id is not None else None
    return state is None or state.state != STATE_OFF


class C300XAssistListeningToneSwitch(C300XEntity, SwitchEntity, RestoreEntity):
    """On: the station plays a tone before its microphone opens and after it closes."""

    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "assist_listening_tone"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, ASSIST_LISTENING_TONE_KEY)
        self._attr_is_on = True

    @property
    def available(self) -> bool:
        """Kept in Home Assistant: readable also while the station is away."""

        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_OFF:
            self._attr_is_on = False

    async def async_update(self) -> None:
        """The state is kept here; there is nothing to read from the station."""

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._attr_is_on = False
        self.async_write_ha_state()

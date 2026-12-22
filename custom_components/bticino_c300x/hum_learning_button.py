"""The station's Learn hum filter button.

Learning takes up to a minute while the press waits for its outcome, so the
press holds only the learning's own lock, not the platform's: the station's
other buttons, such as the door, stay usable meanwhile.
"""

from __future__ import annotations

from collections.abc import Coroutine
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory

from .doorstation_audio import async_hum_notch_offered
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .use_cases.hum_learning import HumLearningUseCase


async def async_hum_learning_buttons(entry: BticinoC300XConfigEntry) -> list[ButtonEntity]:
    """The button, where the agent sets learned hum notches."""

    if not await async_hum_notch_offered(entry):
        return []
    return [C300XLearnHumFilterButton(entry)]


class C300XLearnHumFilterButton(C300XEntity, ButtonEntity):
    """Learns the hum of the door sound; the hum filter Learned then removes it."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "learn_hum_filter"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "learn_hum_filter")

    async def async_request_call[T](self, coro: Coroutine[Any, Any, T]) -> T:
        """Run the press without the platform's lock; learning has a lock of its own."""

        return await coro

    async def async_press(self) -> None:
        """Learn the hum; an error says why nothing was learned."""

        await HumLearningUseCase(self.hass, self._entry).learn()

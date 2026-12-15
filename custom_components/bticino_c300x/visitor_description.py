"""What the latest described visitor image shows, as a sensor on the station device.

The sentence comes from the AI Task entity chosen in the settings and is kept
in the visitor journal, so the sensor has it again after a restart.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import Event, callback
from homeassistant.util import dt as dt_util

from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .visitor_ai import snapshot_media_id
from .visitor_journal import EVENT_JOURNAL_CHANGED, get_journal


class C300XVisitorDescriptionSensor(C300XEntity, SensorEntity):
    """The description of the latest visit that has one; unknown until the first."""

    _attr_should_poll = False
    _attr_translation_key = "visitor_description"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "visitor_description")
        self._visit: dict[str, Any] | None = None

    @property
    def available(self) -> bool:
        """The description is kept in Home Assistant: an unreachable station keeps it."""

        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._read()

        @callback
        def changed(event: Event) -> None:
            if event.data.get("entry_id") == self._entry.entry_id:
                self._read()
                self.async_write_ha_state()

        self.async_on_remove(self.hass.bus.async_listen(EVENT_JOURNAL_CHANGED, changed))

    def _read(self) -> None:
        journal = get_journal(self.hass, self._entry.entry_id)
        self._visit = journal.described() if journal is not None else None

    @property
    def native_value(self) -> str | None:
        return self._visit["description"] if self._visit is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        visit = self._visit or {}
        image, at = visit.get("snapshot"), visit.get("described_at")
        return {
            "visit_id": visit.get("id"),
            "call_id": visit.get("call_id"),
            "unit": visit.get("unit"),
            "described_at": dt_util.utc_from_timestamp(at).isoformat() if at is not None else None,
            "media_content_id": snapshot_media_id(self._entry.entry_id, image["name"]) if image else None,
        }

"""Station session observations and retained, confirmed missed rings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .call_registry import SIGNAL_CALLS_CHANGED
from .call_sync import entry_call_registry
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .visitor_journal import SIGNAL_JOURNAL_CHANGED, get_journal


class ObservedSensor(C300XEntity, SensorEntity):
    _attr_should_poll = False
    _signal: str

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        self._read()
        published = (self.native_value, self.extra_state_attributes)

        @callback
        def changed(entry_id: str) -> None:
            nonlocal published
            if entry_id != self._entry.entry_id:
                return
            self._read()
            current = (self.native_value, self.extra_state_attributes)
            if current != published:
                published = current
                self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, self._signal, changed))

    def _read(self) -> None:
        raise NotImplementedError


class MissedCallsSensor(ObservedSensor):
    """Count retained visits, not lifetime calls or unread notifications."""

    _signal = SIGNAL_JOURNAL_CHANGED
    _attr_translation_key = "missed_calls"

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "missed_calls")

    @property
    def available(self) -> bool:
        return self.native_value is not None

    def _read(self) -> None:
        journal = get_journal(self.hass, self._entry.entry_id)
        self._attr_native_value = (
            sum(item["outcome"] == "missed" for item in journal.items())
            if journal is not None and not journal.closed else None
        )


class ActiveSessionSensor(ObservedSensor):
    """HA observation times, never backdated from an unrelated station state."""

    _signal = SIGNAL_CALLS_CHANGED
    _attr_translation_key = "active_session"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["idle", "outdoor_call", "view"]

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "active_session")
        self._live: dict[str, tuple[datetime, dict[str, Any]]] = {}
        self._previous: dict[str, Any] | None = None

    def _read(self) -> None:
        registry = entry_call_registry(self._entry)
        if registry is None:
            return
        now = dt_util.utcnow()
        # A view can coexist with a ring. Losing priority is not an end.
        for key in self._live.keys() - registry.calls.keys():
            del self._live[key]
        for key, call in registry.calls.items():
            started, old = self._live.get(key, (now, {}))
            if call.state == "ended":
                if self._live.pop(key, None) is not None:
                    self._previous = {
                        **old, "answered_by": call.answered_by or old["answered_by"],
                        "ended_at": now.isoformat(), "end_reason": call.end_reason,
                        "duration_seconds": max(0, int((now - started).total_seconds())),
                    }
                continue
            self._live[key] = started, {
                "kind": "view" if call.kind == "view" else "outdoor_call",
                "phase": call.state, "call_id": key, "unit": call.unit,
                "answered_by": call.answered_by, "started_at": started.isoformat(),
                "answered_at": old.get("answered_at") or (
                    now.isoformat() if call.state == "answered" else None
                ),
            }
        station = registry.station_state
        current = registry.current_call
        active = self._live[current.call_id][1] if current else {}
        idle = station.state == "idle" if station else bool(registry.calls or registry.call_revision.read_at is not None)
        self._attr_native_value = active.get("kind", "idle" if idle else None)
        self._attr_extra_state_attributes = {**active, "previous_session": self._previous}

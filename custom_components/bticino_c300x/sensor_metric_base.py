"""The base of the sensors filled from the agent's system metrics.

Its own module, so the Wi-Fi sensors build on it without importing the
sensor platform that creates them.
"""

from __future__ import annotations

from asyncio import Task, current_task
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .api_errors import C300XAgentApiError
from .const import SIGNAL_SYSTEM_METRICS_CHANGED
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .system_metrics import (
    async_system_metrics,
    invalidate_system_metrics,
    metrics_are_fresh,
    metrics_cache,
)
from .value_parsing import freeze_state_value

EntityStateSnapshot = tuple[Any, Any, Any]


def entity_state_snapshot(entity: Any) -> EntityStateSnapshot:
    """Return the HA-visible state surface used for write de-duplication."""

    return (
        getattr(entity, "native_value", None),
        getattr(entity, "available", True),
        freeze_state_value(getattr(entity, "extra_state_attributes", {})),
    )



class C300XSystemMetricSensor(C300XEntity, SensorEntity):
    """Base class for low-frequency device-agent system metric sensors."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_should_poll = False
    _attr_state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
    _metric_key = ""

    def __init__(self, entry: BticinoC300XConfigEntry, key: str) -> None:
        super().__init__(entry, key)
        self._recovery_refresh_task: Task[None] | None = None
        self._recovery_generation: int | None = None
        self._last_state_snapshot: EntityStateSnapshot | None = None

    async def async_added_to_hass(self) -> None:
        """Subscribe to pushed metric events and one-shot recovery refreshes."""

        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_recovery_refresh)
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_SYSTEM_METRICS_CHANGED,
                self._handle_system_metrics_changed,
            )
        )
        self._schedule_recovery_refresh_if_needed(force=True)

    @callback
    def _cancel_recovery_refresh(self) -> None:
        if self._recovery_refresh_task is not None:
            self._recovery_refresh_task.cancel()
            self._recovery_refresh_task = None

    async def async_update(self) -> None:
        """Refresh cached system metrics from the device agent."""

        try:
            await async_system_metrics(self._entry, hass=getattr(self, "hass", None))
        except C300XAgentApiError:
            self._attr_available = False
            return
        self._attr_available = True

    @property
    def _metrics(self) -> dict[str, Any]:
        return self._entry.runtime_data.system_metrics

    @property
    def available(self) -> bool:
        return super().available and metrics_are_fresh(self._entry)

    @callback
    def _handle_c300x_connection_state_changed(self, entry_id: str) -> None:
        """Use the base subscription with generation-aware metrics recovery."""
        if entry_id != self._entry.entry_id:
            return
        if self._entry.runtime_data.connection_state.connection_state != "connected":
            invalidate_system_metrics(self._entry)
            self._cancel_recovery_refresh()
        self._schedule_recovery_refresh_if_needed()
        self._async_write_ha_state_if_changed()

    @callback
    def _handle_system_metrics_changed(self, entry_id: str) -> None:
        if entry_id != self._entry.entry_id:
            return
        self._attr_available = True
        self._async_write_ha_state_if_changed()

    @callback
    def _schedule_recovery_refresh_if_needed(self, *, force: bool = False) -> None:
        if self.hass is None:
            return
        state = self._entry.runtime_data.connection_state
        if not state.available or state.connection_state != "connected":
            return
        if not force and not self._needs_recovery_refresh():
            return
        generation = metrics_cache(self._entry).generation
        if self._recovery_refresh_task and not self._recovery_refresh_task.done():
            if self._recovery_generation == generation:
                return
            self._cancel_recovery_refresh()
        self._recovery_generation = generation
        self._recovery_refresh_task = self.hass.async_create_task(
            self._async_recovery_refresh()
        )

    async def _async_recovery_refresh(self) -> None:
        try:
            await self.async_update()
        finally:
            if self._recovery_refresh_task is current_task():
                self._recovery_refresh_task = None
        self._async_write_ha_state_if_changed()

    def _async_write_ha_state_if_changed(self) -> None:
        snapshot = entity_state_snapshot(self)
        if snapshot == self._last_state_snapshot:
            return
        self._last_state_snapshot = snapshot
        self.async_write_ha_state()

    def _needs_recovery_refresh(self) -> bool:
        if not metrics_are_fresh(self._entry):
            return True
        if not getattr(self, "_attr_available", True):
            return True
        if not bool(self._entry.runtime_data.system_metrics):
            return True
        return self.native_value is None

"""The indoor station's call camera and the fixed cameras of its outdoor units."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .assignments import assigned_actions, native_lock_allowed, track_assigned_buttons
from .call_registry import SIGNAL_CALLS_CHANGED, SIGNAL_OUTDOOR_UNITS_CHANGED
from .call_sync import entry_call_registry
from .camera_media.background_tasks import CameraBackgroundTasks
from .camera_media.ha_stream import ManagedStreamCamera
from .camera_media.view_changes import track_view_changes
from .camera_media.view_takeover import running_view_attributes
from .const import DOMAIN
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .identity import default_unit_id, station_id_known, unit_unique_id
from .unit_entity import async_track_outdoor_units
from .unit_platforms import C300XUnitCamera

_LOGGER = logging.getLogger(__name__)


@callback
def async_add_unit_cameras(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    add_entities: Callable[[Iterable[Entity]], None],
    media_camera: Callable[[], Entity],
) -> None:
    """Register the station independently of its discovered entrances."""
    if not station_id_known(entry):
        return
    add_entities([media_camera()])
    async_track_outdoor_units(hass, entry, add_entities, lambda unit: [C300XUnitCamera(entry, unit)])


def current_call_attributes(hass: HomeAssistant | None, entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    """The current call and the door button that opens its unit (else the default unit's).

    While the ring call waits for its caller frame (about 300 ms, at most
    the 1 s default fallback) its unit is not known: there is no door button
    then. The default unit's button names its unit, so the agent's
    ``call_unit_pending`` guard would not stop it opening another unit's door.
    """

    registry = entry_call_registry(entry)
    call = registry.current_call if registry is not None else None
    default = registry.default_unit if registry is not None and registry.loaded else default_unit_id(entry)
    unit_id = call.unit if call is not None else default
    if call is not None and call.kind == "ring" and call.attribution != "caller_frame":
        unit_id = None
    door = None
    if hass is not None and unit_id is not None and native_lock_allowed(entry, unit_id):
        door = er.async_get(hass).async_get_entity_id("button", DOMAIN, unit_unique_id(entry, unit_id, "door"))
    return {
        "default_unit": default,
        "call_id": call.call_id if call is not None else None,
        "call_kind": call.kind if call is not None else None,
        "call_attribution": call.attribution if call is not None else None,
        "call_media_unit_confirmed": call is not None and call.media_unit_confirmed,
        "call_state": call.state if call is not None else None,
        "call_unit": call.unit if call is not None else None,
        "call_unit_name": (registry.unit_name(call.unit) if call is not None and call.unit else None)
        if registry is not None else None,
        "door_entity_id": door,
        **assigned_actions(hass, entry, unit_id),
    }


class StationCallCamera(C300XEntity, ManagedStreamCamera):
    """Publish call changes on the indoor station's camera."""

    def _call_attributes(self) -> dict[str, Any]:
        """The current call, and the running view a card can join."""
        return {**current_call_attributes(getattr(self, "hass", None), self._entry),
                **running_view_attributes(getattr(self, "_bridge_status", {}),
                                          getattr(self, "_station_joined_view", None))}

    async def _close_ha_workers(self, tasks: CameraBackgroundTasks) -> None:
        self._source_removed = True
        await tasks.close()
        try:
            await super().async_will_remove_from_hass()
        except Exception as err:
            # Still release the agent and its WebRTC sessions after a failed join.
            _LOGGER.warning("HA camera stream cleanup failed (%s)", type(err).__name__)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        @callback
        def changed(entry_id: str) -> None:
            if entry_id == self._entry.entry_id:
                self.async_write_ha_state()

        for signal in (SIGNAL_CALLS_CHANGED, SIGNAL_OUTDOOR_UNITS_CHANGED):
            self.async_on_remove(async_dispatcher_connect(self.hass, signal, changed))
        self.async_on_remove(track_view_changes(self))
        track_assigned_buttons(self, self._entry)

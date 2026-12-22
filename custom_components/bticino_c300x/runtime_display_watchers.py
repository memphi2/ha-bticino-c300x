"""Event subscriptions for visible display pages."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .capabilities import (
    entry_device_ui_enabled,
)
from .const import (
    CONF_ALARM_ENTITY_ID,
)
from .display_bridge_notify import async_schedule_display_bridge_notify
from .display_mode import display_mode
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry

if TYPE_CHECKING:

    from homeassistant.core import HomeAssistant


async def async_track_display_updates(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> Any:
    """Track everything that changes the display pages, the energy page included."""

    # App sessions watch their visible tiles; the renderer owns its dashboard.
    if display_mode(entry) != "qml":
        return None
    unsubscribe = _async_track_display_bridge_updates(hass, entry)
    if unsubscribe is None:
        return None
    from .dashboard_energy_updates import async_track_energy_page_updates

    try:
        stop_energy = await async_track_energy_page_updates(
            hass, entry, lambda: async_schedule_display_bridge_notify(hass, entry),
        )
    except BaseException:
        # The caller never gets the unsubscribe when this is cancelled by an
        # unload or fails, so the listeners registered above end here.
        unsubscribe()
        raise
    if stop_energy is None:
        return unsubscribe

    def _unsub_all() -> None:
        unsubscribe()
        stop_energy()

    return _unsub_all


def _async_track_display_bridge_updates(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> Any:
    """Wake visible display pages for selected HA state changes, without polling."""

    alarm_entity_id = entry_config_value(entry, CONF_ALARM_ENTITY_ID, "")
    if not entry_device_ui_enabled(entry):
        return None

    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_connect
    from homeassistant.helpers.event import async_track_state_change_event

    from .dashboard_agenda import async_setup_agenda_updates
    from .dashboard_updates import (
        dashboard_state_event_changes_display,
        display_watch_ids,
    )

    selected_entity_ids, projected_entity_ids, unfiltered_entity_ids = display_watch_ids(
        entry, str(alarm_entity_id),
    )
    alarm_only_entity_ids = set(_alarmo_sensor_entity_ids(hass))

    @callback
    def _handle_alarm_state_change(event: Any) -> None:
        # The tracker below delivers only the entities it was given.
        entity_id = event.data["entity_id"]
        if (
            entity_id in projected_entity_ids
            and entity_id not in unfiltered_entity_ids
            and entity_id not in alarm_only_entity_ids
            and not dashboard_state_event_changes_display(hass, entry, event.data)
        ):
            return
        async_schedule_display_bridge_notify(hass, entry)

    # Only the entities above: Home Assistant hands this tracker their own
    # state changes, not every state change of the instance.
    tracked_entity_ids: set[str] = set()
    stop_tracking: list[Any] = []

    def _track_states() -> None:
        entity_ids = {str(alarm_entity_id), *selected_entity_ids, *alarm_only_entity_ids} - {""}
        if stop_tracking and entity_ids == tracked_entity_ids:
            return
        while stop_tracking:
            stop_tracking.pop()()
        stop_tracking.append(
            async_track_state_change_event(hass, sorted(entity_ids), _handle_alarm_state_change)
        )
        tracked_entity_ids.clear()
        tracked_entity_ids.update(entity_ids)

    @callback
    def _handle_alarmo_event(*_args: Any) -> None:
        alarm_only_entity_ids.clear()
        alarm_only_entity_ids.update(_alarmo_sensor_entity_ids(hass))
        _track_states()
        async_schedule_display_bridge_notify(hass, entry)

    _track_states()
    unsubscribers = [
        async_dispatcher_connect(
            hass,
            "alarmo_event",
            _handle_alarmo_event,
        )
    ]
    from .dashboard_visitors import visitors_enabled
    from .visitor_journal import SIGNAL_JOURNAL_CHANGED

    if visitors_enabled(entry):
        @callback
        def _refresh_visitors(entry_id: str) -> None:
            if entry_id == entry.entry_id:
                async_schedule_display_bridge_notify(hass, entry)

        unsubscribers.append(async_dispatcher_connect(hass, SIGNAL_JOURNAL_CHANGED, _refresh_visitors))

    stop_agenda = async_setup_agenda_updates(
        hass, entry, lambda: async_schedule_display_bridge_notify(hass, entry),
    )
    if stop_agenda is not None:
        unsubscribers.append(stop_agenda)

    def _unsub_all() -> None:
        while stop_tracking:
            stop_tracking.pop()()
        for unsubscribe in unsubscribers:
            unsubscribe()

    return _unsub_all


def _alarmo_sensor_entity_ids(hass: HomeAssistant) -> tuple[str, ...]:
    """Return Alarmo sensor entity ids relevant for live display refreshes."""

    alarmo_data = _alarmo_runtime_data(hass)
    if not isinstance(alarmo_data, dict):
        return ()

    entity_ids: set[str] = set()
    sensor_handler = alarmo_data.get("sensor_handler")
    sensor_config = getattr(sensor_handler, "_config", None)
    if isinstance(sensor_config, dict):
        entity_ids.update(
            str(entity_id)
            for entity_id in sensor_config
            if isinstance(entity_id, str) and "." in entity_id
        )

    for alarmo_entity in _alarmo_display_entities(alarmo_data):
        for open_sensors_name in ("open_sensors", "_open_sensors"):
            open_sensors = getattr(alarmo_entity, open_sensors_name, None)
            if isinstance(open_sensors, dict):
                entity_ids.update(
                    str(entity_id)
                    for entity_id in open_sensors
                    if isinstance(entity_id, str) and "." in entity_id
                )
    return tuple(entity_ids)


def _alarmo_runtime_data(hass: HomeAssistant) -> Any:
    """Return Alarmo runtime data from Home Assistant."""

    hass_data = getattr(hass, "data", None)
    if not isinstance(hass_data, dict):
        return None
    return hass_data.get("alarmo")


def _alarmo_display_entities(alarmo_data: dict[str, Any]) -> tuple[Any, ...]:
    """Return Alarmo master and area entities known to the runtime."""

    entities: list[Any] = []
    master = alarmo_data.get("master")
    if master is not None:
        entities.append(master)
    areas = alarmo_data.get("areas")
    if isinstance(areas, dict):
        entities.extend(area for area in areas.values() if area is not None)
    return tuple(entities)

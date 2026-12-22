"""Filter selected-entity events using the same projection as the display payload."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .dashboard import _dashboard_language, dashboard_item_for_state
from .dashboard_config import configured_dashboard_entity_display_overrides
from .dashboard_entities import (
    dashboard_entity_custom_name_override,
    dashboard_entity_name_display_override,
    dashboard_entity_secondary_info_override,
)
from .dashboard_leave_home import leave_home_entity_ids
from .dashboard_situations import situations_entity_ids
from .entry_types import BticinoC300XConfigEntry


def display_watch_ids(
    entry: BticinoC300XConfigEntry, alarm_entity_id: str,
) -> tuple[set[str], set[str], set[str | None]]:
    """Select visible sources and distinguish projected from direct updates."""
    from .dashboard import _dashboard_state_entity_id
    from .dashboard_config import (
        _DASHBOARD_DEFAULT_PAGE,
        configured_actions,
        configured_alarm_page_entity_id,
        configured_dashboard_entities,
        configured_dashboard_entity_display_overrides,
        configured_status_page_enabled,
        configured_weather_entity_id,
    )

    status_enabled = configured_status_page_enabled(entry)
    overrides = configured_dashboard_entity_display_overrides(entry)
    selected_entity_ids = {
        entity_id for entity_id in configured_dashboard_entities(entry)
        if status_enabled or overrides.get(entity_id, {}).get("page") != _DASHBOARD_DEFAULT_PAGE
    }
    selected_entity_ids.update(leave_home_entity_ids(entry))
    selected_entity_ids.update(situations_entity_ids(entry))
    projected_entity_ids = selected_entity_ids.copy()
    alarm_page_entity_id = configured_alarm_page_entity_id(entry)
    if alarm_page_entity_id:
        projected_entity_ids.add(alarm_page_entity_id)
    weather_entity_id = configured_weather_entity_id(entry) if status_enabled else None
    unfiltered_entity_ids = {str(alarm_entity_id), weather_entity_id}
    # Add each visible use independently: a hidden tile may share its source
    # with an action on another page or the Alarmo quick entity.
    for entity_id in (alarm_page_entity_id, weather_entity_id):
        if entity_id:
            selected_entity_ids.add(entity_id)
    for action in configured_actions(entry).values():
        if not status_enabled and action.get("dashboard", {}).get("page") == _DASHBOARD_DEFAULT_PAGE:
            continue
        entity_id = _dashboard_state_entity_id(action, action.get("dashboard", {}))
        if entity_id:
            selected_entity_ids.add(entity_id)
            unfiltered_entity_ids.add(entity_id)

    return selected_entity_ids, projected_entity_ids, unfiltered_entity_ids


def dashboard_state_event_changes_display(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, data: dict[str, Any],
) -> bool:
    """Keep availability, capabilities, names and configured timestamps observable."""
    if "old_state" not in data or "new_state" not in data:
        return True
    entity_id = data["entity_id"]
    if entity_id in (*leave_home_entity_ids(entry), *situations_entity_ids(entry)):
        def check(state: Any) -> Any:
            return None if state is None else (
                state.state, state.attributes.get("friendly_name"), state.attributes.get("device_class"),
            )
        if check(data["old_state"]) != check(data["new_state"]):
            return True
    overrides = configured_dashboard_entity_display_overrides(entry)

    def project(state: Any) -> dict[str, Any] | None:
        return dashboard_item_for_state(
            hass, entity_id, state,
            name_display=dashboard_entity_name_display_override(overrides, entity_id),
            custom_name=dashboard_entity_custom_name_override(overrides, entity_id),
            secondary_info=dashboard_entity_secondary_info_override(overrides, entity_id),
            language=_dashboard_language(hass),
        )

    return project(data["old_state"]) != project(data["new_state"])

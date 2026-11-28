"""Dashboard card targets from the station inventory already cached by HA."""

from typing import Any

from .call_registry import units_from_stored
from .const import (
    CONF_FRONTEND_CARD_SETUP_DISMISSED,
    CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION,
    CONF_OUTDOOR_UNITS,
    FRONTEND_CARD_SETUP_REPAIR_VERSION,
)


def additional_units(entry: Any) -> tuple[str, ...]:
    inventory = units_from_stored(getattr(entry, "data", {}).get(CONF_OUTDOOR_UNITS))
    if inventory is None or inventory.default_unit is None:
        return ()
    return tuple(sorted(unit.id for unit in inventory.units if unit.id != inventory.default_unit))


def card_setup_handled(entry: Any, units: tuple[str, ...] | None = None) -> bool:
    wanted = set(additional_units(entry) if units is None else units)
    for store in (entry.data, entry.options):
        marker = store.get(CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION)
        if isinstance(marker, str):
            version, _, ids = marker.partition(":")
            if version == FRONTEND_CARD_SETUP_REPAIR_VERSION and wanted.issubset(ids.split(",")):
                return True
    return False


def mark_card_setup_handled(hass: Any, entry: Any, units: tuple[str, ...]) -> None:
    if card_setup_handled(entry, units):
        return
    version = FRONTEND_CARD_SETUP_REPAIR_VERSION
    handled = set(units)
    for store in (entry.data, entry.options):
        marker = store.get(CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION)
        if isinstance(marker, str) and marker.startswith(version + ":"):
            handled.update(filter(None, marker[len(version) + 1:].split(",")))
    hass.config_entries.async_update_entry(entry, data={
        **entry.data,
        CONF_FRONTEND_CARD_SETUP_DISMISSED: True,
        CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION: version + (":" + ",".join(sorted(handled)) if handled else ""),
    })

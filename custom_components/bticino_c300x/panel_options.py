"""The Smart Home panel's option keys and the helpers its forms share.

The panel keys never reload the entry: an open panel reads them anew for
its next view, and the wall editor saves them while the panel stays open.
"""

from collections.abc import Mapping
from typing import Any

from homeassistant import data_entry_flow

from .capabilities import entry_device_ui_enabled
from .const import MISSED_ONLY
from .display_mode import mode_from_options
from .panel_access import ACCESS, ALARMO
from .panel_details import WEATHER
from .panel_extras import ENERGY_FIELDS, ENERGY_START, POWER
from .panel_pages import HIDDEN, ORDER, ROOMS, SPECIAL_POSITIONS, has_visible_page
from .panel_scripts import SCRIPTS
from .panel_tiles import TILES
from .schema_compat import vol
from .smart_home import (
    ASSIST,
    LISTEN,
    ONLINE_MAPS,
    OPTION,
    RETURN_AFTER,
    VISITORS,
    WALL_EDIT,
)

# The quick action beside the alarm panel on the panel's Alarm page.
ALARM_ACTION = "smart_home_alarm_action"
# Protects the Alarm page from removal while set. No form writes it: the
# station's alarm shortcut opens the panel on the Alarm page by itself
# (requested(alarm=True)) and falls back to the first page when it is hidden.
ALARM_FAV = "smart_home_alarm_favourite"
CAMERA_SETTINGS = "panel_camera_settings"

PANEL_KEYS = frozenset(
    {
        TILES,
        SCRIPTS,
        CAMERA_SETTINGS,
        POWER,
        ENERGY_START,
        *ENERGY_FIELDS.values(),
        MISSED_ONLY,
        OPTION,
        ROOMS,
        ORDER,
        SPECIAL_POSITIONS,
        HIDDEN,
        LISTEN,
        ALARM_ACTION,
        ASSIST,
        ONLINE_MAPS,
        VISITORS,
        WALL_EDIT,
        ACCESS,
        ALARMO,
        WEATHER,
    }
)
# Every key an options change may touch without reloading the entry.
PANEL_OPTION_KEYS = PANEL_KEYS | {RETURN_AFTER}


def panel_has_page(options: Mapping[str, Any]) -> bool:
    return has_visible_page(
        options.get(OPTION, {}), options.get(ROOMS, []), options.get(HIDDEN, []),
        options.get(VISITORS, True), options.get(POWER),
    )


def wanted(entry: Any) -> bool:
    """Upload and enable the panel only while the display features are on."""
    options = entry.options
    return (
        entry_device_ui_enabled(entry)
        and mode_from_options(options, panel_available=True) == "app"
        and panel_has_page(options)
    )


def grouped(
    schema: vol.Schema, groups: Mapping[str, set[str]], errors: Mapping[str, str], *, expanded=(),
) -> vol.Schema:
    """Move secondary controls into native, initially collapsed sections."""
    fields = dict(schema.schema)
    sections: dict[vol.Required | vol.Optional, data_entry_flow.section] = {}
    for name, keys in groups.items():
        nested = {k: fields.pop(k) for k in list(fields) if k in keys}
        if not keys:
            # A description-only section has no editable fields.
            sections[vol.Optional(name)] = data_entry_flow.section(vol.Schema({}), {"collapsed": name not in expanded})
        elif nested:
            # HA uses the section default instead of initializing its children.
            # Seed the complete group, including false switches and optional values.
            initial = {}
            for field in nested:
                value = (field.description or {}).get("suggested_value")
                if value is None and field.default is not vol.UNDEFINED:
                    value = field.default()
                if value is not None:
                    initial[str(field)] = value
            marker = (
                vol.Required(name, default=initial.copy)
                if initial
                else vol.Optional(name)
            )
            sections[marker] = data_entry_flow.section(
                vol.Schema(nested), {"collapsed": name not in expanded and not errors.keys() & keys}
            )
    return vol.Schema(fields | sections)


def unpack(values: Mapping[str, Any] | None, *sections: str) -> dict[str, Any] | None:
    if values is None:
        return None
    result = dict(values)
    for name in sections:
        result.update(result.pop(name, {}))
    return result

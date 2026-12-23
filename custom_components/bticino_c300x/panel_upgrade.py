"""Apply a pending panel upgrade only on a supporting station."""

from typing import Any

from .const import (
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_PANEL_UPGRADE_PENDING,
)
from .display_mode import display_mode
from .panel_options import panel_has_page
from .panel_pages import ROOMS
from .smart_home import VISITORS


def migrate_panel_options(hass: Any, entry: Any) -> None:
    """Consume the upgrade only once the station and package both support the app.

    A display mode the user saved since the update is a choice, not the old
    default, so the marker is then consumed without moving anything.
    """
    data = dict(getattr(entry, "data", None) or {})
    if not data.pop(CONF_PANEL_UPGRADE_PENDING, False):
        return
    from .config_flow_display_mode import MODE, mode_options

    if (
        MODE in entry.options
        or not entry.options.get(CONF_DEVICE_UI_ENABLED, data.get(CONF_DEVICE_UI_ENABLED))
        or display_mode(entry) != "qml"
    ):
        hass.config_entries.async_update_entry(entry, data=data)
        return
    options = mode_options(entry, "app", {})
    options.setdefault(VISITORS, True)
    if not panel_has_page(options):
        options[ROOMS] = [{"name": "Smart Home", "entities": []}]
    data[CONF_DISPLAY_SETTING_PENDING] = True
    hass.config_entries.async_update_entry(entry, data=data, options=options)


def bring_qml_pages(hass: Any, entry: Any) -> None:
    """Give an app that 4.0.0 left without pages the display pages (QML) once."""
    from .config_flow_display_mode import _qml_pages, no_app_pages

    if display_mode(entry) != "app" or not no_app_pages(entry.options):
        return
    if pages := _qml_pages(entry):
        hass.config_entries.async_update_entry(entry, options={**entry.options, **pages})

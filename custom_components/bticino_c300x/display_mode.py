"""The monitor has a single Smart Home destination for both home shortcuts."""

from collections.abc import Mapping
from typing import Any

from .const import (
    CONF_HA_DASHBOARD_PAGE,
)


def mode_from_options(options: Mapping[str, Any], *, panel_available: bool) -> str:
    """Resolve the destination before applying the display patch."""
    mode = options.get("display_mode")
    if isinstance(mode, str) and mode in ("qml", "app", "renderer"):
        return mode
    if options.get("smart_home_favourite") is True:
        return "app"
    page = options.get(CONF_HA_DASHBOARD_PAGE)
    if isinstance(page, Mapping) and page.get("enabled") is True:
        return "renderer"
    return "app" if panel_available else "qml"


def display_mode(entry: Any) -> str:
    """Return the effective mode of the saved entry."""
    runtime = getattr(entry, "runtime_data", None)
    return mode_from_options(
        {**(getattr(entry, "data", None) or {}), **(getattr(entry, "options", None) or {})},
        panel_available=getattr(runtime, "smart_home", None) is not None,
    )

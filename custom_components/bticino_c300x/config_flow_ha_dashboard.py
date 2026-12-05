"""Page 0 of the page list: the form of the HA dashboard page.

The page is the first entry of the page list where the agent can play its
stream. Its form has a switch, off by default, and the renderer's addresses.
Saving it saves all settings, as every area of the settings does, and returns
to the page list.
"""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from .config_flow_forms import optional_suggested
from .const import (
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_HA_DASHBOARD_PAGE,
)
from .display_support import entry_display_supported
from .ha_dashboard_page import (
    ADDRESS_KEYS,
    ENABLED_KEY,
    STILL_URL_KEY,
    STREAM_URL_KEY,
    TOUCH_URL_KEY,
    normalize_ha_dashboard_page,
    valid_address,
)
from .live_cameras import (
    LIVE_CAMERAS_MAX,
    entry_live_camera_supported,
    live_camera_addresses,
)
from .schema_compat import vol

HA_DASHBOARD_STEP = "ha_dashboard_page"


def ha_dashboard_schema(values: dict[str, Any]) -> vol.Schema:
    """Return the form: the switch and the three addresses, showing ``values``."""

    fields: dict[Any, Any] = {
        vol.Required(ENABLED_KEY, default=values.get(ENABLED_KEY) is True): selector.BooleanSelector(),
    }
    for key in ADDRESS_KEYS:
        fields[optional_suggested(key, values.get(key) or None)] = selector.TextSelector()
    return vol.Schema(fields)


def ha_dashboard_input(
    dashboard_input: dict[str, Any], user_input: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return the posted page as typed and the form errors.

    Addresses that are typed must be valid; a page switched on needs the
    stream and the still address, and a place among the agent's streams.
    """

    values: dict[str, Any] = {
        ENABLED_KEY: user_input.get(ENABLED_KEY) is True,
        **{key: str(user_input.get(key) or "").strip() for key in ADDRESS_KEYS},
    }
    errors: dict[str, str] = {}
    if values[STREAM_URL_KEY] and not valid_address(STREAM_URL_KEY, values[STREAM_URL_KEY]):
        errors[STREAM_URL_KEY] = "invalid_live_camera_address"
    if values[STILL_URL_KEY] and not valid_address(STILL_URL_KEY, values[STILL_URL_KEY]):
        errors[STILL_URL_KEY] = "invalid_dashboard_still_address"
    if values[TOUCH_URL_KEY] and not valid_address(TOUCH_URL_KEY, values[TOUCH_URL_KEY]):
        errors[TOUCH_URL_KEY] = "invalid_dashboard_touch_address"
    if values[ENABLED_KEY]:
        for key in (STREAM_URL_KEY, STILL_URL_KEY):
            if not values[key]:
                errors.setdefault(key, "ha_dashboard_address_missing")
        tiles = live_camera_addresses(
            dashboard_input.get(CONF_DASHBOARD_ENTITIES, []),
            dashboard_input.get(CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES, {}),
        )
        if not errors and len(tiles) + 1 > LIVE_CAMERAS_MAX:
            errors["base"] = "too_many_live_streams"
    return values, errors


class HaDashboardPageSteps:
    """The form of Page 0, opened from the page list."""

    async def async_step_ha_dashboard_page(
        self: Any, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the HA dashboard page."""

        if not entry_display_supported(self._config_entry):
            return cast(ConfigFlowResult, self.async_abort(reason="unsupported_display"))
        feature_defaults = self._load_saved()
        if not entry_live_camera_supported(self._config_entry):
            return cast(ConfigFlowResult, await self.async_step_dashboard_page_list())
        errors: dict[str, str] = {}
        if user_input is None:
            values = normalize_ha_dashboard_page(self._dashboard_options.get(CONF_HA_DASHBOARD_PAGE))
        else:
            values, errors = ha_dashboard_input(self._dashboard_options, user_input)
            if not errors:
                self._dashboard_options[CONF_HA_DASHBOARD_PAGE] = normalize_ha_dashboard_page(values)
                return cast(ConfigFlowResult, await self._async_save_options(feature_defaults))
        return cast(ConfigFlowResult, self.async_show_form(
            step_id=HA_DASHBOARD_STEP,
            data_schema=ha_dashboard_schema(values),
            errors=errors,
        ))

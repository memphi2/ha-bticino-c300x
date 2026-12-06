"""Page 0 of the page list: the form of the HA dashboard page.

The page is the first entry of the page list where the agent can play its
stream. Its form has a switch, off by default, and the renderer's addresses.
Saving it saves all settings, as every area of the settings does, and returns
to the page list.

Where the renderer add-on is installed (ha_dashboard_renderer.py), the form
opens as its own step with the add-on's addresses filled in and a text that
says so; it is saved the same way. Otherwise it opens with the saved
addresses, to be typed.
"""

from __future__ import annotations

import logging
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from . import dashboard_pairing as pairing
from .config_flow_forms import optional_suggested
from .const import (
    CONF_AGENT_HOST,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_HA_DASHBOARD_PAGE,
    CONF_MAINTENANCE_TOKEN,
    CONF_STATION_ID,
)
from .display_support import entry_display_supported
from .entry_config import entry_config_value
from .ha_dashboard_page import (
    ADDRESS_KEYS,
    ENABLED_KEY,
    STILL_URL_KEY,
    STREAM_URL_KEY,
    TOUCH_URL_KEY,
    normalize_ha_dashboard_page,
    valid_address,
)
from .ha_dashboard_renderer import async_renderer_addon
from .live_cameras import (
    LIVE_CAMERAS_MAX,
    entry_live_camera_supported,
    live_camera_addresses,
)
from .reinstall_dashboard_touch import clear_touch_repair
from .schema_compat import vol

_LOGGER = logging.getLogger(__name__)

HA_DASHBOARD_STEP = "ha_dashboard_page"
HA_DASHBOARD_RENDERER_STEP = "ha_dashboard_page_renderer"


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

    _ha_dashboard_form: tuple[str, dict[str, str]] = (HA_DASHBOARD_STEP, {})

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
            self._ha_dashboard_form = (HA_DASHBOARD_STEP, {})
            renderer = await async_renderer_addon(
                self.hass, str(entry_config_value(self._config_entry, CONF_AGENT_HOST, "") or ""),
            )
            if renderer is not None:
                saved_touch = values.get(TOUCH_URL_KEY)
                saved_view_only = values[ENABLED_KEY] and not saved_touch
                values = {ENABLED_KEY: values[ENABLED_KEY], **renderer.addresses}
                if saved_view_only or not renderer.managed_touch:
                    # A renderer restart is not a request to switch to view-only.
                    values[TOUCH_URL_KEY] = saved_touch
                self._ha_dashboard_form = (
                    HA_DASHBOARD_RENDERER_STEP, {"addon": renderer.name, "host": renderer.host},
                )
        else:
            values, errors = ha_dashboard_input(self._dashboard_options, user_input)
            if not errors:
                if not values[ENABLED_KEY]:
                    values.pop(TOUCH_URL_KEY, None)
                elif values.get(TOUCH_URL_KEY):
                    host = str(entry_config_value(self._config_entry, CONF_AGENT_HOST, "") or "")
                    renderer = await async_renderer_addon(self.hass, host)
                    if not renderer or not renderer.managed_touch or any(
                        values.get(key) != renderer.addresses.get(key) for key in ADDRESS_KEYS
                    ):
                        errors[TOUCH_URL_KEY] = "dashboard_touch_unmanaged"
                    else:
                        target = pairing.Target(host, str(entry_config_value(
                            self._config_entry, CONF_STATION_ID, "") or ""), renderer)
                        try:
                            await pairing.configure_touch(self.hass, target, str(
                                entry_config_value(self._config_entry, CONF_MAINTENANCE_TOKEN, "") or ""
                            ), self._config_entry.runtime_data.api)
                        except pairing.InvalidStationCredential:
                            errors["base"] = "dashboard_touch_credential"
                        except pairing.RendererAssigned:
                            errors["base"] = "dashboard_touch_assigned"
                        except pairing.RendererNeedsUpdate:
                            errors["base"] = "dashboard_touch_update"
                        except Exception as err:
                            # Exception messages from Supervisor may contain submitted options.
                            _LOGGER.debug("Touch confirmation failed: %s", type(err).__name__)
                            errors["base"] = "dashboard_pair_failed"
                    if errors:
                        _LOGGER.debug("Page 0 touch was not saved: %s", next(iter(errors.values())))
                if not errors:
                    page = normalize_ha_dashboard_page(values)
                    self._dashboard_options[CONF_HA_DASHBOARD_PAGE] = page
                    result = cast(ConfigFlowResult, await self._async_save_options(feature_defaults))
                    if result.get("type") == "menu" and self._config_entry.options.get(CONF_HA_DASHBOARD_PAGE) == page:
                        clear_touch_repair(self.hass, self._config_entry)
                    return result
        step_id, placeholders = self._ha_dashboard_form
        return cast(ConfigFlowResult, self.async_show_form(
            step_id=step_id,
            data_schema=ha_dashboard_schema(values),
            errors=errors,
            description_placeholders=placeholders,
        ))

    # The form filled in from the renderer add-on is sent to its own step.
    async_step_ha_dashboard_page_renderer = async_step_ha_dashboard_page

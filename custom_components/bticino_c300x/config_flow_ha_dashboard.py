"""Configure Page 0 for standalone viewing or verified touch with the renderer app.

Both forms accept stream and still picture addresses. A saved touch address
survives discovery failures; saving an enabled page with touch requires a
fresh match to the running app and confirmation from the monitor.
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
    ha_dashboard_page_active,
    normalize_ha_dashboard_page,
    valid_address,
)
from .ha_dashboard_renderer import (
    async_foreign_renderer_name,
    async_owned_renderer,
    async_renderer_addon,
)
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
HA_DASHBOARD_FOREIGN_STEP = "ha_dashboard_page_foreign"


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
        if values[STILL_URL_KEY].startswith("https://") and (
            not values[STREAM_URL_KEY].startswith("rtsps://") or not values[TOUCH_URL_KEY]
        ):
            errors[TOUCH_URL_KEY] = "dashboard_touch_unmanaged"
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
        host = str(entry_config_value(self._config_entry, CONF_AGENT_HOST, "") or "")
        identity = str(entry_config_value(self._config_entry, CONF_STATION_ID, "") or "")
        saved = normalize_ha_dashboard_page(self._dashboard_options.get(CONF_HA_DASHBOARD_PAGE))
        assigned_only = ha_dashboard_page_active(saved) and bool(saved.get(TOUCH_URL_KEY))
        if user_input is None:
            values = saved
            self._ha_dashboard_form = (HA_DASHBOARD_STEP, {})
            renderer = await async_renderer_addon(
                self.hass, host, addresses=values, station_id=identity, assigned_only=assigned_only, suggest_upgrade=True,
            )
            if renderer is not None and not (
                saved.get(STILL_URL_KEY, "").startswith("https://")
                and not renderer.addresses.get(STILL_URL_KEY, "").startswith("https://")
            ):
                if renderer.managed_touch:
                    values[TOUCH_URL_KEY] = renderer.addresses[TOUCH_URL_KEY]
                values[STREAM_URL_KEY] = renderer.addresses[STREAM_URL_KEY]
                values[STILL_URL_KEY] = renderer.addresses[STILL_URL_KEY]
                self._ha_dashboard_form = (
                    HA_DASHBOARD_RENDERER_STEP, {"addon": renderer.name, "host": renderer.host},
                )
            elif renderer is None and not assigned_only:
                other = await async_foreign_renderer_name(self.hass, host, identity)
                if other:
                    self._ha_dashboard_form = (HA_DASHBOARD_FOREIGN_STEP, {"addon": other})
        else:
            values, errors = ha_dashboard_input(self._dashboard_options, user_input)
            if not errors:
                if not values[ENABLED_KEY]:
                    values.pop(TOUCH_URL_KEY, None)
                elif values.get(TOUCH_URL_KEY):
                    entry = self._config_entry
                    data, options, runtime = entry.data, entry.options, entry.runtime_data

                    def current() -> bool:
                        return (
                            self.hass.config_entries.async_get_entry(entry.entry_id) is entry
                            and entry.data is data and entry.options is options
                            and getattr(entry, "runtime_data", None) is runtime
                            and (
                                not assigned_only
                                or normalize_ha_dashboard_page(entry_config_value(entry, CONF_HA_DASHBOARD_PAGE)) == saved
                            )
                        )

                    renderer = await async_renderer_addon(
                        self.hass, host, addresses=values, station_id=identity, assigned_only=assigned_only,
                    )
                    if not renderer or not renderer.managed_touch or any(
                        values.get(key) != renderer.addresses.get(key) for key in ADDRESS_KEYS
                    ):
                        errors[TOUCH_URL_KEY] = "dashboard_touch_unmanaged"
                    else:
                        target = pairing.Target(host, identity, renderer, current=current)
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
                        except pairing.StationAgentNeedsUpdate:
                            errors["base"] = "dashboard_agent_update"
                        except pairing.MediaDowngrade:
                            errors["base"] = "dashboard_media_downgrade"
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
                        if assigned_only and not page.get(TOUCH_URL_KEY):
                            await self._release_renderer(host, identity)
                    return result
        step_id, placeholders = self._ha_dashboard_form
        return cast(ConfigFlowResult, self.async_show_form(
            step_id=step_id,
            data_schema=ha_dashboard_schema(values),
            errors=errors,
            description_placeholders=placeholders,
        ))

    async def _release_renderer(self: Any, host: str, identity: str) -> None:
        """Free the renderer app once the page no longer uses touch; failing leaves it paired."""
        try:
            # A stopped app is released too; it picks the change up when it starts.
            renderer = await async_owned_renderer(self.hass, identity)
            if renderer is not None:
                await pairing.release_touch(self.hass, pairing.Target(host, identity, renderer))
        except Exception as err:
            # Supervisor errors can include the entire submitted config.
            _LOGGER.debug("Could not release the renderer: %s", type(err).__name__)

    # The prefilled forms have their own translated description.
    async_step_ha_dashboard_page_foreign = async_step_ha_dashboard_page
    async_step_ha_dashboard_page_renderer = async_step_ha_dashboard_page

"""Choose one destination for the C300X display shortcuts."""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .action import ActionValidationError, parse_actions_json
from .config_flow_dashboard import dashboard_dynamic_homepage, display_controls
from .config_flow_dashboard_pages import dashboard_page_layout
from .config_flow_entry_update import async_ensure_entry_reload
from .config_flow_forms import actions_json
from .config_flow_panel import panel_offered, panel_options
from .const import (
    CONF_ACTIONS,
    CONF_ACTIONS_JSON,
    CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DASHBOARD_PAGES,
    CONF_DASHBOARD_VISITORS,
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_ENERGY_PAGE,
    CONF_HA_DASHBOARD_PAGE,
    CONF_WEATHER_ENTITY_ID,
)
from .dashboard_config import configured_actions
from .dashboard_energy import energy_views
from .dashboard_entities import DASHBOARD_STATUS_PAGE
from .display_mode import display_mode
from .display_support import entry_display_supported, entry_is_c100x
from .entry_config import entry_config_value
from .ha_dashboard_page import ENABLED_KEY, TOUCH_URL_KEY, normalize_ha_dashboard_page
from .live_camera_address import entry_live_camera_supported
from .panel_describe import _text
from .panel_details import WEATHER
from .panel_extras import POWER
from .panel_options import panel_has_page
from .panel_page_domains import PAGES
from .panel_pages import LIMIT, ROOMS
from .qml_patch import entry_dynamic_homepage
from .schema_compat import vol
from .smart_home import LISTEN, OPTION, PAGE_SIZE, VISITORS

MODE = "display_mode"


def _qml_pages(entry: Any) -> dict[str, Any]:
    """The QML pages as app pages: the status page and page-less entities as favourites, every other page as a page."""
    layout = dashboard_page_layout({
        CONF_DASHBOARD_ENTITIES: entry_config_value(entry, CONF_DASHBOARD_ENTITIES, []),
        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: entry_config_value(entry, CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES, {}),
        CONF_DASHBOARD_PAGES: entry_config_value(entry, CONF_DASHBOARD_PAGES, []),
    })
    shown: dict[str, Any] = {}
    rooms: list[dict[str, Any]] = []
    for page in layout:
        ids = list(dict.fromkeys(e for e in page["entities"] if e.partition(".")[0] in PAGES["favorites"]))
        if not ids:
            continue
        if page["name"] in (DASHBOARD_STATUS_PAGE, ""):
            # Entities without a page join the favourites: an app page needs a name.
            favourites = shown.setdefault(OPTION, {}).setdefault("favorites", [])
            favourites.extend(e for e in ids if e not in favourites)
            del favourites[PAGE_SIZE:]
            continue
        name = page["name"].strip()
        while len(_text(name).encode()) > 22:
            name = name[:-1].rstrip()
        if len(rooms) == LIMIT or not name or _text(name) == "-" or any(
            _text(room["name"]).casefold() == _text(name).casefold() for room in rooms
        ):
            # The app has fewer pages: the rest joins the last one.
            if rooms:
                last = rooms[-1]["entities"]
                last.extend(e for e in ids if e not in last)
                del last[PAGE_SIZE:]
            continue
        rooms.append({"name": name, "entities": ids[:PAGE_SIZE]})
    if rooms:
        shown[ROOMS] = rooms
    return shown


def no_app_pages(options: Any) -> bool:
    """No app page of its own yet: nothing, or only the empty page that 4.0.0 added when switching."""
    rooms = options.get(ROOMS) or []
    placeholder = len(rooms) == 1 and rooms[0].get("name") == "Smart Home" and not (
        rooms[0].get("entities") or rooms[0].get("area") or rooms[0].get("card")
    )
    return not options.get(OPTION) and (not rooms or placeholder)


def _shared_pages(entry: Any, mode: str) -> dict[str, Any]:
    """Carry shared choices out of the active layout, including wall edits."""
    options = dict(entry.options)
    current = display_mode(entry)
    if current == mode or current == "renderer":
        return options
    energy = entry_config_value(entry, CONF_ENERGY_PAGE)
    weather = entry_config_value(entry, CONF_WEATHER_ENTITY_ID)
    source = options.get(WEATHER) or ""
    if current == "qml":
        if not entry_config_value(entry, CONF_DEVICE_UI_ENABLED):
            return options
        if mode == "app" and no_app_pages(options):
            # A first switch to the app brings the QML pages along.
            options.update(_qml_pages(entry))
        if isinstance(energy, dict) and "enabled" in energy:
            options[POWER] = energy["enabled"] is True and bool(energy_views(energy.get("views")))
        if not source.startswith("sensor."):
            if weather:
                options[WEATHER] = weather
            elif CONF_WEATHER_ENTITY_ID in options or CONF_WEATHER_ENTITY_ID in entry.data:
                options.pop(WEATHER, None)
        if (visits := entry_config_value(entry, CONF_DASHBOARD_VISITORS)) is not None:
            options[VISITORS] = visits is True
    else:
        if POWER in options or isinstance(energy, dict):
            page = dict(energy) if isinstance(energy, dict) else {}
            page["enabled"] = bool(options.get(POWER))
            if page["enabled"] and not energy_views(page.get("views")):
                # A page enabled in the app needs a visible view in QML.
                page.pop("views", None)
            options[CONF_ENERGY_PAGE] = page
        if not source.startswith("sensor.") and (weather or source):
            options[CONF_WEATHER_ENTITY_ID] = source
        options[CONF_DASHBOARD_VISITORS] = options.get(VISITORS, True)
    return options


def mode_options(entry: Any, mode: str, draft: dict[str, Any]) -> dict[str, Any]:
    """Keep the other layouts, but never leave a touch binding in an inactive layout."""
    saved_options = panel_options(entry, draft) if mode == "app" and draft else _shared_pages(entry, mode)
    options = {**saved_options, MODE: mode, LISTEN: mode == "app"}
    if mode != "qml":
        options[CONF_DEVICE_UI_ENABLED] = True
    if mode == "renderer":
        page = draft.get(CONF_HA_DASHBOARD_PAGE)
        if not page or not page[ENABLED_KEY]:
            raise ValueError("Renderer setup required")
        options[CONF_HA_DASHBOARD_PAGE] = page
    elif (saved := entry_config_value(entry, CONF_HA_DASHBOARD_PAGE)) is not None:
        disabled = normalize_ha_dashboard_page(saved)
        disabled[ENABLED_KEY] = False
        disabled.pop(TOUCH_URL_KEY, None)
        options[CONF_HA_DASHBOARD_PAGE] = disabled
    return options


class DisplayModeSteps:
    """Finish renderer setup before committing a switch to that mode."""

    async def async_step_display_controls(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Edit the same controls as QML without applying its page defaults."""
        entry = self._config_entry
        if entry_is_c100x(entry) or not entry_display_supported(entry) or display_mode(entry) == "qml":
            return cast(ConfigFlowResult, await self.async_step_display())
        layout = entry_dynamic_homepage(entry)
        actions = configured_actions(entry)
        raw = actions_json(actions)
        errors = {}
        if user_input is not None:
            raw = user_input.get(CONF_ACTIONS_JSON, "")
            selected = dashboard_dynamic_homepage(user_input.get(CONF_DASHBOARD_DYNAMIC_HOMEPAGE, layout))
            try:
                allowed = parse_actions_json(raw)
            except ActionValidationError:
                errors[CONF_ACTIONS_JSON] = "invalid_action_map"
            else:
                changes: dict[str, Any] = {}
                data = dict(entry.data)
                if allowed != actions:
                    changes[CONF_ACTIONS] = allowed
                if selected != layout:
                    changes[CONF_DASHBOARD_DYNAMIC_HOMEPAGE] = selected
                    data[CONF_DISPLAY_SETTING_PENDING] = True
                if changes:
                    listeners = bool(entry.update_listeners)
                    changed = self.hass.config_entries.async_update_entry(
                        entry, data=data, options={**entry.options, **changes},
                    )
                    async_ensure_entry_reload(self.hass, entry, changed=changed, had_listeners=listeners)
                return cast(ConfigFlowResult, await self.async_step_display())
            layout = selected
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="display_controls", data_schema=vol.Schema(display_controls(raw, layout)), errors=errors,
        ))

    async def async_step_display_mode(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        entry = self._config_entry
        if entry_is_c100x(entry) or not entry_display_supported(entry):
            return cast(ConfigFlowResult, self.async_abort(reason="unsupported_display"))
        # The recommended Smart Home panel comes first.
        choices = ["app"] if panel_offered(entry) else []
        choices.append("qml")
        if entry_live_camera_supported(entry):
            choices.append("renderer")
        current = display_mode(entry)
        self._return_step = "display"
        if user_input and (mode := user_input.get(MODE)) in choices:
            if mode == "renderer":
                return cast(ConfigFlowResult, await self.async_step_ha_dashboard_page())
            if mode == "app" and not panel_has_page(draft := _shared_pages(entry, mode)):
                self._begin_panel_setup(draft)
                return cast(ConfigFlowResult, await self.async_step_panel_pages())
            result = await self._async_store_options({}, mode=mode)
            if not result.get("errors"):
                return cast(ConfigFlowResult, result)
            errors = result["errors"]
        else:
            errors = {}
        return cast(ConfigFlowResult, self.async_show_form(
            step_id=MODE, errors=errors,
            data_schema=vol.Schema({
                vol.Required(MODE, default=current if current in choices else vol.UNDEFINED):
                    SelectSelector(SelectSelectorConfig(options=choices, translation_key=MODE)),
            }),
        ))

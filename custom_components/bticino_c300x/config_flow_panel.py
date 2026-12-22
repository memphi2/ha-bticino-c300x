"""The Smart Home panel's area of the Display settings.

One form holds the pages with their tiles, the permissions, the tile
scripts and the tile import from a dashboard. Its steps edit one draft. A
form that validates saves its panel keys at once, as every other area of the
settings does; the panel keys never reload the entry, so an open panel only
shows the new layout on its next view. A form whose panel settings changed
on the station or in another dialog since it was shown is not saved.
"""

import asyncio
from copy import deepcopy
from typing import Any

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    ObjectSelector,
    ObjectSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)

from . import config_flow_panel_order as panel_order
from . import (
    panel_boards,
    panel_camera,
    panel_card_flow,
    panel_pages,
    panel_scripts,
    panel_tile_import,
    panel_tiles,
)
from .config_flow_dashboard import visitor_field
from .config_flow_panel_tiles import check, tile_editor
from .const import MISSED_ONLY
from .display_mode import display_mode
from .panel_access import ACCESS, ALARMO, EXTRA_DOMAINS, valid_shortcut
from .panel_details import WEATHER
from .panel_extras import (
    ENERGY_FIELDS,
    ENERGY_START,
    ENERGY_VIEWS,
    POWER,
    energy_settings,
)
from .panel_options import ALARM_ACTION, PANEL_KEYS, grouped, unpack
from .panel_page_selector import combined_form, flatten_pages
from .schema_compat import vol
from .smart_home import (
    ASSIST,
    DEFAULT_RETURN,
    LISTEN,
    ONLINE_MAPS,
    OPTION,
    PAGES,
    RETURN_AFTER,
    RETURN_TIMES,
    VISITORS,
    WALL_EDIT,
    _text,
    selection,
    wall_edit_enabled,
)

VISIT_FILTER = "panel_visit_filter"
BASIC_GROUPS = {
    "display": {WEATHER, RETURN_AFTER, ASSIST, ONLINE_MAPS},
    "video": {panel_camera.OPTION},
    "visitors": {VISIT_FILTER},
    "security": {ALARMO, ALARM_ACTION},
    "energy": {ENERGY_START, *ENERGY_FIELDS.values()},
}
# Sections below the pages: tile scripts and the tile import from a dashboard.
EXTRA_GROUPS = {"scripts": {panel_scripts.SCRIPTS}, "import_tiles": {"dashboard"}}


def panel_offered(config_entry: Any) -> bool:
    """The agent runs the panel and the package carries it (panel_session)."""
    runtime = getattr(config_entry, "runtime_data", None)
    return getattr(runtime, "smart_home", None) is not None


def panel_options(entry: Any, draft: dict[str, Any]) -> dict[str, Any]:
    """Overlay only the current panel draft on the latest settings."""
    merged = {
        key: value
        for key, value in entry.options.items()
        if key not in PANEL_KEYS and key != RETURN_AFTER
    }
    merged.update(
        {
            key: value
            for key, value in draft.items()
            if key in PANEL_KEYS or key == RETURN_AFTER
        }
    )
    return merged


class PanelFlow:
    _activating_panel = False
    _panel_draft: dict[str, Any] | None = None
    _layout = None
    _raw = None
    _submitted = None
    _pending_cards = None
    _tile_source = None

    def _begin_panel_setup(self, draft: dict[str, Any] | None = None) -> None:
        self._layout = self._raw = self._submitted = self._pending_cards = None
        self._activating_panel = draft is not None
        self._panel_draft = draft

    @property
    def _area_options(self):
        if self._panel_draft is None:
            self._panel_draft = dict(self._config_entry.options)
        return self._panel_draft

    def _stage(self, changes, emptied=()):
        options = self._area_options
        options.update(changes)
        for key in emptied:
            options.pop(key, None)

    def _panel_save(self):
        """Store the draft's panel keys over the entry's current options."""
        draft = self._area_options
        entry = self._config_entry
        merged = panel_options(entry, draft)
        if merged != dict(entry.options):
            self.hass.config_entries.async_update_entry(entry, options=merged)
        self._panel_draft = None

    async def _read_pages(self):
        self._layout = panel_order.DisplayOrder(
            self._area_options, await panel_order.labels(self.hass), self.hass, self._config_entry.options
        )

    async def async_step_panel_pages(self, user_input=None):
        if not panel_offered(self._config_entry):
            return self.async_abort(reason="panel_unavailable")
        if user_input is None or self._layout is None:
            await self._read_pages()
        self._added = set()
        self._raw = unpack(user_input, "display", *EXTRA_GROUPS) or {}
        if user_input is None:
            return self._show_pages({})
        if not self._layout.current(self._config_entry.options):
            return self.async_abort(reason="panel_tiles_changed")
        flatten_pages(self._raw, self._layout)
        saved = self._config_entry.options.get(panel_tiles.TILES, [])
        tiles = self._raw.get(panel_tiles.TILES, self._area_options.get(panel_tiles.TILES, []))
        if tiles != saved:
            if any(isinstance(item, dict) and panel_tiles.shows_nothing(item) for item in tiles):
                return self._show_pages({"base": "tile_blank"})
            # Tile edits and imported tiles pass the tile form's checks.
            try:
                self._raw[panel_tiles.TILES] = check(self.hass, self._config_entry, tiles)
            except (KeyError, TypeError, ValueError):
                return self._show_pages({"base": "tile_settings"})
        self._submitted = deepcopy(self._raw)
        for row in self._submitted.get("pages", []):
            row.pop("tile_edits", None)
        source = self._submitted.pop("dashboard", None)
        self._tile_source = source.removeprefix("/") if source else None
        if VISIT_FILTER in self._submitted:
            visits = self._submitted.pop(VISIT_FILTER)
            self._submitted[VISITORS] = visits != "off"
            self._submitted[MISSED_ONLY] = visits == "missed"
        if "pages" not in self._submitted:
            return await self._save_pages(self._submitted)
        try:
            added = self._layout.prepare(self.hass, self._submitted)
        except (KeyError, TypeError, ValueError):
            errors = {"pages": "panel_page_name"}
            return self._show_pages(errors)
        self._added = {row["name"] for row in added}
        self._additions = [
            row for row in added if "entities" not in row
            and self._layout.names.get(row["name"]) not in panel_pages.SPECIAL_PAGES
        ]
        return await self.async_step_panel_add()

    async def async_step_panel_add(self, user_input=None):
        order = self._layout
        if not order.current(self._config_entry.options):
            return self.async_abort(reason="panel_tiles_changed")
        errors = {}
        if user_input is not None:
            row = self._additions[0]
            key = order.names.get(row["name"], "favorites")
            candidate = {**row, "entities": user_input.get("entities", [])}
            try:
                if "layout" in user_input:
                    panel_order.set_layout(candidate, user_input["layout"])
                    panel_pages.layout({panel_pages.ROOMS: [candidate]}, editing=True)
                elif not selection({key: candidate["entities"]}):
                    raise ValueError
            except (TypeError, ValueError):
                errors["entities"] = "panel_items"
            else:
                self._additions.pop(0).update(candidate)
                user_input = None
        if self._additions:
            row = self._additions[0]
            schema = vol.Schema(order.addition(row))
            return self.async_show_form(
                step_id="panel_add",
                description_placeholders={"page": row["name"]},
                errors=errors,
                data_schema=self.add_suggested_values_to_schema(schema, user_input),
            )
        try:
            self._pending_cards = order.apply(self._submitted)
        except (KeyError, TypeError, ValueError):
            return self._show_pages({"base": "panel_selection"})
        return await self.async_step_panel_card()

    def _show_pages(self, errors, expanded=()):
        layout = self._layout
        shown = {**self._area_options, **self._raw}
        groups = {"display": BASIC_GROUPS["display"]}
        for key, fields in layout.groups.items():
            groups[key] = fields | BASIC_GROUPS.get(key, set())
        groups.update(EXTRA_GROUPS)
        dashboards = () if self._activating_panel else panel_tile_import.dashboards(self.hass)
        form = grouped(vol.Schema(_basics(shown, layout, self._raw, dashboards)), groups, errors, expanded=expanded)
        return self.async_show_form(
            step_id="panel_pages",
            data_schema=combined_form(form, layout, tile_editor(self._config_entry, layout)),
            errors={("pages" if key == ALARM_ACTION else key): value for key, value in errors.items()},
            description_placeholders=layout.titles,
        )

    async def async_step_panel_card(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                panel_card_flow.save(self._pending_cards[0], user_input)
            except (KeyError, TypeError, ValueError):
                errors["base"] = "panel_card_invalid"
            else:
                if not panel_card_flow.restyled(self._pending_cards[0], user_input):
                    self._pending_cards.pop(0)
                user_input = None
        if not self._pending_cards:
            if not self._layout.current(self._config_entry.options):
                return self.async_abort(reason="panel_tiles_changed")
            return await self._save_pages(self._submitted)
        room = self._pending_cards[0]
        zones = (
            await asyncio.to_thread(panel_boards.clock_zones)
            if room["card"] == "clock"
            else ()
        )
        return self.async_show_form(
            step_id="panel_card",
            # Braces in a translation are placeholders, so the examples come from here.
            description_placeholders={
                "page": room["name"],
                "value_example": "{sensor.x}",
                "state_example": "{{ states('sensor.x') }}",
            },
            errors=errors,
            data_schema=panel_card_flow.form(room, user_input, zones),
        )

    async def _save_pages(self, user_input):
        options = self._area_options
        shown = {**options, **options.get(OPTION, {})}
        errors = {}
        shown.pop(WEATHER, None)
        if key := user_input.get(WEATHER):
            if key.startswith("sensor."):
                state = self.hass.states.get(key)
                device_class = (
                    state.attributes.get("device_class") if state else None
                )
                if not device_class and (
                    item := er.async_get(self.hass).async_get(key)
                ):
                    device_class = (
                        item.device_class or item.original_device_class
                    )
                if device_class != "temperature":
                    errors[WEATHER] = "panel_temperature"
            elif not key.startswith("weather."):
                errors[WEATHER] = "panel_temperature"
        if "alarm" in self._layout.tabs:
            shown.pop(ALARM_ACTION, None)
        shown.update(user_input)
        if shown.get(ALARM_ACTION) and not valid_shortcut(shown[ALARM_ACTION]):
            errors["base"] = "panel_selection"
        try:
            pages = selection(shown)
            camera_settings = panel_camera.validate(
                shown.get(panel_camera.OPTION, {})
            )
            order, rooms = panel_pages.layout(shown)
            scripts = panel_scripts.validate(
                shown.get(panel_scripts.SCRIPTS, []), PAGES["favorites"], _text
            )
            tiles = panel_tiles.validate(
                shown.get(panel_tiles.TILES, []), PAGES["favorites"]
            )
        except ValueError:
            errors["base"] = "panel_selection"
        else:
            try:
                granted = panel_pages.place_access(
                    pages, rooms, shown.get(ACCESS, []), options
                )
            except ValueError:
                errors["base"] = "panel_access_slot"
            if not errors:
                listen = self._activating_panel or display_mode(self._config_entry) == "app"
                has_alarm = any(
                    key.startswith("alarm_control_panel.")
                    for key in panel_pages.explicit_entities(pages, rooms)
                )
                if shown.get(ALARM_ACTION) and not has_alarm:
                    errors[ALARM_ACTION] = "panel_alarm_required"
                hidden = [
                    key
                    for key in shown.get(panel_pages.HIDDEN, ())
                    if key in PAGES
                ]
                if (
                    listen or (hidden and pages)
                ) and not panel_pages.has_visible_page(
                    pages,
                    rooms,
                    hidden,
                    shown.get(VISITORS, True),
                    shown.get(POWER),
                ):
                    errors["base"] = "panel_selection"
                if not errors:
                    values = {
                        POWER: shown.get(POWER),
                        **(energy_settings(shown) if shown.get(POWER) else {}),
                        MISSED_ONLY: shown.get(MISSED_ONLY),
                        OPTION: pages,
                        panel_scripts.SCRIPTS: scripts,
                        panel_tiles.TILES: tiles,
                        panel_camera.OPTION: camera_settings,
                        panel_pages.ROOMS: rooms,
                        panel_pages.ORDER: order,
                        panel_pages.HIDDEN: hidden,
                        panel_pages.SPECIAL_POSITIONS: shown.get(
                            panel_pages.SPECIAL_POSITIONS, {}
                        ),
                        ACCESS: granted,
                        ALARMO: shown.get(ALARMO, False),
                        LISTEN: listen,
                        ALARM_ACTION: shown.get(ALARM_ACTION)
                        if has_alarm
                        else None,
                        WEATHER: shown.get(WEATHER),
                    }
                    if (
                        not pages
                        and not rooms
                        and not shown.get(VISITORS, True)
                        and not shown.get(POWER)
                        and (options.get(OPTION) or options.get(panel_pages.ROOMS))
                    ):
                        values = {}
                    changes = {
                        k: v
                        for k, v in values.items()
                        if v
                        or k in ENERGY_FIELDS.values()
                        or (k in options and v == options[k])
                    }
                    if WALL_EDIT in shown:
                        changes[WALL_EDIT] = wall_edit_enabled(shown)
                    if shown.get(ONLINE_MAPS):
                        changes[ONLINE_MAPS] = True
                    if not shown.get(ASSIST, True):
                        changes[ASSIST] = False
                    if not shown.get(VISITORS, True):
                        changes[VISITORS] = False
                    if RETURN_AFTER in user_input:
                        delay = user_input[RETURN_AFTER]
                        if delay == DEFAULT_RETURN:
                            self._stage({}, [RETURN_AFTER])
                        else:
                            self._stage({RETURN_AFTER: delay})
                    self._stage(changes, PANEL_KEYS - changes.keys())
                    if self._added:
                        self._raw = {}
                        await self._read_pages()
                        if self._tile_source is not None:
                            return await self.async_step_tile_import()
                        sections = self._layout.sections
                        return self._show_pages({}, [sections[n] for n in self._added if n in sections])
                    if self._activating_panel:
                        if not panel_offered(self._config_entry):
                            return self.async_abort(reason="panel_unavailable")
                        result = await self._async_store_options(self._area_options, mode="app")
                        if not result.get("errors"):
                            self._begin_panel_setup()
                            return result
                        errors = result["errors"]
                    else:
                        self._panel_save()
                        if self._tile_source is not None:
                            # The import fills the form again; it is saved with it.
                            self._raw = {}
                            await self._read_pages()
                            return await self.async_step_tile_import()
                        return await self.async_step_display()

        return self._show_pages(errors)


def _basics(shown, layout, raw, dashboards):
    return {
        vol.Optional(WALL_EDIT, default=wall_edit_enabled(shown)): bool,
        vol.Optional(ACCESS, default=shown.get(ACCESS, [])): EntitySelector(
            EntitySelectorConfig(domain=["lock", "alarm_control_panel"], multiple=True)
        ),
        **(visitor_field(VISIT_FILTER, shown.get(VISITORS, True), shown.get(MISSED_ONLY, False))
           if panel_pages.VISITOR in layout.tabs else {}),
        **dict(layout.fields_for(raw)),
        **({
            vol.Optional(ALARMO, default=shown.get(ALARMO, False)): bool,
            vol.Optional(
                ALARM_ACTION, description={"suggested_value": shown.get(ALARM_ACTION)}
            ): EntitySelector(EntitySelectorConfig(domain=list(EXTRA_DOMAINS))),
        } if "alarm" in layout.tabs else {}),
        **(panel_camera.fields(shown) if "cameras" in layout.tabs else {}),
        **(_energy_fields(shown) if panel_pages.ENERGY in layout.tabs else {}),
        vol.Optional(ASSIST, default=shown.get(ASSIST, True)): bool,
        vol.Optional(ONLINE_MAPS, default=shown.get(ONLINE_MAPS, False)): bool,
        vol.Optional(
            WEATHER, description={"suggested_value": shown.get(WEATHER)}
        ): EntitySelector(
            EntitySelectorConfig(
                filter=[
                    {"domain": "weather"},
                    {"domain": "sensor", "device_class": "temperature"},
                ]
            )
        ),
        vol.Required(
            RETURN_AFTER, default=shown.get(RETURN_AFTER, DEFAULT_RETURN)
        ): SelectSelector(
            SelectSelectorConfig(
                options=list(RETURN_TIMES), translation_key=RETURN_AFTER
            )
        ),
        vol.Optional(
            panel_scripts.SCRIPTS, default=shown.get(panel_scripts.SCRIPTS, [])
        ): _scripts_field(),
        **({
            vol.Optional("dashboard", description={"suggested_value": raw.get("dashboard")}): SelectSelector(
                SelectSelectorConfig(options=["/" + k for k in dashboards])
            ),
        } if dashboards else {}),
    }


def _scripts_field():
    return ObjectSelector(
        ObjectSelectorConfig(
            multiple=True,
            label_field="label",
            translation_key="tile_script",
            fields={
                "tile": {
                    "selector": EntitySelector(
                        EntitySelectorConfig(
                            domain=sorted(set(PAGES["favorites"]) - panel_scripts.SPECIAL)
                        )
                    ),
                    "required": True,
                },
                "label": {"selector": TextSelector(), "required": True},
                "script": {
                    "selector": EntitySelector(EntitySelectorConfig(domain="script")),
                    "required": True,
                },
            },
        )
    )


def _energy_fields(shown):
    settings = energy_settings(shown)
    fields = {
        vol.Optional(ENERGY_START, default=settings[ENERGY_START]): SelectSelector(
            SelectSelectorConfig(options=list(ENERGY_VIEWS), translation_key="power_start")
        )
    }
    for field in ENERGY_FIELDS.values():
        fields[vol.Optional(field, default=settings[field])] = BooleanSelector()
    return fields

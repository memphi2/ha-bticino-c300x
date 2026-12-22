"""The tile settings of the Smart Home form.

Each page row of the form edits the tiles on it. The settings are the same
per-entity list as the wall editor on the monitor (panel_tiles.TILES), one
entry per entity in the wall editor's form. A gesture that is new or changed
must work for the entity: services need its supported features, a tile
script needs a saved grant under Tile scripts, and Assist needs a satellite.

Tiles imported from a dashboard only fill the form's draft. They are saved
with the form and pass the same checks.
"""

from homeassistant.helpers import selector as sel

from . import (
    panel_choices,
    panel_conditions,
    panel_features,
    panel_gauge,
    panel_pages,
    panel_scripts,
    panel_tile_import,
    panel_tiles,
)
from .const import DOMAIN
from .panel_access import ALARM_MODES
from .panel_details import SYMBOLS
from .panel_render import DOMAIN_FIELDS
from .panel_voice import panel_satellite
from .schema_compat import vol
from .smart_home import PAGES

TILES = panel_tiles.TILES


def selector(domains, gestures):
    """One entry per entity with every setting the wall editor offers."""

    def choice(key, options, multiple=False):
        return sel.SelectSelector(
            sel.SelectSelectorConfig(
                options=list(options),
                translation_key="panel_" + key,
                multiple=multiple,
                sort=False,
            )
        )

    number = sel.NumberSelector(
        sel.NumberSelectorConfig(
            mode=sel.NumberSelectorMode.BOX, min=-1e12, max=1e12, step="any"
        )
    )
    fields = {
        "entity": sel.EntitySelector(sel.EntitySelectorConfig(domain=list(domains))),
        "name": sel.TextSelector(),
        "icon": sel.SelectSelector(
            sel.SelectSelectorConfig(options=sorted("mdi:" + k for k in SYMBOLS))
        ),
        "color": sel.SelectSelector(
            sel.SelectSelectorConfig(
                options=list(panel_tiles.COLORS),
                custom_value=True,
                translation_key="panel_color",
            )
        ),
        **{
            prefix + "_choices": sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=[], multiple=True, custom_value=True, sort=False
                )
            )
            for prefix in panel_choices.ROWS.values()
        },
        **{
            prefix + "_display": choice("choice_style", ("icons", "dropdown"))
            for prefix in panel_choices.ROWS.values()
        },
        "alarm_modes": choice("alarm_modes", ALARM_MODES, multiple=True),
        "segments": panel_gauge.selector(),
        "needle": sel.BooleanSelector(),
        "unit": sel.TextSelector(),
        "hours_to_show": sel.NumberSelector(
            sel.NumberSelectorConfig(min=1, max=24, step=1, mode=sel.NumberSelectorMode.BOX)
        ),
        "graph_detail": choice("graph_detail", panel_tiles.CHOICES["graph_detail"]),
        "hide_name": sel.BooleanSelector(),
        "hide_icon": sel.BooleanSelector(),
        "hide_state": sel.BooleanSelector(),
        "state_content": choice("state_content", panel_tiles.CONTENT, True),
        "forecast_type": choice("forecast_type", panel_tiles.CHOICES["forecast_type"]),
        "round_temperature": sel.BooleanSelector(),
        "time_format": choice("time_format", panel_tiles.CHOICES["time_format"]),
        "show_entity_picture": sel.BooleanSelector(),
        **{
            key: sel.SelectSelector(sel.SelectSelectorConfig(options=gestures, sort=False))
            for key in panel_tiles.GESTURES
        },
        "features": choice("features", panel_tiles.CHOICES["features"]),
        "secondary": choice("secondary", panel_tiles.CHOICES["features"][1:]),
        **dict.fromkeys(("min", "max", "graph_min", "graph_max", "above", "below"), number),
        "colors": sel.TextSelector(sel.TextSelectorConfig(multiple=True)),
        "presets": sel.TextSelector(sel.TextSelectorConfig(multiple=True)),
        "numeric_style": choice("numeric_style", panel_tiles.CHOICES["numeric_style"]),
        "features_position": choice(
            "features_position", panel_tiles.CHOICES["features_position"]
        ),
        "visibility": choice("visibility", panel_tiles.CHOICES["visibility"]),
        "visibility_attribute": choice(
            "state_content", ("state", *panel_conditions.ATTRIBUTES)
        ),
        "states": sel.TextSelector(sel.TextSelectorConfig(multiple=True)),
        "vertical": sel.BooleanSelector(),
        "width": sel.NumberSelector(
            sel.NumberSelectorConfig(min=1, max=12, step=1, mode=sel.NumberSelectorMode.BOX)
        ),
        "size": choice("size", panel_tiles.CHOICES["size"]),
        "code": sel.ObjectSelector(),
    }
    return sel.ObjectSelector(
        sel.ObjectSelectorConfig(
            multiple=True,
            label_field="entity",
            translation_key="panel_tile",
            fields={k: {"selector": v, "required": k == "entity"} for k, v in fields.items()},
        )
    )


def _gestures(item):
    opts = panel_tiles.settings({TILES: [item]})[item["entity"]]
    return {
        key: panel_tiles.gesture_value(item["entity"], opts.get(key, "default"))
        for key in panel_tiles.GESTURES
    }


def refused_gestures(hass, entry, item, before=None):
    """Gestures of a valid tile that the entity or the permissions do not allow.

    Only gestures that differ from the saved tile are checked, so a tile whose
    entity is unavailable for a moment can still be saved unchanged.
    """
    entity = item["entity"]
    saved = _gestures(before) if before else {}
    state = hass.states.get(entity)
    granted = {
        "script:" + panel_scripts.action_key(row)
        for row in entry.options.get(panel_scripts.SCRIPTS, ())
        if row["tile"] == entity
    }
    result = []
    for key, value in _gestures(item).items():
        if not value or value == saved.get(key, "default"):
            continue
        if (
            (value in panel_tiles.SERVICES and not panel_tiles.service_available(state, value))
            or (value.startswith("script:") and value not in granted)
            or (value == "assist" and panel_satellite(entry) is None)
        ):
            result.append(key)
    return result


def check(hass, entry, items):
    """Validate the submitted tiles and keep untouched entries as saved."""
    tiles = panel_tiles.validate(items, PAGES["favorites"])
    before = {item["entity"]: item for item in entry.options.get(TILES, ())}
    result = []
    for item in tiles:
        original = before.get(item["entity"])
        if original and panel_tiles.editable(original) == item:
            result.append(original)
            continue
        if refused_gestures(hass, entry, item, original):
            raise ValueError
        result.append(item)
    return result


def gesture_options(entry, order, words, shown=()):
    """Actions, page targets and the granted tile scripts, with their labels."""
    prefix = f"component.{DOMAIN}.selector.panel_gesture.options."
    satellite = panel_satellite(entry) is not None
    gestures = {
        k: words.get(prefix + k, k)
        for k in panel_tiles.GESTURE_CHOICES
        if k != "assist" or satellite
    }
    for key, row in zip(order.tabs, order.rows, strict=True):
        gestures[panel_pages.destination(key, order.saved)] = "→ " + row["name"]
    for row in entry.options.get(panel_scripts.SCRIPTS, ()):
        gestures["script:" + panel_scripts.action_key(row)] = (
            row["tile"] + " / " + row["label"]
        )
    for item in [*order.options.get(TILES, ()), *shown]:
        if not isinstance(item, dict):
            continue
        for key in panel_tiles.GESTURES:
            value = item.get(key)
            if isinstance(value, str) and value.startswith(("navigate:", "script:")):
                gestures.setdefault(value, "⚠ " + value)
    return [{"value": k, "label": v} for k, v in gestures.items()]


def tile_editor(entry, order):
    """The tile settings the page rows of the Smart Home form edit inline."""
    words = order.translations
    gestures = gesture_options(entry, order, words)
    fields = selector(PAGES["favorites"], gestures).serialize()["selector"]["object"][
        "fields"
    ]
    del fields["entity"]
    for key, field in fields.items():
        path = f"component.{DOMAIN}.selector.panel_tile.fields.{key}"
        field["label"] = words.get(path + ".name", key)
        field["helper"] = words.get(path + ".description", "")
    return {
        "fields": fields,
        "mode_attributes": {k: v[1] for k, v in panel_choices.MODES.items()},
        "commands": {
            key: [
                {
                    "label": words.get(
                        f"component.{DOMAIN}.selector.panel_command.options.{v}", v
                    ),
                    "value": v,
                }
                for v in values
            ]
            for key, (_, values) in panel_choices.COMMANDS.items()
        },
        "values": {
            item["entity"]: panel_tiles.editable(item)
            for item in order.options.get(TILES, [])
        },
        "features": {
            key: sorted(domains) for key, domains in panel_tiles.FEATURES.items()
        },
        "presets": sorted(panel_features.PRESETS),
        "content": DOMAIN_FIELDS,
        "gestures": {
            key: [
                domain
                for domain in PAGES["favorites"]
                if panel_tiles.supported_gesture(domain + ".tile", key)
            ]
            for key in panel_tiles.GESTURE_CHOICES
        },
        # A tile script is offered only on the tile it is granted for.
        "scripts": {
            "script:" + panel_scripts.action_key(row): row["tile"]
            for row in entry.options.get(panel_scripts.SCRIPTS, ())
        },
    }


class PanelTileFlow:
    """The tile import from a dashboard, opened from the Smart Home form."""

    _tile_source = None

    async def async_step_tile_import(self, user_input=None):
        if not self._layout.current(self._config_entry.options):
            return self.async_abort(reason="panel_tiles_changed")
        if user_input is not None and not user_input.get("tiles"):
            # Nothing chosen: back to the form without an import.
            return self._show_pages({})
        dashboard = panel_tile_import.dashboards(self.hass).get(self._tile_source)

        def refused(card):
            return refused_gestures(self.hass, self._config_entry, card)

        choices = (
            await panel_tile_import.choices(dashboard, refused) if dashboard else {}
        )
        if not choices:
            return self._show_pages({"base": "tile_empty"}, ["import_tiles"])
        errors = {}
        if user_input is not None:
            try:
                items = panel_tile_import.merge(
                    self._area_options.get(TILES, []),
                    choices,
                    user_input["tiles"],
                    PAGES["favorites"],
                    refused=refused,
                    disable_unsupported=user_input.get("disable_unsupported") is True,
                )
            except (KeyError, TypeError, ValueError):
                errors["base"] = "tile_import_invalid"
            else:
                # The imported tiles fill the form; they are saved with it.
                self._stage({TILES: items})
                await self._read_pages()
                return self._show_pages({})
        return self.async_show_form(
            step_id="tile_import",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Optional("tiles", default=list): panel_tile_import.selection(
                        {key: item[0] for key, item in choices.items()}
                    ),
                    vol.Optional("disable_unsupported", default=False): sel.BooleanSelector(),
                }
            ),
        )

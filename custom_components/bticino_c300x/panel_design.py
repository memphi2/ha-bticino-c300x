"""One wall editor per open panel. Only rendered choices can change the draft."""

import json
from collections.abc import Callable
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import (
    panel_boards,
    panel_canvas,
    panel_choices,
    panel_conditions,
    panel_design_validation,
    panel_entry,
    panel_features,
    panel_gauge,
    panel_pages,
    panel_scripts,
    panel_tiles,
)
from .panel_access import ALARM_MODES
from .panel_design_canvas import Canvas
from .panel_design_pages import PageControls, display_options
from .panel_design_search import EntityPicker
from .panel_details import SYMBOLS, masked
from .panel_extras import POWER
from .panel_render import DOMAIN_FIELDS
from .panel_voice import panel_satellite
from .smart_home import OPTION, PAGES, VISITORS, _text, tile, wall_edit_enabled

ROWS = 8


@lru_cache(maxsize=2)
def labels(de):
    path = Path(__file__).with_name("translations") / ("de.json" if de else "en.json")
    selectors = {
        key: value
        for key, value in json.loads(path.read_text())["selector"].items()
        if key.startswith("panel_") or key == "smart_home_return_after"
    }
    selectors["clock_zones"] = panel_boards.clock_zones()
    return selectors, selectors["panel_tabs"]["options"] | {
        "energy_flow": "Energie" if de else "Energy"
    }


class Design(Canvas, PageControls, EntityPicker):
    def __init__(self, hass, entry, de, words):
        self.hass, self.entry, self.de = hass, entry, de
        self.selectors, self.names = words
        self.rev = panel_design_validation.revision(entry)
        opts = entry.options
        self.base = {
            "pages": opts.get(OPTION, {}),
            "rooms": opts.get(panel_pages.ROOMS, []),
            "tiles": opts.get(panel_tiles.TILES, []),
        }
        self.base["order"] = panel_pages.standard_order(opts.get(panel_pages.ORDER, []))
        self.base["display"] = display_options(opts)
        self.draft = deepcopy(self.base)
        self.undo = []
        self.stack = []
        self.generation = 0
        self.offset = 0
        self.special = None
        self.page = "favorites"
        self.view = self.preview
        self.actions = {}
        self.query = ""
        self.saved = self.closed = False
        self.notice = ""

    def back(self):
        if self.view == self.suggestions_view and self.last_pick:
            self.selected.pop()
            self.last_pick = None
        if self.stack:
            self.view, self.offset = self.stack.pop()
        else:
            self.close()

    def close(self):
        if self.base != self.draft:
            if self.view != self.discard:
                self.go(self.discard)
        else:
            self.closed = True

    def new_page(self, name):
        if (
            not name
            or len(name) > 22
            or any(r["name"].casefold() == name.casefold() for r in self.draft["rooms"])
        ):
            raise ValueError
        self.draft["rooms"].append({"name": name, "entities": [], "icon": "sofa"})
        self.open_page(len(self.draft["rooms"]) - 1)

    def sample(self, key, slot):
        sample = None
        unit = getattr(
            getattr(getattr(self.hass, "config", None), "units", None),
            "temperature_unit",
            "°C",
        )
        state = self.hass.states.get(key)
        item = self.item(key)
        caption = item.get("name") or self.entity_name(key)
        icon, color, value = "house", "86dbfa", ""
        if state and not masked(state):
            try:
                panel_tiles.validate([item], PAGES["favorites"])
                style = panel_tiles.settings({panel_tiles.TILES: [item]})[key]
                wire = tile(
                    slot,
                    key,
                    state,
                    style=style,
                    de=self.de,
                    hass=self.hass,
                    temperature_unit=unit,
                ).decode()
                fields = wire.rstrip("\n").split("\t")
                if len(wire) < 1000 and panel_tiles.visible(style, state):
                    sample = wire
                icon, color = fields[5], fields[14]
                if not panel_tiles.visible(style, state):
                    value = self.t("Hidden", "Ausgeblendet")
                elif not item.get("hide_state"):
                    value = fields[4]
            except (ValueError, TypeError):
                value = self.t("Check settings", "Einstellungen prüfen")
        return caption, icon, color, value, sample

    def preview(self):
        room = self.room or {}
        self.title = self.name(self.page)
        entities = self.ids + self.extras()
        lead = int(self.clock_first)
        n = max(1, len(entities) + lead)
        layout: dict[str, Any] = {
            key: room[key] for key in ("columns", "rows", "area") if key in room
        }
        kind = room.get("card", "tiles")
        if kind in ("conditional", "entity-filter"):
            layout["content_layout"] = room.get("settings", {}).get(
                "content_layout", "entities"
            )
        # A page card previews the arrangement it is drawn in.
        grid = (
            panel_canvas.dimensions(kind, n, layout)
            if kind != "tiles"
            and kind
            in (*panel_pages.GRID_LAYOUTS, "statistic", "entity-filter", "picture-glance")
            else panel_pages.grid(layout, n)
        )
        if self.page in ("lights", "shades"):
            cols, rows = (4 if n > 4 else 2), 2
        elif self.page == "cameras" and n > 4:
            cols, rows = 2, 2
        else:
            cols, rows = grid or ((n, 1) if n <= 2 else ((n + 1) // 2, 2))
        self.offset = min(self.offset, n - 1) // (cols * rows) * (cols * rows)
        self.capacity = cols * rows
        self.grid = (cols, rows)
        self.fixed = bool(grid)
        if kind in ("clock", "date") and not entities:
            self.row(
                self.label("board", kind),
                self.t("Settings", "Einstellungen"),
                lambda: self.go(self.settings),
            )
            self.icons[0] = ("clock" if kind == "clock" else "calendar", "86dbfa")
        if lead:
            self.row(
                self.label("board", "clock"),
                self.t("Clock first", "Uhr am Anfang"),
                lambda: self.go(self.page_options),
            )
            self.icons[0] = ("clock", "86dbfa")
        for idx, key in enumerate(entities, lead):
            if not self.offset <= idx < self.offset + self.capacity:
                self.row("", "", None)
                continue
            caption, icon, color, value, sample = self.sample(key, idx - self.offset)
            if kind in panel_boards.STACKS:
                child = room.get("settings", {}).get("children", {}).get(key, "entity")
                value = self.label("child", child) + " · " + value
            if sample and kind == "tiles":
                self.samples[idx] = sample
            if idx >= len(self.ids) + lead:
                self.samples.pop(idx, None)
                value = "Auto · " + value if value else "Auto"
                self.row(caption, value, lambda k=key: self.automatic_tile(k))
            else:
                self.row(caption, value, lambda k=key: self.open_tile(k))
            self.icons[idx] = (icon, color)

    def settings(self):
        room = self.custom_page
        self.title = room["name"]
        self.field(room, "name", self.t("Name", "Name"))
        self.choice(room, "icon", self.t("Icon", "Symbol"), panel_pages.ICONS, "icons")
        self.choice(
            room,
            "card",
            self.t("Layout", "Darstellung"),
            panel_boards.KINDS,
            "board",
            "tiles",
        )
        if room.get("card", "tiles") in panel_pages.GRID_LAYOUTS:
            for k, title in (
                ("columns", self.t("Columns", "Spalten")),
                ("rows", self.t("Rows", "Zeilen")),
            ):
                self.choice(room, k, title, [None, 1, 2, 3, 4], "")
        self.row(
            self.t("Card and area", "Karte und Bereich"),
            "",
            lambda: self.go(self.page_options),
        )

    def add(self, key):
        if self.room:
            self.ids.append(key)
        else:
            self.draft["pages"].setdefault(self.page, []).append(key)
        self.open_page(self.page)
        self.offset = len(self.ids) - 1 + int(self.clock_first)
        if self.room and len(self.ids) == 1 and self.room.get("card") in (
            "picture-elements", "picture-glance", "conditional"
        ):
            self.go(self.page_options)

    def item(self, key: str) -> dict[str, Any]:
        for item in self.draft["tiles"]:
            if item["entity"] == key:
                return panel_tiles.editable(item)
        return panel_tiles.editable({"entity": key})

    def open_tile(self, key: str) -> None:
        self.key = key
        self.go(self.tile)

    def tile(self):
        self.title = self.item(self.key).get("name") or self.entity_name(self.key)
        for en, de, view in [
            ("Content", "Inhalt", self.content),
            ("Interactions", "Interaktionen", self.gestures),
            ("Features", "Funktionen", self.features),
            ("Visibility", "Sichtbarkeit", self.visibility),
            ("Layout", "Layout", self.layout),
        ]:
            self.row(self.t(en, de), "", lambda v=view: self.go(v))
        self.row(
            self.t("Remove from page", "Von Seite entfernen"),
            "",
            lambda: self.ask_remove(self.key),
        )
        self.transfer_actions()

    def ask_remove(self, key):
        if not self.can_move_out():
            self.go(self.delete_page)
            return
        self.key = key
        self.go(self.confirm_remove)

    def confirm_remove(self):
        self.title = self.item(self.key).get("name") or self.entity_name(self.key)
        self.row(self.t("Cancel", "Abbrechen"), "", self.back)
        self.row(
            self.t("Remove from this page?", "Von dieser Seite entfernen?"),
            "",
            self.remove,
        )

    def remove(self):
        self.detach(self.key)
        self.restore_unassigned()
        self.finish_section()

    def restore_unassigned(self):
        visible = panel_pages.explicit_entities(
            self.draft["pages"], self.draft["rooms"]
        )
        self.draft["tiles"] = [
            x for x in self.draft["tiles"] if x["entity"] in visible
        ] + [x for x in self.base["tiles"] if x["entity"] not in visible]

    def set_value(self, obj: dict[str, Any], key: str, value: object) -> None:
        if obj.get(key) == value:
            return
        if key == "name" and obj is self.room:
            if not isinstance(value, str):
                raise ValueError
            self.draft["tiles"] = panel_tiles.redirect_pages(
                self.draft["tiles"], {obj["name"]: value},
                visible=panel_pages.explicit_entities(self.draft["pages"], self.draft["rooms"]),
            )
        if key in ("state", "state_not") and value:
            obj.pop("state_not" if key == "state" else "state", None)
        if key == "card" and value != obj.get(key, "tiles"):
            if value in ("clock", "date") and (obj.get("entities") or obj.get("area")):
                self.notice = self.t(
                    "Remove tiles and area first", "Erst Kacheln und Bereich entfernen"
                )
                return
            if value == "map" and (
                obj.get("area")
                or any(
                    k.partition(".")[0] not in panel_boards.MAP_DOMAINS
                    for k in obj["entities"]
                )
            ):
                self.notice = self.t(
                    "Remove area or non-map tiles first",
                    "Bereich und unpassende Kacheln entfernen",
                )
                return
            if value not in panel_pages.GRID_LAYOUTS and len(obj["entities"]) > 8:
                self.notice = self.t(
                    "This card allows eight entities",
                    "Diese Karte erlaubt acht Einträge",
                )
                return
            obj.pop("settings", None)
            if value != "tiles":
                obj["settings"] = {}
            if value not in panel_pages.GRID_LAYOUTS or value in panel_boards.STACKS:
                obj.pop("rows", None)
                obj.pop("columns", None)
        if key == "visibility":
            if value not in ("state", "state_not", "numeric_state"):
                obj.pop("visibility_attribute", None)
            for k in ("states", "above", "below"):
                obj.pop(k, None)
        if key == "vertical" and value:
            obj.pop("features_position", None)
        if key in panel_choices.ROWS and value != obj.get(key):
            for field, prefix in panel_choices.ROWS.items():
                if key == "features" or key == field:
                    obj.pop(prefix + "_choices", None)
                    obj.pop(prefix + "_display", None)
            if key == "features":
                obj.pop("secondary", None)
        if key in ("features", "secondary"):
            selected = {value, obj.get("features") if key == "secondary" else None}
            if "light-color-favorites" not in selected:
                obj.pop("colors", None)
            if not selected.intersection(panel_features.PRESETS):
                obj.pop("presets", None)
            if "alarm-modes" not in selected:
                obj.pop("alarm_modes", None)
            if "trend-graph" not in selected:
                for k in ("graph_detail", "hours_to_show", "graph_min", "graph_max"):
                    obj.pop(k, None)
            if "gauge" not in selected:
                obj.pop("needle", None)
                if not self.key.startswith("sensor."):
                    obj.pop("unit", None)
            if not selected.intersection(("gauge", "bar-gauge")):
                obj.pop("min", None)
                obj.pop("max", None)
                obj.pop("segments", None)
            if "numeric-input" not in selected:
                obj.pop("numeric_style", None)
        if (
            value is None
            or value == ""
            or value == []
            or (key == "card" and value == "tiles")
        ):
            obj.pop(key, None)
        else:
            obj[key] = value
        # A condition rule names an entity but is no tile.
        if (
            "entity" in obj
            and "operator" not in obj
            and obj is not (self.room or {}).get("settings")
        ):
            obj.pop("code", None)
            items = self.draft["tiles"]
            for i, item in enumerate(items):
                if item["entity"] == self.key:
                    items[i] = obj
                    break
            else:
                items.append(obj)

    def choice(self, obj, key, title, values, group, default=None, captions=None):
        def caption(value):
            if value is None:
                return self.t("Auto", "Auto")
            if captions and value in captions:
                return captions[value]
            return self.label(group, value)

        def select(value):
            if group == "child":
                # The entity card is the default and is not stored.
                children = self.room["settings"].setdefault("children", {})
                self.set_value(children, key, None if value == "entity" else value)
                if not children:
                    del self.custom_page["settings"]["children"]
            else:
                self.set_value(obj, key, value)
            self.back()

        query = ""

        def filter_choices(text):
            nonlocal query
            query = text.casefold()
            self.offset = 0

        def choices():
            self.title = title
            if key in ("icon", "time_zone") and len(values) > ROWS:
                self.row(
                    self.t("Find icon", "Symbol suchen")
                    if key == "icon"
                    else self.t("Find city", "Stadt suchen"),
                    query,
                    filter_choices,
                    True,
                )
            if key == "color":

                def custom(raw):
                    if raw and (
                        len(raw) != 7
                        or not raw.startswith("#")
                        or any(c not in "0123456789abcdefABCDEF" for c in raw[1:])
                    ):
                        raise ValueError
                    select(raw)

                color = obj.get(key, "")
                self.row(
                    self.t("Custom (#RRGGBB)", "Eigene Farbe (#RRGGBB)"),
                    color if color.startswith("#") else "",
                    custom,
                    True,
                )
            for v in values:
                if query and v and query not in str(v).casefold():
                    continue
                if v and key == "color" and v in panel_tiles.COLORS:
                    self.icons[len(self.rows)] = ("swatch", panel_tiles.COLORS[v])
                if v and key == "icon":
                    self.icons[len(self.rows)] = (
                        SYMBOLS.get(v.removeprefix("mdi:"), v),
                        "86dbfa",
                    )
                self.row(
                    caption(v),
                    "+" if obj.get(key, default) == v else "",
                    lambda x=v: select(x),
                )

        self.row(title, caption(obj.get(key, default)), lambda: self.go(choices))

    def field(
        self,
        obj: dict[str, Any],
        key: str,
        title: str | None = None,
        convert: Callable[[str], object] = str,
    ) -> None:
        value = obj.get(key, "")
        if isinstance(value, list):
            value = ", ".join(value)

        def change(raw: str) -> None:
            val = convert(raw) if raw else None
            if (
                key == "name"
                and "entity" not in obj
                and (not isinstance(val, str) or not val or len(val) > 22)
            ):
                raise ValueError
            if key == "name" and isinstance(val, str) and obj is self.room and any(
                other is not obj and other["name"].casefold() == val.casefold()
                for other in self.draft["rooms"]
            ):
                self.notice = self.t("Page name already used", "Seitenname bereits vergeben")
                return
            self.set_value(obj, key, val)

        self.row(title or self.caption(key), value, change, True)

    def switch(self, obj: dict[str, Any], key: str) -> None:
        self.row(
            self.caption(key),
            self.t("On", "An") if obj.get(key) else self.t("Off", "Aus"),
            lambda: self.set_value(obj, key, not obj.get(key)),
        )

    def content(self):
        self.title = self.t("Content", "Inhalt")
        item = self.item(self.key)
        self.field(item, "name")
        self.choice(
            item,
            "icon",
            self.caption("icon"),
            [None, *sorted("mdi:" + k for k in SYMBOLS)],
            "",
        )
        self.choice(
            item, "color", self.caption("color"), [None, *panel_tiles.COLORS], "color"
        )
        self.switch(item, "hide_state")
        self.row(
            self.caption("state_content"),
            len(item.get("state_content", [])),
            lambda: self.go(self.attributes),
        )
        self.choice(
            item,
            "time_format",
            self.caption("time_format"),
            [None, *panel_tiles.CHOICES["time_format"]],
            "time_format",
        )
        if self.key.startswith("weather."):
            self.choice(
                item,
                "forecast_type",
                self.caption("forecast_type"),
                panel_tiles.CHOICES["forecast_type"],
                "forecast_type",
                "auto",
            )
            self.switch(item, "round_temperature")
        if self.key.startswith(("camera.", "image.")):
            self.switch(item, "show_entity_picture")
        self.row(
            self.t("Change entity", "Entität wechseln"),
            self.key,
            lambda: self.search("", replace=True),
        )

        self.switch(item, "hide_name")
        self.switch(item, "hide_icon")
        if self.key.startswith("sensor."):
            self.field(item, "unit")

    def attributes(self):
        self.title = self.caption("state_content")
        item = self.item(self.key)
        keys = list(item.get("state_content", []))

        def toggle(k):
            if k in keys:
                keys.remove(k)
            elif len(keys) < 6:
                keys.append(k)
            else:
                self.notice = self.t("Select up to six values", "Maximal sechs Werte")
                return
            self.set_value(item, "state_content", keys)

        domain = self.key.partition(".")[0]
        for key in panel_tiles.CONTENT:
            if key not in keys and DOMAIN_FIELDS.get(key, domain) != domain:
                continue
            self.row(
                self.label("state_content", key),
                "+" if key in keys else "",
                lambda k=key: toggle(k),
            )

    def gestures(self):
        self.title = self.t("Interactions", "Interaktionen")
        captions = {
            panel_pages.destination(k, self.draft["rooms"]): self.t(
                "Go to / ", "Seite / "
            )
            + self.name(k)
            for k in self.tabs()
        }
        state = self.hass.states.get(self.key)
        for token, row in panel_scripts.bindings(
            state,
            self.entry.options.get(panel_scripts.SCRIPTS, ()),
        ).items():
            captions["script:" + token] = (
                self.t("Run / ", "Ausführen / ") + row["label"]
            )
        values = [
            v
            for v in panel_tiles.GESTURE_CHOICES
            if panel_tiles.supported_gesture(self.key, v)
            and panel_tiles.service_available(state, v)
            and (v != "assist" or panel_satellite(self.entry) is not None)
        ]
        for k in panel_tiles.GESTURES:
            self.choice(
                self.item(self.key),
                k,
                self.caption(k),
                [*values, *captions],
                "gesture",
                "default",
                captions,
            )

    def alarm_modes(self) -> None:
        self.title = self.caption("alarm_modes")
        item = self.item(self.key)
        modes = list(item.get("alarm_modes", ALARM_MODES))

        def toggle(mode: str) -> None:
            if mode not in modes:
                modes.append(mode)
            elif len(modes) > 1:
                modes.remove(mode)
            else:
                self.notice = self.t(
                    "Select at least one mode", "Mindestens einen Modus auswählen"
                )
                return
            self.set_value(
                item,
                "alarm_modes",
                modes if len(modes) < len(ALARM_MODES) else None,
            )

        for mode in ALARM_MODES:
            self.row(
                self.label("alarm_modes", mode),
                "+" if mode in modes else "",
                lambda k=mode: toggle(k),
            )

    def gauge_levels(self, page: bool = False) -> None:
        self.title = self.caption("segments")
        item = self.custom_page["settings"] if page else self.item(self.key)
        labels = page or "gauge" in (item.get("features"), item.get("secondary"))
        levels = item.get("segments", [])

        def change(index: int, text: str) -> None:
            updated = levels.copy()
            if text:
                spec, _, label = text.partition("|")
                start, color = spec.strip().split(maxsplit=1)
                level = {"from": float(start), "color": color}
                if label and labels:
                    level["label"] = label
                updated[index : index + 1] = [level]
            elif index < len(updated):
                del updated[index]
            self.set_value(item, "segments", panel_gauge.segments(updated))

        for index, level in enumerate(levels):
            self.icons[len(self.rows)] = ("swatch", level["color"][1:])
            self.row(
                self.t("From · clear to delete", "Ab · leeren zum Löschen"),
                f"{level['from']} {level['color']}"
                + (" | " + level["label"] if level.get("label") else ""),
                lambda text, i=index: change(i, text),
                True,
            )
        if len(levels) < panel_gauge.MAX_LEVELS:
            self.row(
                self.t("Add · 25 #ffa600 | Warm", "Neu · 25 #ffa600 | Warm")
                if labels
                else self.t("Add · e.g. 25 #ffa600", "Neu · z. B. 25 #ffa600"),
                "",
                lambda text: change(len(levels), text),
                True,
            )

    def feature_choices(self, field: str) -> None:
        item = self.item(self.key)
        key = panel_choices.ROWS[field] + "_choices"
        self.title = self.caption(key)
        feature = item[field]
        selected = list(item.get(key, ()))

        def toggle(value: str) -> None:
            if value in selected:
                selected.remove(value)
            elif len(selected) < panel_choices.MAX_ITEMS:
                selected.append(value)
            else:
                self.notice = self.t("Maximum 16 choices", "Maximal 16 Einträge")
                return
            self.set_value(item, key, selected or None)

        values: object
        commands = feature in panel_choices.COMMANDS
        if commands:
            values = panel_choices.COMMANDS[feature][1]
        else:
            state = self.hass.states.get(self.key)
            attr = panel_choices.MODES[feature][1]
            values = state.attributes.get(attr) if state else None
        self.row(
            self.t("All available", "Alle verfügbaren"),
            "" if selected else "✓",
            lambda: self.set_value(item, key, None),
        )
        seen = set()
        for value in [
            *selected,
            *(values if isinstance(values, (list, tuple)) else ()),
        ]:
            if (
                not isinstance(value, str)
                or not value.strip()
                or not value.isprintable()
                or len(value) > 128
                or value in seen
            ):
                continue
            seen.add(value)
            self.row(
                self.label("command", value) if commands else value,
                str(selected.index(value) + 1) if value in selected else "+",
                lambda v=value: toggle(v),
            )

    def features(self):
        self.title = self.t("Features", "Funktionen")
        item = self.item(self.key)
        values = [
            k
            for k, domains in panel_tiles.FEATURES.items()
            if self.key.partition(".")[0] in domains
        ]
        self.choice(
            item,
            "features",
            self.caption("features"),
            ["auto", "none", *values],
            "features",
            "auto",
        )
        if item.get("features") in values:
            self.choice(
                item,
                "secondary",
                self.caption("secondary"),
                [
                    "none",
                    *[
                        k
                        for k in values
                        if k != item["features"]
                        and {k, item["features"]} != {"toggle", "humidifier-toggle"}
                    ],
                ],
                "features",
                "none",
            )
        features = {item.get("features", "auto"), item.get("secondary", "none")}
        for field, prefix in panel_choices.ROWS.items():
            name = item.get(field)
            if name in panel_choices.MODES or name in panel_choices.COMMANDS:
                key = prefix + "_choices"
                self.row(
                    self.caption(key),
                    str(len(item[key]))
                    if item.get(key)
                    else self.t("Default", "Standard"),
                    lambda f=field: self.go(lambda: self.feature_choices(f)),
                )
            if name in panel_choices.MODES:
                key = prefix + "_display"
                self.choice(
                    item,
                    key,
                    self.caption(key),
                    ["icons", "dropdown"],
                    "choice_style",
                    "icons",
                )
        if "alarm-modes" in features:
            modes = item.get("alarm_modes", ALARM_MODES)
            self.row(
                self.caption("alarm_modes"),
                str(len(modes)),
                lambda: self.go(self.alarm_modes),
            )
        if favorites := features.intersection(panel_features.PRESETS):
            if "timer-presets" in favorites:
                hint = "s"
            elif "temperature-presets" in favorites:
                units = getattr(getattr(self.hass, "config", None), "units", None)
                hint = getattr(units, "temperature_unit", "°C")
            elif "counter-presets" in favorites:
                hint = self.t("integers", "Ganzzahlen")
            elif "number-presets" in favorites:
                hint = self.t("decimal point", "Dezimalpunkt")
            else:
                hint = "%"

            def parse_values(text):
                values = split(text)
                for feature in favorites:
                    panel_features.preset_values(feature, values)
                return values

            self.field(
                item,
                "presets",
                f"{self.caption('presets')} (1-3, {hint})",
                convert=parse_values,
            )
        if "light-color-favorites" in features:
            self.field(item, "colors", convert=split)
        if "trend-graph" in features:
            self.field(
                item,
                "hours_to_show",
                self.caption("hours_to_show") + " (1-24)",
                convert=int,
            )
            self.choice(
                item,
                "graph_detail",
                self.caption("graph_detail"),
                panel_tiles.CHOICES["graph_detail"],
                "graph_detail",
                "hourly",
            )
            for k in ("graph_min", "graph_max"):
                self.field(item, k, convert=float)
        if "gauge" in features:
            self.switch(item, "needle")
            if not self.key.startswith("sensor."):
                self.field(item, "unit")
        if features.intersection(("gauge", "bar-gauge")):
            for k in ("min", "max"):
                self.field(item, k, convert=float)
            self.row(
                self.caption("segments"),
                str(len(item.get("segments", []))),
                lambda: self.go(self.gauge_levels),
            )
        if "numeric-input" in features:
            self.choice(
                item,
                "numeric_style",
                self.caption("numeric_style"),
                panel_tiles.CHOICES["numeric_style"],
                "numeric_style",
                "slider",
            )

    def visibility(self):
        self.title = self.t("Visibility", "Sichtbarkeit")
        item = self.item(self.key)
        self.choice(
            item,
            "visibility",
            self.title,
            panel_tiles.CHOICES["visibility"],
            "visibility",
            "always",
        )
        if item.get("visibility") in ("state", "state_not"):
            self.field(item, "states", convert=split)
        if item.get("visibility") == "numeric_state":
            for k in ("above", "below"):
                self.field(item, k, convert=float)
        if item.get("visibility") in ("state", "state_not", "numeric_state"):
            domain = self.key.partition(".")[0]
            self.choice(
                item,
                "visibility_attribute",
                self.caption("visibility_attribute"),
                [
                    "state",
                    *(
                        name
                        for name in panel_conditions.ATTRIBUTES
                        if DOMAIN_FIELDS.get(name, domain) == domain
                    ),
                ],
                "state_content",
                "state",
            )

    def layout(self):
        self.title = "Layout"
        item = self.item(self.key)
        self.switch(item, "vertical")
        for k in ("size", "features_position"):
            if k == "features_position" and item.get("vertical"):
                continue
            values = panel_tiles.CHOICES[k]
            self.choice(item, k, self.caption(k), values, k, values[0])
        self.choice(item, "width", self.caption("width"), [None, *range(1, 13)], "")

    def discard(self):
        self.title = self.t("Discard edits?", "Änderungen verwerfen?")
        self.row(self.t("Continue editing", "Weiter bearbeiten"), "", self.back)
        self.row(
            self.t("Discard", "Verwerfen"), "", lambda: setattr(self, "closed", True)
        )

    def confirm(self):
        self.title = self.t("Apply changes in HA?", "In HA speichern und anzeigen?")
        self.row(self.t("Keep editing", "Weiter bearbeiten"), "", self.back)
        self.row(self.t("Save for all users", "Für alle speichern"), "", self.save)

    @property
    def grid_offset(self):
        return self.stack[0][1] if self.stack else self.offset

    def save(self):
        if self.rev != panel_design_validation.revision(self.entry):
            self.notice = self.t(
                "Conflict. Reopen editor.", "Konflikt. Editor neu öffnen."
            )
            return
        draft = self.draft.copy()
        display = draft.pop("display")
        options = panel_design_validation.validate(
            self.entry, draft, display=(self.base["display"], display)
        )
        hidden = options.get(panel_pages.HIDDEN, ())
        if not panel_pages.has_visible_page(
            options.get(OPTION, {}),
            options.get(panel_pages.ROOMS, []),
            hidden,
            options.get(VISITORS, True),
            options.get(POWER),
        ):
            self.notice = self.t(
                "Keep at least one page", "Mindestens eine Seite behalten"
            )
            return
        if options != self.entry.options:
            self.hass.config_entries.async_update_entry(self.entry, options=options)
            self.saved = True
        self.closed = True

    def finish_section(self):
        if self.view == self.suggestions_view and self.selected:
            # Done keeps the chosen entities, as Add to page does.
            self.apply_selection("tiles")
        if self.stack:
            self.view, self.offset = self.stack[0]
            self.stack.clear()

    def render(self):
        self.hits = None
        self.offered = set()
        self.hit_filter = self.hit_action = None
        self.picker_labels = {}
        self.pickers = {}
        self.visible_pickers = {}
        self.picks = {}
        self.rows = []
        self.icons = {}
        self.samples = {}
        self.capacity = ROWS
        self.grid = None
        self.view()
        self.generation += 1
        self.offset = min(
            self.offset, max(0, len(self.rows) - 1) // self.capacity * self.capacity
        )
        self.actions = {0: self.back}
        if self.stack and self.view not in (
            self.confirm,
            self.discard,
            self.confirm_remove,
            self.delete_page,
        ):
            self.actions[1] = self.finish_section
        if self.undo:
            self.actions[2] = self.restore
        if self.base != self.draft and not self.stack:
            self.actions[3] = lambda: self.go(self.confirm)
        if self.offset:
            self.actions[4] = lambda: setattr(
                self, "offset", self.offset - self.capacity
            )
        if self.offset + self.capacity < len(self.rows):
            self.actions[5] = lambda: setattr(
                self, "offset", self.offset + self.capacity
            )
        lines = []
        for i, (title, value, fn, keyboard) in enumerate(
            self.rows[self.offset : self.offset + self.capacity], 6
        ):
            self.actions[i] = (fn, keyboard)
            idx = self.offset + i - 6
            if idx in self.pickers:
                self.visible_pickers[i] = self.pickers[idx]
                lines.append(f"DESIGN SEARCH {i}\n")
            seed = (
                str(value)
                if keyboard
                and panel_entry.printable(str(value))
                and len(str(value)) <= 96
                else ""
            )
            value = self.picker_labels.get(idx, value)
            lines.append(
                f"DESIGN {i}\t{_text(title)}\t{_text(value) if str(value) else ''}\t{seed.encode().hex()}\t{int(keyboard)}\n"
            )
        if self.rows and self.view in (
            self.suggestions_view,
            self.tile,
            self.confirm_remove,
            self.content,
            self.layout,
            self.features,
            self.visibility,
            self.gestures,
        ):
            caption, _, _, value, sample = self.sample(self.key, 0)
            lines.append(
                f"DESIGN CARD {int(self.view == self.tile)}{_text(caption)}\t{_text(value) if value else ''}\n"
            )
            if sample:
                if self.room and panel_pages.grid(
                    self.room, len(self.ids + self.extras())
                ):
                    lines.append("DESIGN FIXED\n")
                lines.append("DESIGN SAMPLE " + sample)
        if self.hits is not None:
            lines.append(f"DESIGN LIST {len(self.hits)}\n")
            if self.hits:
                lines.append(self.hit_block(0))
        if not self.stack and (
            self.grid or self.special is not None or self.view == self.alarm_settings
        ):
            lines.extend(self.toolbar())
        if self.grid:
            cols, rows = self.grid
            lines.append(f"DESIGN GRID {cols} {rows}\n")
            pinned = (([None] if self.clock_first else []) + self.ids)[
                self.offset : self.offset + self.capacity
            ]
            if pinned:
                lines.append(f"DESIGN PINNED {len(pinned)}\n")
            for j, key in enumerate(pinned):
                if key is None:
                    self.actions[42 + j] = (
                        lambda: self.custom_page["settings"].pop("clock"),
                        False,
                    )
                else:
                    self.actions[42 + j] = (lambda k=key: self.ask_remove(k), False)
            if self.fixed:
                lines.append("DESIGN FIXED\n")
        for idx, (icon, color) in self.icons.items():
            if self.offset <= idx < self.offset + self.capacity:
                j = idx - self.offset
                if idx in self.samples:
                    lines.append("DESIGN SAMPLE " + self.samples[idx])
                else:
                    lines.append(f"DESIGN ICON {j} {color} {_text(icon)}\n")
        if not self.grid and self.hits is None:
            for side in (-1, 1):
                start = self.offset + side * self.capacity
                if not 0 <= start < len(self.rows):
                    continue
                for j, (name, value, _, keyboard) in enumerate(
                    self.rows[start : start + self.capacity]
                ):
                    icon, color = self.icons.get(start + j, ("-", "86dbfa"))
                    label = self.picker_labels.get(start + j, value)
                    lines.append(
                        f"DESIGN SIDE {int(side > 0)} {j} {color} {icon} {int(keyboard)}"
                        f"\t{_text(name)}\t{_text(label) if str(label) else ''}\n"
                    )
        mask = sum(1 << n for n in self.actions if n < 22)
        header = f"DESIGN {self.generation} {mask} {self.offset // self.capacity + 1} {max(1, (len(self.rows) + self.capacity - 1) // self.capacity)}\t{_text(self.title)}\t{_text(self.notice) if self.notice else ''}\n"
        self.rows = []
        return (header + "".join(lines) + "DESIGN SHOW\n").encode()

    def restore(self):
        self.draft, self.page, self.special, self.offset = self.undo.pop()
        offset = self.offset
        self.open_page(self.special or self.page)
        self.offset = offset

    def handle(self, line):
        if (
            not wall_edit_enabled(self.entry.options)
            or self.closed
            or b"\n" in line[:-1]
            or b"\r" in line
            or len(line) > 224
            or not line.endswith(b"\n")
        ):
            raise ValueError
        token, sep, value = line[:-1].partition(b":")
        parts = token.split()
        if len(parts) not in (3, 4):
            raise ValueError
        prefix, gen, index = parts[:3]
        if prefix != b"D" or not gen.isdigit():
            raise ValueError
        if index == b"LIST":
            if sep or len(parts) != 4 or not parts[3].isdigit():
                raise ValueError
            if int(gen) != self.generation or self.hits is None:
                return b""
            return self.hit_block(int(parts[3])).encode()
        if not index.isdigit():
            raise ValueError
        if int(gen) != self.generation:
            return self.render()
        i = int(index)
        if self.hits is not None and i >= 7:
            if len(parts) != 3 or sep:
                raise ValueError
            fn, keyboard = self.hit_callback(i - 7), False
        else:
            if i not in self.actions:
                raise ValueError
            fn, keyboard = self.actions[i] if i >= 6 else (self.actions[i], False)
        if (
            len(parts) == 4
            and i in self.visible_pickers
            and parts[3].startswith(b"?")
            and sep
        ):
            return self.suggestions(i, parts[3][1:], value)
        if len(parts) == 4 and i in self.visible_pickers and parts[3].startswith(b"!"):
            fn, keyboard = self.selection(i, parts[3][1:]), False
        elif len(parts) == 4:
            if not parts[3].isdigit():
                raise ValueError
            fn = self.drag_action(i, int(parts[3]))
        if keyboard != bool(sep):
            raise ValueError
        before = deepcopy(self.draft)
        previous_page, previous_special, previous_offset = (
            self.page,
            self.special,
            self.grid_offset,
        )
        self.notice = ""
        try:
            if keyboard:
                text = value.decode()
                if self.view != self.markdown:
                    text = text.strip()
                if not panel_entry.printable(text) or len(text) > 96:
                    raise ValueError
                fn(text)
            else:
                fn()
        except (ValueError, TypeError):
            self.notice = self.t(
                "Check settings and permissions", "Einstellungen und Freigaben prüfen"
            )
        if self.closed:
            return b"DESIGN SAVED\n" if self.saved else b"DESIGN END\n"
        if self.draft != before and i != 2:
            self.undo.append((before, previous_page, previous_special, previous_offset))
            self.undo = self.undo[-16:]
        return self.render()


def split(value):
    return [v.strip() for v in value.split(",") if v.strip()]

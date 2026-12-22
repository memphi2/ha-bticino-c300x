"""Page-specific controls available to the wall editor."""

from homeassistant.helpers import area_registry as ar

from . import panel_boards, panel_camera, panel_conditions, panel_entry
from .const import MISSED_ONLY
from .panel_access import ACCESS, valid_shortcut
from .panel_design_view import EditorView
from .panel_details import WEATHER
from .panel_extras import (
    ENERGY_FIELDS,
    ENERGY_START,
    ENERGY_VIEWS,
    POWER,
    energy_settings,
)
from .panel_options import ALARM_ACTION
from .panel_pages import HIDDEN, SPECIAL_POSITIONS
from .smart_home import DEFAULT_RETURN, RETURN_AFTER, RETURN_TIMES, VISITORS


def display_options(opts):
    return {
        HIDDEN: opts.get(HIDDEN, []),
        SPECIAL_POSITIONS: opts.get(SPECIAL_POSITIONS, {}),
        ALARM_ACTION: opts.get(ALARM_ACTION),
        WEATHER: opts.get(WEATHER),
        VISITORS: opts.get(VISITORS, True),
        RETURN_AFTER: opts.get(RETURN_AFTER, DEFAULT_RETURN),
        POWER: bool(opts.get(POWER)),
        **energy_settings(opts),
        MISSED_ONLY: opts.get(MISSED_ONLY, False),
        panel_camera.OPTION: opts.get(panel_camera.OPTION, {}),
    }


def apply_display(options, original, draft):
    draft = {**draft, **energy_settings(draft)}
    for k, value in draft.items():
        if not draft.get(POWER) and k in (ENERGY_START, *ENERGY_FIELDS.values()):
            options.pop(k, None)
            continue
        if original[k] == value:
            continue
        if k == ALARM_ACTION and value is not None and not valid_shortcut(value):
            raise ValueError
        if k == panel_camera.OPTION:
            value = panel_camera.validate(value)
        if (
            value is None
            or (k in (POWER, MISSED_ONLY) and not value)
            or value == {}
            or value == []
            or (k == VISITORS and value)
            or (k == RETURN_AFTER and value == DEFAULT_RETURN)
        ):
            options.pop(k, None)
        else:
            options[k] = value


class PageControls(EditorView):
    def flag(self, obj, key, title):
        self.row(
            title,
            self.t("On", "An") if obj.get(key) else self.t("Off", "Aus"),
            lambda: obj.update({key: not obj.get(key)}),
        )

    def pick_entity(self, obj, key, title, eligible, *, select_entity=None):
        def use(value):
            if select_entity:
                select_entity(value)
                return
            if value:
                obj[key] = value
            elif key in (WEATHER, ALARM_ACTION):
                obj[key] = None
            else:
                obj.pop(key, None)

        def choose(query):
            def results():
                self.title = title

                def select(value):
                    use(value)
                    self.back()

                if not select_entity:
                    self.row(self.t("Clear", "Entfernen"), "", lambda: select(None))
                self.browse(query, eligible, select)

            self.go(results)

        label = (
            self.entity_name(obj[key]) if obj.get(key) else self.t("Search", "Suchen")
        )
        self.picker_labels[len(self.rows)] = label
        self.picker(title, "", choose, eligible, use)

    def display_options(self):
        opts = self.draft["display"]
        self.title = self.t("Display", "Anzeige")
        self.pick_entity(
            opts,
            WEATHER,
            self.t("Header", "Kopfzeile"),
            lambda s: (
                s.domain == "weather"
                or (
                    s.domain == "sensor"
                    and s.attributes.get("device_class") == "temperature"
                )
            ),
        )
        self.choice(
            opts,
            RETURN_AFTER,
            self.t("Return", "Rückkehr"),
            RETURN_TIMES,
            "return_after",
            DEFAULT_RETURN,
        )
        self.icons.update({0: ("partly", "ffc869"), 1: ("clock", "86dbfa")})

    def alarm_settings(self):
        self.title = self.name("alarm")
        alarms = self.ids or self.alarms()
        primary = alarms[0] if alarms else None

        def select_alarm(key):
            if key == primary:
                return
            others = [k for k in alarms if k != key]
            if (
                key not in alarms
                and primary
                and primary not in self.entry.options.get(ACCESS, ())
            ):
                others.pop(0)
            if len(others) >= self.limit:
                self.notice = self.t(
                    "Remove an alarm tile first", "Erst eine Alarmkachel entfernen"
                )
                return
            self.draft["pages"]["alarm"] = [key, *others]
            self.restore_unassigned()

        self.icons.update({0: ("shield", "70dfb4"), 1: ("bolt", "ffc869")})
        self.pick_entity(
            {"primary": primary},
            "primary",
            self.t("Alarm panel", "Alarmanlage"),
            lambda s: (
                s.domain == "alarm_control_panel" and not s.entity_id.endswith(".all")
            ),
            select_entity=select_alarm,
        )
        display = self.draft["display"]
        self.pick_entity(
            display,
            ALARM_ACTION,
            self.t("Action without PIN", "Zusatzaktion ohne PIN"),
            lambda s: valid_shortcut(s.entity_id),
        )
        if display[ALARM_ACTION]:
            self.icons[len(self.rows)] = ("warning", "fa927a")
            self.row(
                self.t("Remove extra action", "Zusatzaktion entfernen"),
                "",
                lambda: display.update({ALARM_ACTION: None}),
            )
        if alarms:
            self.icons[len(self.rows)] = ("grid", "86dbfa")
            self.row(
                self.t("Edit alarm tiles", "Alarmkacheln bearbeiten"),
                str(len(alarms)),
                lambda: self.go(self.preview),
            )

    def visitors(self):
        self.title = self.t("Visitors", "Besucher")
        self.icons.update({0: ("person", "dbafff")})
        self.flag(
            self.draft["display"],
            MISSED_ONLY,
            self.t("Missed visits only", "Nur verpasste Besuche"),
        )

    def energy(self):
        self.title = self.names["energy_flow"]
        display = self.draft["display"]
        names = {name: self.t(*label) for name, label in ENERGY_VIEWS.items()}
        enabled = [n for n, k in ENERGY_FIELDS.items() if display[k]]
        self.choice(
            display,
            ENERGY_START,
            self.t("Start view", "Startansicht"),
            enabled,
            "power_start",
            captions=names,
        )
        for name, field in ENERGY_FIELDS.items():

            def toggle(key=field):
                if len(enabled) == 1 and display[key]:
                    self.notice = self.t("Keep one view", "Eine Ansicht behalten")
                    return
                display[key] = not display[key]
                display.update(energy_settings(display))

            self.row(
                names[name],
                self.t("On", "An") if display[field] else self.t("Off", "Aus"),
                toggle,
            )
        self.row(
            self.t("Sources", "Quellen"),
            "Home Assistant",
            lambda: self.go(self.energy_info),
        )

    def energy_info(self):
        self.title = self.t("Home Assistant · Energy", "Home Assistant · Energie")
        self.row(
            self.t("Live power", "Aktuelle Leistung"),
            self.t("Configured power meters", "Eingerichtete Leistungssensoren"),
            self.back,
        )
        self.row(
            self.t("Today", "Heute"),
            self.t("Energy since midnight", "Energie seit Mitternacht"),
            self.back,
        )

    def cameras(self):
        self.title = self.names["cameras"]
        opts = self.draft["display"][panel_camera.OPTION]
        self.choice(
            opts,
            "mode",
            self.t("Playback", "Wiedergabe"),
            panel_camera.MODES,
            "playback",
            "auto",
        )
        self.choice(
            opts,
            "interval",
            self.t("Preview interval (s)", "Vorschauintervall (s)"),
            range(0, 121, 5),
            "",
            0,
        )
        for k, title in (
            ("primary", self.t("Camera", "Kamera")),
            ("alternate", self.t("Substream", "Zweitstream")),
        ):
            self.pick_entity(opts, k, title, lambda s: s.domain == "camera")
        self.flag(opts, "smooth", self.t("Smooth live video", "Livebild glätten"))
        self.flag(opts, "muted", self.t("Start muted", "Stumm starten"))

    def page_options(self):
        room = self.custom_page
        kind = room.get("card", "tiles")
        self.title = self.label("board", kind)
        if kind != "map":
            self.row(
                self.t("Fill from area", "Bereich ergänzen"),
                room.get("area", ""),
                lambda: self.go(self.areas),
            )
        if kind == "tiles":
            return
        opts = room.setdefault("settings", {})
        if kind == "glance":

            def toggle_part(field: str) -> None:
                if not opts.get(field, True):
                    opts.pop(field)
                elif sum(opts.get(k, True) for k in panel_boards.GLANCE_FIELDS) > 1:
                    opts[field] = False
                else:
                    self.notice = self.t(
                        "Keep one field visible", "Ein Feld muss sichtbar bleiben"
                    )

            for key, title in zip(
                panel_boards.GLANCE_FIELDS,
                (
                    self.t("Show name", "Name anzeigen"),
                    self.t("Show icon", "Symbol anzeigen"),
                    self.t("Show state", "Zustand anzeigen"),
                ),
                strict=True,
            ):
                self.row(
                    title,
                    self.t("On", "An") if opts.get(key, True) else self.t("Off", "Aus"),
                    lambda k=key: toggle_part(k),
                )
        if kind == "clock":
            self.flag(opts, "analog", "Analog")
            if opts.get("analog"):
                self.flag(opts, "hide_border", self.t("Hide border", "Rand ausblenden"))
                for key, choices in panel_boards.DIALS.items():
                    label = (
                        self.t("Ticks", "Teilstriche")
                        if key == "ticks"
                        else self.t("Clock face", "Zifferblatt")
                    )
                    self.choice(opts, key, label, choices, key, choices[0])
            else:
                self.flag(opts, "twelve", self.t("12-hour clock", "12-Stunden-Format"))
                self.flag(opts, "hide_date", self.t("Hide date", "Datum ausblenden"))
            self.flag(opts, "seconds", self.t("Show seconds", "Sekunden anzeigen"))
            self.choice(
                opts,
                "time_zone",
                self.t("Time zone", "Zeitzone"),
                (None, *self.selectors["clock_zones"]),
                "",
            )
        if kind in panel_boards.STACKS:
            if len(self.ids) < 16 or opts.get("clock"):
                self.flag(opts, "clock", self.t("Clock first", "Uhr am Anfang"))
            for key in self.ids:
                self.choice(
                    opts.get("children", {}),
                    key,
                    self.entity_name(key),
                    panel_boards.CHILDREN,
                    "child",
                    "entity",
                )
        if kind in panel_boards.STATISTICS:
            choices = panel_boards.AGGREGATES
            if kind == "statistics-graph":
                choices = panel_boards.GRAPH_VALUES
                self.flag(opts, "bars", self.t("Bar chart", "Säulendiagramm"))
            self.choice(
                opts,
                "aggregate",
                self.t("Hourly values", "Stundenwerte"),
                choices,
                "aggregate",
                choices[0],
            )
            self.choice(opts, "hours", self.t("Hours", "Stunden"), range(1, 25), "", 24)
        if kind == "markdown":
            self.row(
                self.t("Edit text", "Text bearbeiten"),
                f"{len(opts.get('content', ''))} / 1024",
                lambda: self.go(self.markdown),
            )
        if kind in ("conditional", "entity-filter"):
            if kind == "conditional":
                self.choice(opts, "entity", self.t("Entity", "Entität"), self.ids, "")
            for key, title in (
                ("state", self.t("Equals", "Entspricht")),
                ("state_not", self.t("Except", "Außer")),
                ("above", self.t("Above", "Über")),
                ("below", self.t("Below", "Unter")),
            ):
                self.field(opts, key, title)
            self.flag(
                opts,
                "match_any",
                self.t("Match any condition", "Eine Bedingung genügt"),
            )
            for i, rule in enumerate(opts.get("rules", [])):
                name = (
                    self.entity_name(rule["entity"]) if rule.get("entity") else "Filter"
                )
                self.row(
                    name,
                    (
                        self.label("state_content", rule["attribute"]) + " "
                        if rule.get("attribute")
                        else ""
                    )
                    + self.label("operator", rule["operator"])
                    + " "
                    + rule.get("value", ""),
                    lambda i=i: self.condition_editor(opts, i),
                )
            if (
                len(opts.get("rules", []))
                + sum(key in opts for key in panel_conditions.OPERATORS)
                < panel_conditions.MAX_RULES
            ):
                self.row(
                    self.t("Add condition", "Bedingung hinzufügen"),
                    "+",
                    lambda: self.condition_editor(opts, None),
                )
            self.choice(
                opts,
                "content_layout",
                self.t("Show as", "Anzeigen als"),
                panel_conditions.LAYOUTS,
                "board",
                "entities",
            )
        if kind in ("picture-elements", "picture-glance"):
            self.pick_entity(
                opts,
                "image",
                self.t("Background", "Hintergrund"),
                lambda s: s.domain == "image",
            )
            if kind == "picture-glance":
                return
            for key in self.ids:

                def place(value, k=key):
                    positions = opts.setdefault("positions", {})
                    if not value:
                        positions.pop(k, None)
                        return
                    x, y = map(float, value.split(","))
                    if not (0 <= x <= 100 and 0 <= y <= 100):
                        raise ValueError
                    positions[k] = [x, y]

                pos = opts.get("positions", {}).get(key, [])
                self.row(
                    self.entity_name(key) + " (x,y %)",
                    ",".join(map(str, pos)),
                    place,
                    True,
                )
        if kind == "area":
            for key in self.ids:
                if key.partition(".")[0] in panel_boards.AREA_DOMAINS:
                    keys = opts.get("area_controls", [])

                    def toggle(k=key, keys=keys):
                        opts["area_controls"] = (
                            [v for v in keys if v != k] if k in keys else [*keys, k]
                        )

                    self.row(self.entity_name(key), "+" if key in keys else "", toggle)
        if kind in panel_boards.HISTORY or kind in panel_boards.STACKS:
            self.choice(
                opts,
                "hours",
                self.t("Hours", "Stunden"),
                range(0 if kind == "map" else 1, 25),
                "",
                0 if kind == "map" else 6,
            )
        if kind == "map":
            self.choice(opts, "zoom", "Zoom", range(1, 20), "")
            self.flag(opts, "light", self.t("Light map", "Helle Karte"))
            self.flag(opts, "tiles", self.t("Use local map tiles", "Lokale Kartenkacheln verwenden"))
            self.field(opts, "attribution", self.t("Map credit", "Quellenangabe"))
        if kind == "gauge":
            self.flag(opts, "needle", self.t("Needle", "Zeiger"))
            self.field(opts, "unit", self.t("Unit", "Einheit"))
            self.field(opts, "color", self.t("Base color", "Grundfarbe"))
            self.row(
                self.caption("segments"),
                str(len(opts.get("segments", []))),
                lambda: self.go(lambda: self.gauge_levels(True)),
            )
            for k in ("min", "max", "green", "yellow", "red"):
                self.field(opts, k, self.label("color", k), float)

    def condition_editor(self, opts, index):
        conditional = self.custom_page["card"] == "conditional"

        def remove():
            opts["rules"].pop(index)
            if not opts["rules"]:
                del opts["rules"]
            self.back()

        def show():
            self.title = self.t("Condition", "Bedingung")
            rule = opts["rules"][index]
            if conditional:
                self.choice(rule, "entity", self.t("Entity", "Entität"), self.ids, "")
            self.choice(
                rule,
                "operator",
                self.t("Comparison", "Vergleich"),
                panel_conditions.RULE_OPERATORS,
                "operator",
            )
            self.field(rule, "value", self.t("Value", "Wert"))
            self.choice(
                rule,
                "attribute",
                self.t("Compare using", "Vergleichen mit"),
                ("state", *panel_conditions.ATTRIBUTES),
                "state_content",
                "state",
            )
            self.row(self.t("Remove condition", "Bedingung entfernen"), "", remove)

        if index is None:
            if conditional and not self.ids:
                self.notice = self.t(
                    "Add an entity first", "Erst eine Entität hinzufügen"
                )
                return
            rule = {"operator": "state", "value": ""}
            if conditional:
                rule["entity"] = opts.get("entity", self.ids[0])
            opts.setdefault("rules", []).append(rule)
            index = len(opts["rules"]) - 1
        self.go(show)

    def markdown(self):
        opts = self.custom_page["settings"]
        content = opts.get("content", "")
        self.title = f"Text · {len(content)} / 1024"

        def replace(start, end, value):
            updated = content[:start] + value + content[end:]
            if len(updated) > 1024:
                self.notice = self.t("Limit: 1024 characters", "Maximal 1024 Zeichen")
                return
            opts["content"] = updated

        pos = 0
        for line_num, line in enumerate(content.split("\n"), 1):
            for start in range(0, max(1, len(line)), 96):
                text = line[start : start + 96]
                a = pos + start
                b = a + len(text)

                def change(value, a=a, b=b):
                    replace(a, b, value)

                label = (
                    self.t("Line", "Zeile") + f" {line_num}" + (" +" if start else "")
                )
                if panel_entry.printable(text):
                    self.row(label, text, change, True)
                else:
                    self.row(
                        label,
                        text,
                        lambda: setattr(
                            self,
                            "notice",
                            self.t("Unsupported characters", "Unbekannte Zeichen"),
                        ),
                    )
            pos += len(line) + 1
        if content and len(content) < 1024:

            def append(value, separator):
                replace(len(content), len(content), separator + value)
                self.offset = (
                    sum(
                        max(1, (len(line) + 95) // 96)
                        for line in opts["content"].split("\n")
                    )
                    - 1
                )

            self.row(
                self.t("Continue line", "Zeile fortsetzen"),
                "",
                lambda v: append(v, ""),
                True,
            )
            self.row(
                self.t("New line", "Neue Zeile"), "", lambda v: append(v, "\n"), True
            )
        if "\n" in content:
            self.row(
                self.t("Delete last line", "Letzte Zeile löschen"),
                "",
                lambda: replace(content.rindex("\n"), len(content), ""),
            )

    def areas(self):
        self.title = self.t("Area", "Bereich")

        def set_area(area):
            if area:
                self.custom_page["area"] = area
            else:
                self.custom_page.pop("area", None)
            self.back()

        self.row(self.t("None", "Keiner"), "", lambda: set_area(None))
        for area in ar.async_get(self.hass).async_list_areas():
            self.row(area.name, "", lambda k=area.id: set_area(k))

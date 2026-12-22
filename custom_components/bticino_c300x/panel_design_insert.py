"""Build tile and page card drafts from the wall's two add paths."""

from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er

from . import panel_boards, panel_pages
from .panel_design_search import offered, suitable
from .panel_design_view import EditorView
from .panel_details import DEFAULTS

# Individual controls share the existing page. Page cards need their own canvas.
CONTROLS = (
    ("light", "Light", "Licht", "ffcf60"),
    ("cover", "Shades", "Beschattung", "90caff"),
    ("climate", "Thermostat", "Thermostat", "ff997d"),
    ("media_player", "Media player", "Medienplayer", "dbafff"),
    ("camera", "Camera", "Kamera", "7bd2fc"),
    ("weather", "Weather forecast", "Wettervorhersage", "ffc869"),
    ("sensor", "Sensor", "Sensor", "86dbfa"),
    ("switch", "Switch", "Schalter", "70dfb4"),
    ("alarm_control_panel", "Alarm panel", "Alarmanlage", "70dfb4"),
    ("lock", "Lock", "Schloss", "ffc869"),
    ("calendar", "Calendar", "Kalender", "90caff"),
    ("todo", "To-do list", "Aufgaben", "70dfb4"),
    ("person", "Person", "Person", "dbafff"),
    ("device_tracker", "Device tracker", "Gerätetracker", "90caff"),
    ("image", "Picture", "Bild", "7bd2fc"),
    ("fan", "Fan", "Ventilator", "86dbfa"),
    ("water_heater", "Water heater", "Warmwasser", "ff997d"),
    ("input_boolean", "Toggle", "Umschalter", "70dfb4"),
    ("binary_sensor", "Binary sensor", "Binärsensor", "86dbfa"),
    ("vacuum", "Vacuum", "Staubsauger", "70dfb4"),
    ("lawn_mower", "Lawn mower", "Mähroboter", "70dfb4"),
    ("humidifier", "Humidifier", "Luftbefeuchter", "90caff"),
    ("valve", "Valve", "Ventil", "90caff"),
    ("button", "Button", "Taste", "ffc869"),
    ("scene", "Scene", "Szene", "ffc869"),
    ("script", "Script", "Skript", "dbafff"),
    ("automation", "Automation", "Automation", "dbafff"),
    ("timer", "Timer", "Timer", "86dbfa"),
    ("timer_list", "Timer list", "Timerliste", "86dbfa"),
    ("counter", "Counter", "Zähler", "86dbfa"),
    ("number", "Number", "Zahl", "86dbfa"),
    ("select", "Selection", "Auswahl", "86dbfa"),
    ("input_number", "Number helper", "Zahlenhelfer", "86dbfa"),
    ("input_select", "Selection helper", "Auswahlhelfer", "86dbfa"),
    ("input_text", "Text helper", "Texthelfer", "86dbfa"),
    ("input_button", "Button helper", "Tastenhelfer", "ffc869"),
    ("input_datetime", "Date and time", "Datum und Uhrzeit", "86dbfa"),
)
BOARD_ICONS = {
    "entities": "checklist",
    "gauge": "chart",
    "history-graph": "chart",
    "map": "pin",
    "glance": "checklist",
    "area": "house",
    "grid": "window",
    "clock": "clock",
    "date": "calendar",
    "markdown": "text",
    "statistics-graph": "chart",
    "activity": "bell",
    "energy": "bolt",
    "distribution": "chart",
    "alert": "warning",
    "conditional": "sliders",
    "picture-elements": "image",
    "horizontal-stack": "window",
    "vertical-stack": "sliders",
    "statistic": "chart",
    "entity-filter": "checklist",
    "picture-glance": "image",
}


class InsertCards(EditorView):
    def option(self, icon, name, subtitle, action, color="86dbfa"):
        self.icons[len(self.rows)] = (icon, color)
        self.row(name, subtitle, action)

    def insert(self):
        self.title = self.name(self.page) + self.t(" · Add", " · Hinzufügen")
        self.option(
            "checklist",
            self.t("By entity", "Nach Entität"),
            self.t("Search or browse by area", "Suchen oder Bereich wählen"),
            self.start_entities,
        )
        self.option(
            "window",
            self.t("By card", "Nach Karte"),
            self.t("Choose a card type", "Kartentyp auswählen"),
            lambda: self.go(self.cards),
            "dbafff",
        )

    def start_entities(self):
        self.selected = []
        self.last_pick = None
        self.go(self.entity_groups)

    def entity_groups(self):
        self.title = self.t("By entity", "Nach Entität")
        eligible = self.eligible_entity()

        def available(state):
            return eligible(state) and state.entity_id not in self.selected

        if self.selected:
            self.option(
                "checklist",
                self.t("Review selection", "Auswahl prüfen"),
                str(len(self.selected)),
                lambda: self.go(self.suggestions_view),
            )
        registry = er.async_get(self.hass)
        groups = {}
        candidates = sorted(self.matches("", available))
        for _, _, key, _ in candidates:
            entry = registry.async_get(key)
            area_id = (
                er.async_get_effective_area_id(self.hass, entry) if entry else None
            )
            groups.setdefault(area_id, set()).add(key)

        self.picker(
            self.t("Search entities", "Entität suchen"),
            "",
            lambda q: self.find_entities(available, q),
            available,
            self.preview_choice,
        )
        self.option(
            "checklist",
            self.t("All entities", "Alle Entitäten"),
            str(len(candidates)),
            lambda: self.find_entities(available, initial=candidates),
        )
        areas = []
        for area_id, keys in groups.items():
            area = ar.async_get(self.hass).async_get_area(area_id) if area_id else None
            areas.append(
                (
                    area.name if area else self.t("Unassigned", "Nicht zugewiesen"),
                    keys,
                    area is None,
                )
            )
        for title, keys, _ in sorted(areas, key=lambda a: (a[2], a[0].casefold())):
            self.option(
                "house",
                title,
                str(len(keys)),
                lambda ids=keys: self.find_entities(
                    lambda s: s.entity_id in ids and available(s),
                    initial=[item for item in candidates if item[2] in ids],
                ),
                "70dfb4",
            )

    def find_entities(self, eligible, query="", choose=None, title=None, initial=None):
        self.query = query
        action = choose or self.preview_choice

        def results():
            self.title = title or self.t("By entity", "Nach Entität")
            self.picker(
                self.t("Search", "Suchen"), self.query, self.refine, eligible, action
            )
            self.browse(
                self.query,
                eligible,
                action,
                initial=initial if not self.query else None,
            )

        self.go(results)

    def preview_choice(self, key):
        self.selected.append(key)
        self.last_pick = key
        # Back returns to the picker without retaining an unconfirmed selection.
        self.go(self.suggestions_view)

    def suggestions_view(self):
        self.title = (
            self.t("Suggested cards", "Kartenvorschläge") + f" ({len(self.selected)})"
        )
        self.key = self.selected[-1]
        self.row(
            self.t("Add to page", "Zur Seite hinzufügen"),
            self.name(self.page),
            lambda: self.apply_selection("tiles"),
        )
        if len(self.selected) < self.limit - len(self.ids):
            self.row(self.t("Select more", "Weitere auswählen"), "", self.more_entities)
        if self.can_create_board():
            for kind in BOARD_ICONS:
                if kind in panel_boards.NO_ENTITIES or not self.fits_board(
                    kind, self.selected
                ):
                    continue
                self.row(
                    self.label("board", kind),
                    self.t("This page", "Diese Seite")
                    if self.reuse_page()
                    else self.t("New page", "Neue Seite"),
                    lambda k=kind: self.apply_selection(k),
                )
        for key in self.selected:
            self.row(
                self.entity_name(key),
                self.t("Remove", "Entfernen"),
                lambda k=key: self.unselect(k),
            )

    def unselect(self, key):
        self.last_pick = None
        self.selected.remove(key)
        self.offset = 0
        if not self.selected:
            self.back()

    def more_entities(self):
        self.last_pick = None
        while self.stack and self.view != self.entity_groups:
            self.view, self.offset = self.stack.pop()
        self.offset = 0

    def reuse_page(self):
        return (
            self.room
            and not self.ids
            and not self.room.get("area")
            and self.room.get("card", "tiles") == "tiles"
        )

    def can_create_board(self):
        return (
            self.page in ("favorites", "more")
            or self.room
            and self.room.get("card", "tiles") == "tiles"
        ) and (self.reuse_page() or len(self.draft["rooms"]) < panel_pages.LIMIT)

    def fits_board(self, kind, keys):
        return (len(keys) <= 8 or kind in panel_pages.GRID_LAYOUTS) and all(
            (state := self.hass.states.get(key)) is not None and suitable(kind, state)
            for key in keys
        )

    def apply_selection(self, kind, keys=None):
        keys = list(self.selected if keys is None else keys)
        eligible = self.eligible_entity()
        if (kind == "tiles" and len(keys) > self.limit - len(self.ids)) or any(
            (state := self.hass.states.get(k)) is None
            or not offered(self.hass, state)
            or (
                not eligible(state)
                if kind == "tiles"
                else state.domain not in self.domains or k.endswith(".all")
            )
            for k in keys
        ):
            raise ValueError
        if kind == "tiles":
            for key in keys:
                self.add(key)
            return
        if not self.can_create_board() or not self.fits_board(kind, keys):
            raise ValueError
        if not self.reuse_page():
            title = self.label("board", kind)[:22]
            names = {r["name"].casefold() for r in self.draft["rooms"]}
            name = title
            for i in range(2, panel_pages.LIMIT + 2):
                if name.casefold() not in names:
                    break
                name = f"{title[:19]} {i}"
            self.new_page(name)
        self.set_value(self.room, "card", kind)
        self.ids.extend(keys)
        self.open_page(self.page)
        if kind in ("conditional", "picture-elements", "picture-glance", "markdown"):
            self.go(self.markdown if kind == "markdown" else self.page_options)

    def pick_board(self, kind):
        if kind in panel_boards.NO_ENTITIES:
            self.apply_selection(kind, [])
            return

        def eligible(state):
            return (
                state.domain in self.domains
                and not state.entity_id.endswith(".all")
                and suitable(kind, state)
            )

        self.find_entities(
            eligible,
            choose=lambda k: self.apply_selection(kind, [k]),
            title=self.label("board", kind),
        )

    def shortcut(self):
        def choose(key):
            self.add(key)
            self.key = key
            self.go(self.gestures)

        self.find_entities(
            self.eligible_entity(),
            choose=choose,
            title=self.t("Shortcut", "Kurzbefehl"),
        )

    def heading(self):
        def create(text):
            if not text.strip():
                raise ValueError
            self.apply_selection("markdown", [])
            self.custom_page["settings"]["content"] = "# " + text.strip()
            self.open_page(self.page)

        def prompt():
            self.title = self.t("Heading", "Überschrift")
            self.row("Text", "", create, True)

        self.go(prompt)

    def cards(self):
        self.title = self.t("By card", "Nach Karte")
        domains = self.domains
        if self.page in ("favorites", "more") or self.room:
            self.option(
                "window",
                self.t("Tile", "Kachel"),
                self.name(self.page),
                lambda: self.search(""),
            )
        # Offer only domains that have an entity to choose.
        available = {
            key.partition(".")[0]
            for _, _, key, _ in self.matches("", self.eligible_entity())
        } & set(domains)
        for domain, en, de, color in CONTROLS:
            if domain in available:
                available.remove(domain)
                self.option(
                    "partly" if domain == "weather" else DEFAULTS[domain],
                    self.t(en, de),
                    "",
                    lambda d=domain: self.search("", d),
                    color,
                )
        for domain in sorted(available):
            self.option(
                DEFAULTS.get(domain, "window"),
                domain.replace("_", " ").capitalize(),
                "",
                lambda d=domain: self.search("", d),
            )
        if not self.room or self.room.get("card", "tiles") == "tiles":
            self.option(
                "bolt",
                self.t("Shortcut", "Kurzbefehl"),
                self.t("Entity and action", "Entität und Aktion"),
                self.shortcut,
            )
        if self.can_create_board():
            self.option(
                "text", self.t("Heading", "Überschrift"), "Markdown", self.heading
            )
            caption = (
                self.t("Use this page", "Auf dieser Seite")
                if self.reuse_page()
                else self.t("New page", "Neue Seite")
            )
            for kind, icon in BOARD_ICONS.items():
                self.option(
                    icon,
                    self.label("board", kind),
                    caption,
                    lambda k=kind: self.pick_board(k),
                    "70dfb4",
                )

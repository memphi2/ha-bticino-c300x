"""Page tabs and direct manipulation for the wall dashboard."""

from homeassistant.helpers import area_registry as ar

from . import panel_boards, panel_pages
from .panel_design_insert import InsertCards
from .panel_design_search import suitable
from .panel_extras import POWER
from .panel_options import ALARM_FAV
from .smart_home import PAGE_SIZE, PAGES, VISITORS, _text

FIRST_TAB = 27
OVERFLOW = FIRST_TAB + panel_pages.VISITOR + 1


class Canvas(InsertCards):
    @property
    def page_index(self):
        if self.special is not None:
            return self.special
        if isinstance(self.page, int):
            return len(PAGES) + self.page
        return list(PAGES).index(self.page)

    def choose_page(self):
        self.title = self.t("Choose a page", "Seite wählen")
        for key in self.tabs():
            self.row(self.name(key), "", lambda k=key: self.open_page(k))

    def start(self, index, offset=0, previous=None):
        if previous is not None:
            for i, room in enumerate(self.draft["rooms"]):
                if room["name"].strip() == previous["name"]:
                    index = len(PAGES) + i
                    break
            else:
                self.notice = self.t("Page changed", "Seite geändert")
                self.view = self.choose_page
                return self.render()
        key = (
            index
            if index in panel_pages.SPECIAL_PAGES
            else list(PAGES)[index]
            if index < len(PAGES)
            else index - len(PAGES)
        )
        self.open_page(key)
        if key not in self.tabs():
            self.special = None
            self.view = self.choose_page
        elif self.special is None:
            self.offset = offset
        return self.render()

    def open_page(self, key):
        self.stack.clear()
        self.offset = 0
        self.special = key if key in panel_pages.SPECIAL_PAGES else None
        self.page = "favorites" if self.special else key
        self.view = {
            "alarm": self.alarm_settings,
            panel_pages.ENERGY: self.energy,
            panel_pages.VISITOR: self.visitors,
        }.get(key, self.preview)

    def name(self, key):
        if key == panel_pages.VISITOR:
            return self.t("Visitors", "Besucher")
        if key == panel_pages.ENERGY:
            return self.names["energy_flow"]
        if key == "more":
            return self.t("More", "Mehr")
        return (
            self.draft["rooms"][key]["name"]
            if isinstance(key, int)
            else self.names[key]
        )

    def alarms(self):
        pages = self.draft["pages"]
        if pages.get("alarm"):
            return []
        return panel_pages.automatic_alarms(
            (k for name in PAGES for k in pages.get(name, ())), self.draft["rooms"]
        )

    def extras(self):
        if self.page == "alarm":
            return self.alarms()
        if self.room and self.room.get("area"):
            return panel_pages.automatic(
                self.hass, self.room["area"], self.ids, self.limit
            )
        return []

    def pin(self, key):
        if self.page == "alarm":
            self.draft["pages"]["alarm"] = self.alarms()
        else:
            self.ids.append(key)
        self.back()
        self.open_tile(key)

    def automatic_tile(self, key):
        def choose():
            self.title = self.entity_name(key)
            self.row(
                self.t("Pin and edit", "Fixieren und bearbeiten"),
                key,
                lambda: self.pin(key),
            )
            self.row(self.t("Keep automatic", "Automatisch lassen"), "", self.back)

        self.go(choose)

    def tabs(self):
        order = self.draft["order"]
        display = self.draft["display"]
        tabs = [
            k
            for k in order
            if k not in display[panel_pages.HIDDEN]
            and (
                self.draft["pages"].get(k)
                or (self.special is None and k == self.page)
                or (k == "alarm" and self.alarms())
            )
        ]
        previous = -1
        rooms = self.draft["rooms"]
        for i in sorted(
            range(len(rooms)),
            key=lambda i: rooms[i].get("position", panel_pages.PAGE_COUNT),
        ):
            previous = min(
                len(tabs),
                max(previous + 1, rooms[i].get("position", panel_pages.PAGE_COUNT) - 1),
            )
            tabs.insert(previous, i)
        return panel_pages.with_special(tabs, display)

    def available_pages(self):
        tabs = self.tabs()
        return [
            k
            for k in (
                "favorites",
                *panel_pages.DEFAULT_TABS,
                *(["more"] if self.draft["pages"].get("more") else []),
                panel_pages.ENERGY,
                panel_pages.VISITOR,
            )
            if k not in tabs
        ]

    def activate_page(self, key):
        display = self.draft["display"]
        hidden = display[panel_pages.HIDDEN]
        name = panel_pages.SPECIAL_PAGES.get(key, key)
        if name in hidden:
            hidden.remove(name)
        if key == panel_pages.VISITOR:
            display[VISITORS] = True
        elif key == panel_pages.ENERGY:
            display[POWER] = True
        self.open_page(key)

    def drag_action(self, source, target):
        if source == target or source < 6 or (not self.grid and source < FIRST_TAB):
            raise ValueError
        if source > OVERFLOW or target > OVERFLOW:
            raise ValueError
        if source >= FIRST_TAB and target == OVERFLOW and len(self.tabs()) > 8:
            return lambda: self.go(lambda: self.arrange_page(source - FIRST_TAB))
        if target not in self.actions or target < 4:
            raise ValueError
        if source >= FIRST_TAB and target >= FIRST_TAB:
            return lambda: self.arrange(source - FIRST_TAB, target - FIRST_TAB)
        if source >= 22 or 22 <= target < FIRST_TAB:
            raise ValueError
        if target >= FIRST_TAB and self.tabs()[target - FIRST_TAB] == self.page:
            raise ValueError
        return lambda: self.drop(source - 6, target)

    def arrange(self, source, target):
        tabs = self.tabs()
        tabs.insert(target, tabs.pop(source))
        self.store_order(tabs)

    def store_order(self, tabs):
        self.draft["order"] = panel_pages.store_order(
            tabs, self.draft["display"], self.draft["order"], self.draft["rooms"]
        )

    def can_move_out(self):
        return (
            not self.room
            or len(self.ids) > 1
            or self.room.get("area")
            or self.room.get("card", "tiles") in ("tiles", *panel_boards.NO_ENTITIES)
        )

    def accepts(self, destination, key):
        if destination in panel_pages.SPECIAL_PAGES:
            return False
        previous = self.page
        try:
            self.page = destination
            return (
                self.can_add
                and (
                    not self.room
                    or (state := self.hass.states.get(key)) is not None
                    and suitable(self.room.get("card"), state)
                )
                and key.partition(".")[0] in self.domains
                and key not in self.ids
            )
        finally:
            self.page = previous

    def transfer(self, key, destination, *, copy=False):
        if not copy and not self.can_move_out():
            self.notice = self.t(
                "Last entity · copy it instead", "Letzte Entität · Kopieren möglich"
            )
            return
        if not self.accepts(destination, key):
            self.notice = self.t(
                "Tile not allowed or page full", "Kachel unpassend oder Seite voll"
            )
            return
        if not copy:
            self.detach(key)
        self.open_page(destination)
        self.add(key)

    def transfer_actions(self):
        targets = [
            k for k in self.tabs() if k != self.page and self.accepts(k, self.key)
        ]
        if not targets:
            return

        def choose(copy):
            self.title = (
                self.t("Copy to page", "Auf Seite kopieren")
                if copy
                else self.t("Move to page", "Auf Seite verschieben")
            )
            for key in targets:
                self.row(
                    self.name(key),
                    "",
                    lambda k=key: self.transfer(self.key, k, copy=copy),
                )

        if self.can_move_out():
            self.row(
                self.t("Move to page", "Auf Seite verschieben"),
                "",
                lambda: self.go(lambda: choose(False)),
            )
        self.row(
            self.t("Copy to page", "Auf Seite kopieren"),
            "",
            lambda: self.go(lambda: choose(True)),
        )

    def arrange_page(self, source):
        tabs = self.tabs()
        self.title = self.t("Move page to position", "Seite verschieben auf Position")

        def move(target):
            self.arrange(source, target)
            self.back()

        for i, key in enumerate(tabs):
            self.row(
                f"{i + 1} · {self.name(key)}",
                "+" if i == source else "",
                lambda target=i: move(target),
            )

    def drop(self, index, target):
        # A leading clock keeps its place; entities move around it.
        lead = int(self.clock_first)
        source = self.offset + index - lead
        if source < 0 or (6 <= target < 22 and self.offset + target - 6 < lead):
            return
        if (
            source >= len(self.ids)
            or (6 <= target < 22 and self.offset + target - 6 - lead >= len(self.ids))
            or (target == 5 and self.offset + self.capacity >= len(self.ids) + lead)
        ):
            self.notice = self.t(
                "Pin automatic tiles first", "Automatische Kacheln erst fixieren"
            )
            return
        if target >= FIRST_TAB:
            self.transfer(self.ids[source], self.tabs()[target - FIRST_TAB])
            return
        if target in (4, 5):
            self.offset += self.capacity if target == 5 else -self.capacity
            dest = max(
                0,
                (self.offset if target == 5 else self.offset + self.capacity - 1)
                - lead,
            )
        else:
            dest = self.offset + target - 6 - lead
        self.ids.insert(dest, self.ids.pop(source))

    def toolbar(self):
        actions = (
            {}
            if self.special is not None
            else {26: lambda: self.go(self.display_options)}
        )
        if self.room:
            actions[24] = lambda: self.go(self.settings)
        elif self.page == "cameras":
            actions[24] = lambda: self.go(self.cameras)
        actions[23] = lambda: self.go(self.delete_page)
        if self.special is None and self.can_add and (self.page != "alarm" or self.ids):
            actions[25] = lambda: self.go(self.insert)
        if len(self.draft["rooms"]) < panel_pages.LIMIT or self.available_pages():
            actions[22] = lambda: self.go(self.create)
        tabs = self.tabs()
        lines = [
            f"DESIGN BAR {tabs.index(self.special or self.page)} {sum(1 << (i - 22) for i in actions)}\n"
        ]
        for i, key in enumerate(tabs):
            actions[FIRST_TAB + i] = lambda k=key: self.open_page(k)
            lines.append(f"DESIGN TAB {i}\t{_text(self.name(key))}\n")
        self.actions.update((i, (fn, False)) for i, fn in actions.items())
        return lines

    def create(self):
        self.title = self.t("New page", "Neue Seite")
        if len(self.draft["rooms"]) < panel_pages.LIMIT:
            self.row(self.t("Custom page", "Eigene Seite"), "", self.new_page, True)
            self.row(
                self.t("Room page", "Raumseite"),
                self.t("Choose area", "Bereich wählen"),
                lambda: self.go(self.room_picker),
            )
            self.icons.update({0: ("grid", "86dbfa"), 1: ("sofa", "b6adff")})
            self.page_card_link()
        icons = {
            "favorites": ("star", "ffc869"),
            "more": ("more", "86dbfa"),
            "lights": ("bulb", "ffcf60"),
            "alarm": ("shield", "70dfb4"),
            "climate": ("temp", "ff997d"),
            "shades": ("shades", "90caff"),
            "cameras": ("camera", "7bd2fc"),
            panel_pages.ENERGY: ("bolt", "abd778"),
            panel_pages.VISITOR: ("person", "dbafff"),
        }
        for key in self.available_pages():
            self.icons[len(self.rows)] = icons[key]
            restore = key in self.draft["pages"]
            label = (
                self.t("Restore tiles", "Kacheln wiederherstellen")
                if restore
                else self.t("Built-in page", "Standardseite")
            )
            if key == panel_pages.ENERGY:
                label = self.t("Home Assistant dashboard", "Home Assistant Dashboard")
            self.row(self.name(key), label, lambda k=key: self.activate_page(k))

    def room_picker(self):
        self.title = self.t("Choose area", "Bereich wählen")
        areas = sorted(
            ar.async_get(self.hass).async_list_areas(), key=lambda a: a.name.casefold()
        )
        if not areas:
            self.row(self.t("No areas in HA", "Keine Bereiche in HA"), "", self.back)
        for area in areas:
            self.row(area.name, "", lambda a=area: self.add_area(a))

    def add_area(self, area):
        self.add_named_page(area.name.strip() or self.t("Room", "Raum"))
        self.room["area"] = area.id

    def add_named_page(self, label):
        name = label[:22]
        names = {_text(r["name"]).casefold() for r in self.draft["rooms"]}
        base = name
        n = 1
        while _text(name).casefold() in names:
            n += 1
            name = f"{base[:19]} {n}"
        self.new_page(name)

    def page_card_link(self):
        self.icons[len(self.rows)] = ("image", "ffc869")
        self.row(
            self.t("New page card", "Neue Seitenkarte"),
            self.t("Choose layout", "Darstellung wählen"),
            lambda: self.go(self.page_cards),
        )

    def page_cards(self):
        self.title = self.t("New page card", "Neue Seitenkarte")
        icons = {
            "map": "pin", "gauge": "sliders", "history-graph": "chart",
            "statistics-graph": "chart", "statistic": "chart", "entity-filter": "checklist", "picture-glance": "image", "distribution": "signal", "area": "house",
            "entities": "checklist", "glance": "more", "clock": "clock", "date": "calendar",
            "picture-elements": "image", "energy": "bolt", "alert": "warning",
            "markdown": "text", "activity": "activity", "conditional": "toggle",
        }
        for kind in panel_boards.KINDS:
            self.icons[len(self.rows)] = (icons.get(kind, "window"), "86dbfa")
            self.row(self.label("board", kind), "", lambda k=kind: self.add_page_card(k))

    def add_page_card(self, kind):
        self.add_named_page(self.label("board", kind))
        self.set_value(self.room, "card", kind)
        if kind == "markdown":
            self.go(self.markdown)
        elif kind not in panel_boards.NO_ENTITIES:
            self.search("")

    def delete_page(self):
        self.title = (
            self.t("Remove page?", "Seite entfernen?")
            + " "
            + self.name(self.special or self.page)
        )
        self.row(self.t("Cancel", "Abbrechen"), "", self.back)
        self.row(self.t("Remove page", "Seite entfernen"), "", self.delete)

    def delete(self):
        tabs = self.tabs()
        current = self.special or self.page
        if current == "alarm" and self.entry.options.get(ALARM_FAV):
            self.notice = self.t(
                "Disable alarm shortcut in HA first",
                "Alarmfavorit zuerst in HA deaktivieren",
            )
            return
        if len(tabs) == 1:
            self.notice = self.t(
                "Keep at least one page", "Mindestens eine Seite behalten"
            )
            return
        pos = tabs.index(current)
        display = self.draft["display"]
        if self.room:
            self.draft["rooms"].pop(self.page)
            self.restore_unassigned()
        elif current in panel_pages.SPECIAL_PAGES:
            display[VISITORS if current == panel_pages.VISITOR else POWER] = False
        else:
            display[panel_pages.HIDDEN].append(current)
        remaining = [k for k in tabs if k != current]
        if self.special is None and isinstance(current, int):
            remaining = [
                k - 1 if isinstance(k, int) and current < k < panel_pages.LIMIT else k
                for k in remaining
            ]
        self.store_order(remaining)
        self.open_page(remaining[min(pos, len(remaining) - 1)])

    @property
    def limit(self):
        return panel_pages.entity_limit(self.room) if self.room else PAGE_SIZE

    @property
    def clock_first(self):
        return bool(
            self.room
            and self.room.get("card") in panel_boards.STACKS
            and self.room.get("settings", {}).get("clock")
        )

    @property
    def can_add(self):
        if self.room and self.room.get("card") in ("clock", "date"):
            return False
        return len(self.ids) < self.limit and not (
            self.page == "alarm" and self.alarms()
        )

    @property
    def domains(self):
        if self.room and self.room.get("card") == "map":
            return panel_boards.MAP_DOMAINS
        return PAGES["favorites" if self.room else self.page]

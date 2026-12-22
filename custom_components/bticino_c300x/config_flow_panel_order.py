"""One display order for standard pages, rooms and dedicated views."""

from copy import deepcopy

from homeassistant.helpers import area_registry, translation
from homeassistant.helpers.selector import (
    AreaSelector,
    AreaSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
)

from . import panel_boards, panel_card_flow, panel_tiles
from . import panel_pages as pages
from .const import DOMAIN
from .panel_extras import POWER
from .panel_options import PANEL_OPTION_KEYS
from .schema_compat import vol
from .smart_home import OPTION, PAGES, VISITORS, _text, slots


def visible_tabs(options):
    tabs, _, rooms = pages.navigation(options, slots(options.get(OPTION, {})))
    keys = list(PAGES)
    return pages.with_special(
        [keys[i] if i < len(keys) else i - len(keys) for i in tabs], options
    ), rooms.values()


async def labels(hass):
    language = getattr(getattr(hass, "config", None), "language", None)
    if not isinstance(language, str):
        return {}
    result = dict(
        await translation.async_get_translations(hass, language, "selector", {DOMAIN})
    )
    result.update(
        await translation.async_get_translations(hass, language, "options", {DOMAIN})
    )
    return result


def picker(domains):
    return EntitySelector(
        EntitySelectorConfig(domain=list(domains), multiple=True, reorder=True)
    )


def set_layout(row, settings):
    # A new stack starts from its own arrangement, not the form's defaults.
    if (
        settings.get("card") in panel_boards.STACKS
        and settings["card"] != row.get("card")
        and all(
            settings.get(axis) == row.get(axis, default)
            for axis, default in (("columns", 4), ("rows", 2))
        )
    ):
        settings = {k: v for k, v in settings.items() if k not in ("columns", "rows")}
    for axis in ("columns", "rows"):
        row.pop(axis, None)
    row.update(settings)
    if "card" in settings and "edit_card" not in settings:
        row["edit_card"] = True
    if row.get("card", "tiles") not in pages.GRID_LAYOUTS:
        row.pop("columns", None)
        row.pop("rows", None)
    if row.get("card") == "tiles":
        del row["card"]


class DisplayOrder:
    def current(self, options):
        return all(options.get(key) == value for key, value in self.snapshot.items())

    def __init__(self, options, translations, hass, stored):
        self.snapshot = {key: deepcopy(stored.get(key)) for key in PANEL_OPTION_KEYS}
        self.translations = translations
        self.room_tiles = {}
        self.text = {}
        prefix = f"component.{DOMAIN}.options.step.panel_pages.sections."
        for path, label in translations.items():
            if path.startswith(prefix):
                parts = path.removeprefix(prefix).split(".")
                if len(parts) == 3:
                    section, kind, field = parts
                    self.text.setdefault(section, {}).setdefault(kind, {})[field] = (
                        label
                    )
        self.options = options
        self.entities = options.get(OPTION, {})
        self.tabs, rooms = visible_tabs(options)
        self.names = {}
        self.titles = {}
        self.rows = []
        self.groups = {}
        self.sections = {}
        self.fields = {}
        self.saved = options.get(pages.ROOMS, [])
        reserved = {room["name"].casefold() for room in self.saved}
        names = {}
        for key in (*PAGES, *pages.SPECIAL_PAGES):
            slug = pages.SPECIAL_PAGES.get(key, key)
            name = translations.get(
                f"component.{DOMAIN}.selector.panel_tabs.options.{slug}", slug
            )
            while name.casefold() in reserved:
                name += " •"
            reserved.add(name.casefold())
            self.names[name] = key
            names[key] = name
        self.available = [
            name for name, key in self.names.items() if key not in self.tabs
        ]
        for key in self.tabs:
            if key in pages.SPECIAL_PAGES:
                self.rows.append({"name": names[key]})
                self.groups[pages.SPECIAL_PAGES[key]] = set()
                self.sections[names[key]] = pages.SPECIAL_PAGES[key]
                continue
            if key in PAGES:
                entities = self.entities.get(key, [])
                if key == "alarm" and not entities:
                    entities = pages.automatic_alarms(
                        slots(self.entities).values(), rooms
                    )
                row = {"name": names[key], "entities": list(entities)}
                section = {"alarm": "security", "cameras": "video"}.get(key, key)
            else:
                section = f"room_{key}"
                row = {
                    k: deepcopy(v)
                    for k, v in self.saved[key].items()
                    if k not in ("position", "settings")
                }
                self.titles[section] = row["name"]
                if row.get("area") and hass is not None:
                    pinned = row.get("entities", [])
                    limit = pages.entity_limit(self.saved[key])
                    self.room_tiles[section] = pinned + pages.automatic(
                        hass, row["area"], pinned, limit
                    )
            self.rows.append(row)
            field = f"{section}_items"
            self.sections[row["name"]] = section
            self.groups[section] = {field}
            if section in self.titles:
                self.groups[section].update({f"{section}_layout", f"{section}_title"})
            self.fields[field] = (row, PAGES.get(key, PAGES["favorites"]))

    def fields_for(self, raw):
        yield (
            vol.Required(
                "pages",
                # A form shown again keeps the tile edits of its rows.
                default=raw.get("pages", [{"name": r["name"]} for r in self.rows]),
            ),
            pages.page_selector(self.available),
        )
        yield (
            vol.Optional("add_room", default=raw.get("add_room", [])),
            AreaSelector(AreaSelectorConfig(multiple=True)),
        )
        for field, (row, domains) in self.fields.items():
            section = self.sections[row["name"]]
            visible = self.room_tiles.get(section, row.get("entities", []))
            yield (
                vol.Required(field, default=list(raw.get(field, visible))),
                picker(domains),
            )
            if section in self.titles:
                title = f"{section}_title"
                yield (
                    vol.Optional(title, default=raw.get(title, row["name"])),
                    TextSelector(),
                )
                key = f"{section}_layout"
                settings = {
                    k: row[k] for k in ("card", "icon", "columns", "rows") if k in row
                }
                settings["edit_card"] = False
                yield (
                    vol.Optional(key, default=raw.get(key, settings)),
                    pages.layout_selector(),
                )

    def prepare(self, hass, values):
        """Resolve the order before offering any page-specific controls."""
        previous = {r["name"]: r for r in self.rows}
        rows = values["pages"]
        for item in rows:
            name = item["name"].strip()
            if name not in self.names and (
                _text(name) == "-" or len(_text(name).encode()) > 22
            ):
                raise ValueError
            item["name"] = name
            if name in previous:
                item.update(deepcopy(previous[name]))
        for area_id in values.pop("add_room", []):
            area = area_registry.async_get(hass).async_get_area(area_id)
            if area is None:
                raise ValueError
            name = area.name.strip()[:22]
            if _text(name) == "-":
                raise ValueError
            while len(_text(name).encode()) > 22:
                name = name[:-1]
            used = {_text(n).casefold() for n in self.names} | {
                _text(r["name"]).casefold() for r in rows
            }
            base = _text(name, 17)
            n = 2
            while _text(name).casefold() in used:
                name = f"{base} ({n})"
                n += 1
            tiles = pages.automatic(hass, area_id, [], 16 * pages.LIMIT + 1)
            if len(tiles) <= 16:
                rows.append({"name": name, "area": area_id, "entities": []})
            else:
                for offset in range(0, len(tiles), 16):
                    group = tiles[offset : offset + 16]
                    columns, height = pages.room_grid(len(group))
                    title = name if not offset else f"{base} ({offset // 16 + 1})"
                    while _text(title).casefold() in used:
                        n += 1
                        title = f"{base} ({n})"
                    used.add(_text(title).casefold())
                    rows.append(
                        {
                            "name": title,
                            "entities": group,
                            "columns": columns,
                            "rows": height,
                        }
                    )
        if (
            len({_text(r["name"]).casefold() for r in rows}) != len(rows)
            or sum(r["name"] not in self.names for r in rows) > pages.LIMIT
        ):
            raise ValueError
        for section, name in self.titles.items():
            settings = values.pop(f"{section}_layout", None)
            if settings:
                for row in rows:
                    if row["name"] == name:
                        set_layout(row, settings)
        return [r for r in rows if r["name"] not in previous]

    def addition(self, row):
        key = self.names.get(row["name"])
        if key in PAGES:
            return {
                vol.Required("entities", default=self.entities.get(key, [])): picker(
                    PAGES[key]
                )
            }
        return {
            vol.Optional("entities", default=[]): picker(PAGES["favorites"]),
            vol.Required(
                "layout",
                default={
                    "columns": 4,
                    "rows": 2,
                    "edit_card": True,
                    "icon": "sofa",
                    "card": "tiles",
                },
            ): pages.layout_selector(),
        }

    def apply(self, values):
        rows = deepcopy(values.pop("pages"))
        if not isinstance(rows, list) or any(
            not isinstance(r, dict) or not isinstance(r.get("name"), str) for r in rows
        ):
            raise ValueError
        for field, (original, _) in self.fields.items():
            section = self.sections[original["name"]]
            before = self.room_tiles.get(section, original.get("entities", []))
            selected = values.pop(field, before)
            row = next((r for r in rows if r["name"] == original["name"]), None)
            changed_card = (
                section in self.room_tiles
                and row is not None
                and row.get("card") != original.get("card")
            )
            if selected == before and not changed_card:
                continue
            if changed_card and selected == before and row.get("card") in ("clock", "date"):
                # A time page keeps only the tiles chosen explicitly.
                selected = original.get("entities", [])
            if row is None or row.get("entities", []) not in (
                original.get("entities", []),
                selected,
            ):
                raise ValueError
            if section in self.room_tiles:
                row.pop("area", None)
                if not {"rows", "columns", "card"} & row.keys():
                    row["columns"], row["rows"] = pages.room_grid(len(selected))
            row["entities"] = selected
        titles = {
            name: values.pop(f"{section}_title", name).strip()
            for section, name in self.titles.items()
        }
        renamed = {}
        for row in rows:
            if row["name"] in titles:
                title = titles[row["name"]]
                if (
                    title in self.names
                    or _text(title) == "-"
                    or len(_text(title).encode()) > 22
                ):
                    raise ValueError
                renamed[row["name"]] = title
                row["name"] = title
        custom = []
        tabs = []
        edit = set()
        for row in rows:
            key = self.names.get(row["name"].strip())
            if key is None:
                key = len(custom)
                if row.pop("edit_card", False):
                    edit.add(key)
                custom.append(row)
            else:
                if key in tabs or row.keys() - {"name", "entities"}:
                    raise ValueError
                if key in PAGES:
                    entities = row.get("entities", [])
                    if key not in self.tabs and not entities:
                        entities = self.entities.get(key, [])
                        if not entities:
                            raise ValueError
                    if (
                        key == "alarm"
                        and key not in self.entities
                        and key in self.tabs
                        and entities == self.fields["security_items"][0]["entities"]
                    ):
                        pass
                    elif entities != self.entities.get(key, []):
                        values[key] = entities
                elif row.get("entities"):
                    raise ValueError
            tabs.append(key)
        if (
            tabs == self.tabs
            and not edit
            and custom
            == [
                row
                for key, row in zip(self.tabs, self.rows, strict=True)
                if isinstance(key, int) and key not in pages.SPECIAL_PAGES
            ]
        ):
            return []
        _, rooms = pages.layout({pages.ROOMS: custom}, editing=True)
        pending = panel_card_flow.draft(rooms, self.saved, renamed)
        values[pages.ROOMS] = rooms
        if renamed and (panel_tiles.TILES in self.options or panel_tiles.TILES in values):
            # Tiles edited in the same form follow the rename too.
            values[panel_tiles.TILES] = panel_tiles.redirect_pages(
                values.get(panel_tiles.TILES, self.options.get(panel_tiles.TILES, [])), renamed
            )
        hidden = set(self.options.get(pages.HIDDEN, []))
        hidden.update(set(self.tabs).intersection(PAGES) - set(tabs))
        hidden.difference_update(tabs)
        values[pages.HIDDEN] = [k for k in PAGES if k in hidden]
        for key, option in ((pages.ENERGY, POWER), (pages.VISITOR, VISITORS)):
            if (key in tabs) != (key in self.tabs):
                values[option] = key in tabs
        if tabs != self.tabs or [
            key
            for key in tabs
            if isinstance(key, int) and key not in pages.SPECIAL_PAGES
        ] != list(range(len(self.saved))):
            values[pages.ORDER] = pages.store_order(
                tabs,
                values,
                pages.standard_order(self.options.get(pages.ORDER, [])),
                rooms,
            )
        else:
            for room, old in zip(rooms, self.saved, strict=True):
                room["position"] = old.get("position", pages.PAGE_COUNT)
        return [
            room
            for i, room in enumerate(rooms)
            if room in pending and (i in edit or panel_card_flow.needs_settings(room))
        ]

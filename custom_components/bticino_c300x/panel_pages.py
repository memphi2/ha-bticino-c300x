"""Named panel pages and stable slot addresses independent of tab order."""

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    ObjectSelector,
    ObjectSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from . import panel_boards
from .panel_access import ACCESS
from .panel_extras import POWER
from .panel_page_domains import SPECIAL_PAGE_NAMES
from .smart_home import PAGE_SIZE, PAGES, VISITORS, _text, selection

ROOMS = "smart_home_rooms"
ORDER = "smart_home_order"
ICONS = (
    "sofa",
    "bed",
    "bath",
    "pot",
    "leaf",
    "garage",
    "bolt",
    "chart",
    "shield",
    "star",
)
GRID_LAYOUTS = frozenset(
    {
        "tiles",
        "gauge",
        "entities",
        "area",
        "glance",
        "grid",
        "horizontal-stack",
        "vertical-stack",
        "conditional",
        "alert",
        "activity",
    }
)
LIMIT = 5
PAGE_COUNT = len(PAGES) + LIMIT
HIDDEN = "smart_home_hidden_pages"
SPECIAL_POSITIONS = "smart_home_extra_positions"
ENERGY = PAGE_COUNT
VISITOR = PAGE_COUNT + 1
SPECIAL_PAGES = dict(zip((ENERGY, VISITOR), SPECIAL_PAGE_NAMES, strict=True))


def destination(key, rooms):
    """Use page names rather than positions in a reorderable dashboard."""
    if key in SPECIAL_PAGES:
        return "navigate:" + SPECIAL_PAGES[key]
    if isinstance(key, int):
        return "navigate:room:" + rooms[key]["name"]
    return "navigate:" + key


def with_special(tabs, options):
    """Place dedicated views without changing the order of ordinary pages."""
    result = list(tabs)
    positions = options.get(SPECIAL_POSITIONS, {})
    enabled = [ENERGY] if options.get(POWER) else []
    if options.get(VISITORS, True):
        enabled.append(VISITOR)
    for page in sorted(
        enabled, key=lambda p: positions.get(SPECIAL_PAGES[p], VISITOR + 2)
    ):
        result.insert(positions.get(SPECIAL_PAGES[page], VISITOR + 2) - 1, page)
    return result


CLIMATE = list(PAGES).index("climate")
CAMERAS = list(PAGES).index("cameras")
ALARM = list(PAGES).index("alarm")


def first_slot(page):
    return min(page, PAGE_COUNT) * PAGE_SIZE + max(0, page - PAGE_COUNT) * 8


def page_for(index):
    if index < first_slot(PAGE_COUNT):
        return index // PAGE_SIZE
    return PAGE_COUNT + (index - first_slot(PAGE_COUNT)) // 8


def room_grid(count):
    """Fit the tiles on the landscape display without empty rows."""
    count = max(1, min(count, PAGE_SIZE))
    if count <= 4:
        columns = min(count, 2)
    elif count <= 6 or count == 9:
        columns = 3
    else:
        columns = 4
    return columns, (count + columns - 1) // columns


def entity_limit(room):
    """A page card holds eight; a grid holds 16, less one place for its clock."""
    if room.get("card", "tiles") not in GRID_LAYOUTS:
        return 8
    return 16 - int(bool(room.get("settings", {}).get("clock")))


def grid(room, count):
    """Resolve each omitted dimension independently."""
    if (
        room.get("area")
        and not room.get("card")
        and not {"columns", "rows"} & room.keys()
    ):
        return room_grid(count)
    if room.get("card") or (count <= 8 and not {"columns", "rows"} & room.keys()):
        return None
    cols = room.get("columns")
    rows = room.get("rows")
    if not cols:
        cols = min(4, (count + rows - 1) // rows if rows else (count + 1) // 2)
    return cols, rows or min(4, (count + cols - 1) // cols)


def page_selector(available=()):
    """HA's ordered list of standard and custom pages."""
    name = SelectSelector(SelectSelectorConfig(
        options=list(available), custom_value=True, mode=SelectSelectorMode.DROPDOWN,
    )) if available else TextSelector()
    return ObjectSelector(
        ObjectSelectorConfig(
            multiple=True,
            label_field="name",
            translation_key="panel_room",
            fields={
                "name": {"selector": name, "required": True},
            },
        )
    )


def layout_selector():
    return ObjectSelector(
        ObjectSelectorConfig(
            translation_key="panel_room",
            fields={
                "card": {
                    "selector": SelectSelector(
                        SelectSelectorConfig(
                            options=list(panel_boards.KINDS),
                            translation_key="panel_board",
                            sort=False,
                        )
                    ),
                    "default": "tiles",
                },
                **{
                    axis: {
                        "selector": NumberSelector(
                            NumberSelectorConfig(
                                min=1, max=4, step=1, mode=NumberSelectorMode.BOX
                            )
                        ),
                        "required": False,
                    }
                    for axis in ("columns", "rows")
                },
                "icon": {
                    "selector": SelectSelector(
                        SelectSelectorConfig(
                            options=list(ICONS), translation_key="panel_icons"
                        )
                    ),
                    "default": "sofa",
                },
                "edit_card": {"selector": BooleanSelector()},
            },
        )
    )


def layout(values, *, editing=False):
    order = values.get(ORDER, [])
    rooms = values.get(ROOMS, [])
    if (
        not isinstance(order, list)
        or any(not isinstance(k, str) or k not in PAGES for k in order)
        or len(set(order)) != len(order)
        or not isinstance(rooms, list)
        or len(rooms) > LIMIT
    ):
        raise ValueError("Invalid pages")
    result = []
    names = set()
    for room in rooms:
        if (
            not isinstance(room, dict)
            or not isinstance(room.get("card", "tiles"), str)
            or not isinstance(room.get("name"), str)
            or not room["name"].strip()
        ):
            raise ValueError("Missing page name")
        name = _text(room["name"])
        position = room.get("position", PAGE_COUNT)
        icon = room.get("icon", "sofa")
        entities = selection(
            {"favorites": room.get("entities", [])},
            limit=entity_limit(room),
        ).get("favorites", [])
        board = panel_boards.validate(room, entities, editing=editing)
        if board.get("card") == "grid" and "columns" in board["settings"]:
            settings = board["settings"].copy()
            columns = settings.pop("columns")
            board["settings"] = settings
            if room.get("columns", columns) != columns:
                raise ValueError("Conflicting column counts")
            room = {**room, "columns": room.get("columns", columns)}
        dimensions = {}
        for axis in ("columns", "rows"):
            if axis not in room:
                continue
            size = room[axis]
            if (
                type(size) not in (int, float)
                or not 1 <= size <= 4
                or int(size) != size
            ):
                raise ValueError("Invalid page dimensions")
            dimensions[axis] = int(size)
        if dimensions and room.get("card", "tiles") not in GRID_LAYOUTS:
            raise ValueError("This page uses a fixed layout")
        area = room.get("area")
        if editing and room.get("card") in ("clock", "date") and (entities or area):
            raise ValueError("Time pages have no tiles or area")
        if area is not None and (not isinstance(area, str) or not area.strip()):
            raise ValueError("Invalid area")
        if (
            name == "-"
            or len(name.encode()) > 22
            or name.casefold() in names
            or icon not in ICONS
            or type(position) not in (int, float)
            or not 1 <= position <= PAGE_COUNT
            or int(position) != position
        ):
            raise ValueError("Invalid page")
        names.add(name.casefold())
        result.append(
            {
                "name": room["name"].strip(),
                "position": int(position),
                "icon": icon,
                "entities": entities,
                **board,
                **dimensions,
                **({"area": area} if area else {}),
            }
        )
    return order, result


AUTO_DOMAINS = (
    "light",
    "cover",
    "climate",
    "water_heater",
    "humidifier",
    "valve",
    "fan",
    "media_player",
    "switch",
    "input_boolean",
    "vacuum",
    "timer",
    "timer_list",
    "counter",
    "person",
    "weather",
    "sensor",
    "binary_sensor",
    "air_quality",
    "calendar",
    "todo",
    "number",
    "input_number",
    "select",
    "input_select",
)


def automatic(hass, area, pinned, limit=8):
    """Freeze assignments for one opening so a tap cannot move to another device."""
    candidates = []
    for item in er.async_get(hass).entities.values():
        if (
            item.domain not in AUTO_DOMAINS
            or item.hidden_by
            or item.disabled_by
            or item.entity_category
            or item.entity_id in pinned
            or er.async_get_effective_area_id(hass, item) != area
        ):
            continue
        candidates.append((AUTO_DOMAINS.index(item.domain), item.entity_id))
    return [key for _, key in sorted(candidates)[: max(0, limit - len(pinned))]]


DEFAULT_TABS = ("alarm", "lights", "climate", "shades", "cameras")


def has_visible_page(pages, rooms, hidden, visitors, power):
    return bool(
        rooms
        or visitors
        or power
        or any(k not in hidden for k in pages)
        or (
            "alarm" not in hidden
            and automatic_alarms((k for keys in pages.values() for k in keys), rooms)
        )
    )


def standard_order(order):
    standard = ("favorites", *DEFAULT_TABS, "more")
    return [*order, *(k for k in standard if k not in order)]


def store_order(tabs, display, order, rooms):
    """Split one visible sequence into page, room and dedicated view positions."""
    display[SPECIAL_POSITIONS] = {
        SPECIAL_PAGES[k]: i for i, k in enumerate(tabs, 1) if k in SPECIAL_PAGES
    }
    ordinary = [k for k in tabs if k not in SPECIAL_PAGES]
    visible = iter(k for k in ordinary if isinstance(k, str))
    for position, key in enumerate(ordinary, 1):
        if isinstance(key, int):
            rooms[key]["position"] = position
    return [next(visible) if k in ordinary else k for k in order]


def automatic_alarms(standard_entities, rooms):
    keys = dict.fromkeys(
        k for k in standard_entities if k.startswith("alarm_control_panel.")
    )
    for room in rooms:
        keys.update(
            dict.fromkeys(
                k for k in room["entities"] if k.startswith("alarm_control_panel.")
            )
        )
    return list(keys)[:PAGE_SIZE]


def navigation(
    options: Mapping[str, Any], mapping: dict[int, str], hass: HomeAssistant | None = None,
) -> tuple[list[int], str, dict[int, dict[str, Any]]]:
    """Add custom slots and return display order and sanitized titles."""
    order, rooms = layout(options)
    if first_slot(ALARM) not in mapping:
        alarms = automatic_alarms(mapping.values(), rooms)
        mapping.update({first_slot(ALARM) + i: key for i, key in enumerate(alarms)})
    hidden = options.get(HIDDEN, ())
    for index, key in enumerate(PAGES):
        if key in hidden:
            for slot in range(first_slot(index), first_slot(index + 1)):
                mapping.pop(slot, None)
    tabs = [list(PAGES).index(k) for k in standard_order(order) if k not in hidden]
    tabs = [p for p in tabs if first_slot(p) in mapping]
    labels = []
    for i, room in enumerate(rooms, len(PAGES)):
        entities = room["entities"]
        if room.get("area") and hass is not None:
            entities = entities + automatic(
                hass,
                room["area"],
                entities,
                entity_limit(room),
            )
        mapping.update(
            {first_slot(i) + j: key for j, key in enumerate(entities or ["_empty"])}
        )
        labels.append(f"~{i:X}\t{room['icon']}\t{_text(room['name'])}\n")
    previous = -1
    for i, room in sorted(
        enumerate(rooms, len(PAGES)), key=lambda pair: pair[1]["position"]
    ):
        previous = min(len(tabs), max(previous + 1, room["position"] - 1))
        tabs.insert(previous, i)
    return tabs, "".join(labels), dict(enumerate(rooms, len(PAGES)))


def explicit_entities(pages, rooms):
    """Only pinned entities can authorize station controls."""
    return {
        key
        for group in [*pages.values(), *(r["entities"] for r in rooms)]
        for key in group
    }


def place_access(pages, rooms, requested, options):
    """Place newly granted controls once. Removing the last tile revokes access."""
    visible = explicit_entities(pages, rooms)
    granted = []
    for key in dict.fromkeys(requested):
        if not key.startswith(("lock.", "alarm_control_panel.")):
            raise ValueError("Invalid control")
        if key not in visible:
            if key in options.get(ACCESS, ()):
                continue
            target = "alarm" if key.startswith("alarm_control_panel.") else "more"
            if len(pages.get(target, [])) >= PAGE_SIZE:
                raise ValueError("No free tile")
            pages[target] = [*pages.get(target, []), key]
        granted.append(key)
    return granted

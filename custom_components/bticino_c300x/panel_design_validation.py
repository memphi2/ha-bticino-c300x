"""Check wall edits against the saved layout and existing permissions."""

import json
from hashlib import sha256

from . import panel_pages, panel_tiles
from .panel_access import ACCESS
from .panel_design_pages import apply_display
from .panel_options import ALARM_ACTION, ALARM_FAV, PANEL_KEYS
from .panel_pages import ORDER, ROOMS
from .panel_tiles import TILES
from .smart_home import OPTION, PAGES, RETURN_AFTER, selection


def revision(entry):
    values = {k: entry.options.get(k) for k in PANEL_KEYS | {RETURN_AFTER}}
    return sha256(
        json.dumps(values, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def validate(entry, draft, *, display=None):
    if (
        set(draft) - {"order"} != {"rooms", "tiles", "pages"}
        or not isinstance(draft["pages"], dict)
        or draft["pages"].keys() - PAGES.keys()
    ):
        raise ValueError
    order, rooms = panel_pages.layout(
        {ROOMS: draft["rooms"], ORDER: draft.get("order", [])}
    )
    tiles = panel_tiles.validate(draft["tiles"], PAGES["favorites"])
    options = dict(entry.options)
    if display is not None:
        apply_display(options, *display)
    if "order" in draft:
        if len(order) != len(PAGES):
            raise ValueError
        if order != panel_pages.standard_order(options.get(ORDER, [])):
            options[ORDER] = order
    pages = selection(draft["pages"])
    visible = panel_pages.explicit_entities(pages, rooms)
    if (options.get(ALARM_FAV) or options.get(ALARM_ACTION)) and not any(
        key.startswith("alarm_control_panel.") for key in visible
    ):
        raise ValueError
    # Permission changes and removal of the final page need the full options flow.
    if not rooms and not pages and (options.get(ROOMS) or options.get(OPTION)):
        raise ValueError
    if not set(options.get(ACCESS, ())) <= visible:
        raise ValueError
    before = {item["entity"]: item for item in options.get(TILES, ())}
    # Preserve the original representation of every untouched shared tile.
    tiles = [
        original
        if (original := before.get(item["entity"]))
        and panel_tiles.editable(original) == item
        else item
        for item in tiles
    ]
    after = {item["entity"]: item for item in tiles}
    if any(
        before.get(k) != after.get(k) for k in (before.keys() | after.keys()) - visible
    ):
        raise ValueError
    for key, value in ((ROOMS, rooms), (TILES, tiles), (OPTION, pages)):
        if value != options.get(key, []):
            if value:
                options[key] = value
            else:
                options.pop(key, None)
    return options

"""One ordered list with each page's controls inside its own row."""

from copy import deepcopy

from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import Selector

from .panel_pages import GRID_LAYOUTS, SPECIAL_PAGES, room_grid
from .panel_tiles import TILES
from .schema_compat import vol


class PageSelector(Selector):
    selector_type = "c300x-pages"

    def __init__(self, layout, add, sections, editor):
        self.schemas = {}
        definitions = {}
        for title, key in layout.sections.items():
            section = sections.get(key)
            fields = []
            if section:
                self.schemas[title] = (key, section.schema)
                fields = vol.to_field_list(
                    section.schema, custom_serializer=cv.custom_serializer
                )
            definitions[title] = {
                "key": key,
                "fields": fields,
                "area": key in layout.room_tiles,
                "expanded": bool(section and not section.options["collapsed"]),
            }
        self.config = {
            "text": layout.text,
            "editor": editor,
            "grids": [room_grid(n) for n in range(17)],
            "grid_cards": sorted(GRID_LAYOUTS),
            "special": [n for n, k in layout.names.items() if k in SPECIAL_PAGES],
            "definitions": definitions,
            "add": add.serialize()["selector"],
        }

    def __call__(self, value):
        rows = vol.Schema([dict])(value)
        result = []
        edits = {}
        for row in rows:
            name = row.get("name")
            if not isinstance(name, str) or not name.strip():
                raise vol.Invalid("Missing page name")
            fields = {vol.Required("name"): str}
            key = None
            if name in self.schemas:
                key, schema = self.schemas[name]
                fields[vol.Optional(key)] = schema
                if f"{key}_items" in schema.schema:
                    fields[vol.Optional("tile_edits")] = {str: dict}
            checked = vol.Schema(fields)(row)
            # One entity has one set of tile settings on every page it is on.
            for entity, settings in checked.get("tile_edits", {}).items():
                if (
                    entity not in checked.get(key, {}).get(f"{key}_items", ())
                    or "entity" in settings
                    or edits.setdefault(entity, settings) != settings
                ):
                    raise vol.Invalid("Invalid page tile")
            result.append(checked)
        return result


def combined_form(form, layout, editor):
    controls = {}
    page_controls = {}
    sections = {}
    initial = {}
    for field, validator in form.schema.items():
        key = str(field)
        if key in layout.groups:
            sections[key] = validator
            initial[key] = field.default() if field.default is not vol.UNDEFINED else {}
        elif key in ("pages", "add_room", "scripts", "import_tiles"):
            page_controls[field] = validator
        else:
            controls[field] = validator
    marker = next(key for key in page_controls if key == "pages")
    rows = deepcopy(marker.default())
    for row in rows:
        key = layout.sections.get(row["name"])
        if key in initial:
            row[key] = initial[key]
    controls[vol.Required("pages", default=lambda: deepcopy(rows))] = PageSelector(
        layout, page_controls.pop(marker), sections, editor
    )
    return vol.Schema(controls | page_controls)


def flatten_pages(values, layout):
    if "pages" not in values:
        return
    edits = {}
    values["pages"] = [dict(row) for row in values["pages"]]
    for row in values["pages"]:
        key = layout.sections.get(row["name"])
        if key in row:
            values.update(row.pop(key))
        edits.update(row.get("tile_edits", {}))
    if edits:
        # An empty edit resets the entity to the default tile.
        items = {item["entity"]: item for item in layout.options.get(TILES, [])}
        for entity, edit in edits.items():
            if edit:
                items[entity] = {**edit, "entity": entity}
            else:
                items.pop(entity, None)
        values[TILES] = list(items.values())

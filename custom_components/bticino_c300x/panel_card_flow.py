"""Translate card settings between the page draft and native HA selectors."""

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from homeassistant.helpers import selector as sel

from . import panel_boards, panel_conditions, panel_gauge
from .schema_compat import vol

type CardDraft = dict[str, Any]

EDITABLE = {
    *panel_boards.STACKS,
    "glance",
    "entity-filter",
    "picture-glance",
    "statistic",
    "statistics-graph",
    "area",
    "map",
    "activity",
    "history-graph",
    "clock",
    "gauge",
    "picture-elements",
    "conditional",
    "markdown",
}

# Clock options that only one style draws.
DIGITAL = ("twelve", "hide_date")
ANALOG = ("hide_border", *panel_boards.DIALS)


def _number(
    low: float, high: float, step: float | Literal["any"] = 1
) -> sel.NumberSelector:
    return sel.NumberSelector(
        sel.NumberSelectorConfig(
            min=low, max=high, step=step, mode=sel.NumberSelectorMode.BOX
        )
    )


def draft(rooms, saved, titles):
    # The form identifies a row by its original title, even when reordered.
    previous = {
        (titles[r["name"]].casefold(), r.get("card")): r.get("settings", {})
        for r in saved if r["name"] in titles
    }
    pending = [room for room in rooms if room.get("card") in EDITABLE]
    for room in pending:
        opts = previous.get((room["name"].casefold(), room["card"]), {})
        room["settings"] = {**opts, **room["settings"]}
        if room["card"] in panel_boards.STACKS and "children" in room["settings"]:
            children = room["settings"]["children"]
            room["settings"]["children"] = {
                k: v for k, v in children.items() if k in room["entities"]
            }
        if room["card"] == "area":
            room["settings"] = {
                "area_controls": [
                    k
                    for k in room["settings"].get("area_controls", [])
                    if k in room["entities"]
                ]
            }
    return [r for r in pending if r["card"] != "area" or area_choices(r)]


def needs_settings(room: CardDraft) -> bool:
    """Keep required fields reachable even when optional edits are off."""
    try:
        panel_boards.validate(room, room["entities"])
    except ValueError:
        return True
    return False


def area_choices(room: CardDraft) -> list[str]:
    return [
        key
        for key in room["entities"]
        if key.partition(".")[0] in panel_boards.AREA_DOMAINS
        and not key.endswith(".all")
    ]


def form(
    room: CardDraft, submitted: dict[str, Any] | None = None, zones: Sequence[str] = ()
) -> vol.Schema:
    kind = room["card"]
    opts = room["settings"]
    values = dict(opts)
    if kind == "conditional" and values.get("entity") not in room["entities"]:
        values.pop("entity", None)
    if "state_not" in values:
        values.update(state=values.pop("state_not"), invert=True)
    if "children" in values:
        values["children"] = [
            {"entity": k, "kind": v} for k, v in values["children"].items()
        ]
    if "positions" in values:
        values["positions"] = [
            {"entity": key, "x": xy[0], "y": xy[1]}
            for key, xy in values["positions"].items()
            if key in room["entities"]
        ]
    if submitted is not None:
        values = submitted
    fields = {}

    def add(
        key: str,
        selector: sel.Selector[Any] | type[bool],
        default: object = None,
        *,
        optional: bool = False,
    ) -> None:
        marker: vol.Optional | vol.Required
        if optional:
            marker = vol.Optional(key, description={"suggested_value": values.get(key)})
        elif default is None:
            marker = vol.Required(key, description={"suggested_value": values.get(key)})
        else:
            marker = vol.Required(key, default=values.get(key, default))
        fields[marker] = selector

    if kind in panel_boards.HISTORY or kind in panel_boards.STACKS:
        minimum = 0 if kind == "map" else 1
        add("hours", _number(minimum, 24), 0 if kind == "map" else 6)
    if kind == "glance":
        for name in panel_boards.GLANCE_FIELDS:
            add(name, bool, True)
    elif kind == "area":
        add(
            "area_controls",
            sel.EntitySelector(
                sel.EntitySelectorConfig(
                    include_entities=area_choices(room), multiple=True
                )
            ),
            [],
        )
    elif kind == "map":
        add("zoom", _number(1, 19), 16)
        add("light", bool, False)
        add("tiles", bool, False)
        add("attribution", sel.TextSelector(), optional=True)
    elif kind == "clock":
        # Offer only the options of the style shown; see restyled().
        analog = bool(values.get("analog"))
        add("analog", bool, False)
        for key in ("hide_border",) if analog else DIGITAL:
            add(key, bool, False)
        add("seconds", bool, False)
        add(
            "time_zone",
            sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=list(zones), mode=sel.SelectSelectorMode.DROPDOWN
                )
            ),
            optional=True,
        )
        for key, choices in panel_boards.DIALS.items() if analog else ():
            add(
                key,
                sel.SelectSelector(
                    sel.SelectSelectorConfig(
                        options=list(choices), translation_key="panel_" + key
                    )
                ),
                choices[0],
            )
    elif kind in panel_boards.STACKS:
        if len(room["entities"]) < 16:
            add("clock", bool, False)
        if room["entities"]:
            add(
                "children",
                sel.ObjectSelector(
                    sel.ObjectSelectorConfig(
                        multiple=True,
                        label_field="entity",
                        translation_key="panel_children",
                        fields={
                            "entity": {
                                "selector": sel.EntitySelector(
                                    sel.EntitySelectorConfig(
                                        include_entities=room["entities"]
                                    )
                                ),
                                "required": True,
                            },
                            "kind": {
                                "selector": sel.SelectSelector(
                                    sel.SelectSelectorConfig(
                                        options=list(panel_boards.CHILDREN),
                                        translation_key="panel_child",
                                    )
                                ),
                                "required": True,
                            },
                        },
                    )
                ),
                [],
            )
    elif kind in ("conditional", "entity-filter"):
        rule_fields: dict[str, sel.ObjectSelectorField] = {
            "operator": {
                "selector": sel.SelectSelector(
                    sel.SelectSelectorConfig(
                        options=list(panel_conditions.RULE_OPERATORS),
                        translation_key="panel_operator",
                    )
                ),
                "required": True,
            },
            "value": {"selector": sel.TextSelector(), "required": True},
            "attribute": {
                "selector": sel.SelectSelector(
                    sel.SelectSelectorConfig(
                        options=["state", *panel_conditions.ATTRIBUTES],
                        translation_key="panel_state_content",
                    )
                ),
                "required": False,
            },
        }
        if kind == "conditional":
            entity = sel.EntitySelector(
                sel.EntitySelectorConfig(include_entities=room["entities"])
            )
            add("entity", entity, optional=True)
            rule_fields = {
                "entity": {"selector": entity, "required": True},
                **rule_fields,
            }
        add("state", sel.TextSelector(), optional=True)
        add("invert", bool, False)
        for key in ("above", "below"):
            add(key, sel.TextSelector(), optional=True)
        add(
            "rules",
            sel.ObjectSelector(
                sel.ObjectSelectorConfig(
                    multiple=True,
                    label_field="value",
                    translation_key="panel_rules",
                    fields=rule_fields,
                )
            ),
            [],
        )
        add("match_any", bool, False)
        add(
            "content_layout",
            sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=list(panel_conditions.LAYOUTS),
                    translation_key="panel_board",
                )
            ),
            "entities",
        )
    elif kind in panel_boards.STATISTICS:
        choices = panel_boards.AGGREGATES
        if kind == "statistics-graph":
            choices = panel_boards.GRAPH_VALUES
            add("bars", bool, False)
        add(
            "aggregate",
            sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=list(choices), translation_key="panel_aggregate"
                )
            ),
            choices[0],
        )
        add("hours", _number(1, 24), 24)
    elif kind == "gauge":
        for key, default in (
            ("min", 0),
            ("max", 100),
            ("green", None),
            ("yellow", None),
            ("red", None),
        ):
            add(key, _number(-1e12, 1e12, "any"), default, optional=default is None)
        add("needle", bool, False)
        add("segments", panel_gauge.selector(), optional=True)
        for key in ("unit", "color"):
            add(key, sel.TextSelector(), optional=True)
    elif kind == "markdown":
        add("content", sel.TextSelector(sel.TextSelectorConfig(multiline=True)))
    elif kind == "picture-glance":
        add("image", sel.EntitySelector(sel.EntitySelectorConfig(domain="image")))
    elif kind == "picture-elements":
        entity = sel.EntitySelector(
            sel.EntitySelectorConfig(include_entities=room["entities"])
        )
        add("image", sel.EntitySelector(sel.EntitySelectorConfig(domain="image")))
        if room["entities"]:
            add(
                "positions",
                sel.ObjectSelector(
                    sel.ObjectSelectorConfig(
                        multiple=True,
                        label_field="entity",
                        translation_key="panel_position",
                        fields={
                            key: {"selector": control, "required": True}
                            for key, control in (
                                ("entity", entity),
                                ("x", _number(0, 100, "any")),
                                ("y", _number(0, 100, "any")),
                            )
                        },
                    )
                ),
                [],
            )
    return vol.Schema(fields)


def restyled(room: CardDraft, submitted: Mapping[str, Any]) -> bool:
    """Whether a clock was switched between digital and analog, so the
    form has to show the options of the new style."""
    return room["card"] == "clock" and bool(submitted.get("analog")) != (
        "hide_border" in submitted
    )


def save(room: CardDraft, submitted: Mapping[str, Any]) -> None:
    opts = dict(submitted)
    if room["card"] == "clock":
        # Keep the settings of the style the form did not show.
        for key in DIGITAL if "hide_border" in submitted else ANALOG:
            if key in room["settings"]:
                opts.setdefault(key, room["settings"][key])
    if room["card"] == "glance":
        opts = {
            k: v
            for k, v in opts.items()
            if v is not True or k not in panel_boards.GLANCE_FIELDS
        }
    if room["card"] == "clock":
        for key, choices in panel_boards.DIALS.items():
            if opts.get(key) == choices[0]:
                del opts[key]
        for key in ("twelve", "hide_date", "hide_border", "seconds"):
            if opts.get(key) is False:
                del opts[key]
    if room["card"] == "gauge" and opts.get("needle") is False:
        del opts["needle"]
    for key in ("hours", "zoom"):
        if key in opts:
            value = opts[key]
            if (
                type(value) not in (int, float)
                or not 0 <= value <= 24
                or int(value) != value
            ):
                raise ValueError
            opts[key] = int(value)
    if room["card"] in panel_boards.STACKS and opts.get("hours") == 6:
        del opts["hours"]
    if opts.get("clock") is False:
        del opts["clock"]
    if "children" in opts:
        children = opts["children"]
        opts["children"] = {row["entity"]: row["kind"] for row in children}
        if len(opts["children"]) != len(children):
            raise ValueError
        if not children:
            del opts["children"]
    if room["card"] in ("conditional", "entity-filter"):
        for key in ("state", "above", "below"):
            if key in opts and not opts[key].strip():
                del opts[key]
        if opts.pop("invert", False) and "state" in opts:
            opts["state_not"] = opts.pop("state")
        if opts.get("content_layout") == "entities":
            opts.pop("content_layout")
        if opts.get("rules"):
            opts["rules"] = [
                {
                    k: v
                    for k, v in rule.items()
                    if k != "attribute" or v not in (None, "", "state")
                }
                for rule in opts["rules"]
            ]
        for key in ("rules", "match_any"):
            if not opts.get(key):
                opts.pop(key, None)
    if "positions" in opts:
        positions = {}
        for item in opts["positions"]:
            key = item["entity"]
            if key in positions:
                raise ValueError
            positions[key] = [item["x"], item["y"]]
        opts["positions"] = positions
    room["settings"] = panel_boards.validate(
        {**room, "settings": opts}, room["entities"]
    )["settings"]

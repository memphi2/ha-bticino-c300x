"""Page card settings through the Home Assistant page settings form."""

import pytest

from custom_components.bticino_c300x import panel_card_flow

ZONES = ("America/New_York", "Europe/Berlin")


def round_trip(kind, values, entities=("sensor.demo",), settings=None):
    room = {"card": kind, "settings": settings or {}, "entities": list(entities)}
    panel_card_flow.save(room, panel_card_flow.form(room, None, ZONES)(values))
    return room["settings"], panel_card_flow.form(room, None, ZONES)({})


@pytest.mark.parametrize(
    ("kind", "values", "saved"),
    [
        ("clock", {"analog": True}, {"analog": True}),
        (
            "clock",
            {"analog": False, "seconds": True, "time_zone": "America/New_York"},
            {"analog": False, "seconds": True, "time_zone": "America/New_York"},
        ),
        (
            "clock",
            {"analog": True, "ticks": "quarter", "face": "roman", "hide_border": True},
            {"analog": True, "ticks": "quarter", "face": "roman", "hide_border": True},
        ),
        (
            "clock",
            {"analog": False, "twelve": True, "hide_date": True},
            {"analog": False, "twelve": True, "hide_date": True},
        ),
        (
            "statistic",
            {"aggregate": "change", "hours": 12},
            {"aggregate": "change", "hours": 12},
        ),
        (
            "statistics-graph",
            {"aggregate": "change", "hours": 8, "bars": True},
            {"aggregate": "change", "hours": 8, "bars": True},
        ),
        (
            "entity-filter",
            {"rules": [{"operator": "at_most", "attribute": "battery_level", "value": "20"}]},
            {"rules": [{"operator": "at_most", "attribute": "battery_level", "value": "20"}]},
        ),
        (
            "glance",
            {"show_icon": False, "show_state": True, "show_name": False},
            {"show_icon": False, "show_name": False},
        ),
    ],
)
def test_page_card_settings_round_trip(kind, values, saved):
    settings, shown = round_trip(kind, values, settings={"analog": values.get("analog")})
    assert settings == saved
    # Optional fields only suggest the saved value.
    assert shown.items() >= {k: v for k, v in values.items() if k != "time_zone"}.items()


def test_statistic_defaults():
    assert round_trip("statistic", {})[1] == {"aggregate": "mean", "hours": 24}
    assert round_trip("statistics-graph", {})[1] == {
        "aggregate": "auto",
        "hours": 24,
        "bars": False,
    }


def test_clock_defaults_are_not_stored():
    settings, shown = round_trip("clock", {}, ())
    assert settings == {"analog": False}
    assert shown == {
        "analog": False,
        "twelve": False,
        "hide_date": False,
        "seconds": False,
    }
    settings, shown = round_trip("clock", {}, (), {"analog": True})
    assert settings == {"analog": True}
    assert shown == {
        "analog": True,
        "hide_border": False,
        "seconds": False,
        "ticks": "minute",
        "face": "plain",
    }


def test_clock_form_offers_only_the_options_of_its_style():
    room = {"card": "clock", "settings": {"face": "roman"}, "entities": []}
    digital = panel_card_flow.form(room, None, ZONES)({"analog": True, "hide_date": True})
    # The analog clock draws no date; its own options appear after the switch.
    assert panel_card_flow.restyled(room, digital)
    panel_card_flow.save(room, digital)
    analog = panel_card_flow.form(room, None, ZONES)
    assert not {"twelve", "hide_date"} & set(analog.schema)
    submitted = analog({"hide_border": True})
    assert not panel_card_flow.restyled(room, submitted)
    panel_card_flow.save(room, submitted)
    assert room["settings"] == {
        "analog": True,
        "hide_date": True,
        "hide_border": True,
        "face": "roman",
    }


def test_stack_settings_round_trip():
    settings, shown = round_trip(
        "vertical-stack",
        {
            "clock": True,
            "hours": 12,
            "children": [{"entity": "sensor.demo", "kind": "history-graph"}],
        },
    )
    assert settings == {
        "clock": True,
        "hours": 12,
        "children": {"sensor.demo": "history-graph"},
    }
    assert shown["children"] == [{"entity": "sensor.demo", "kind": "history-graph"}]
    assert round_trip("grid", {"clock": False, "hours": 6})[0] == {}
    room = {"card": "grid", "settings": {}, "entities": ["sensor.demo"]}
    duplicate = [{"entity": "sensor.demo", "kind": "gauge"}] * 2
    with pytest.raises(ValueError):
        panel_card_flow.save(room, {"children": duplicate})
    draft = panel_card_flow.draft(
        [{"name": "Hall", "card": "grid", "entities": ["sensor.demo"], "settings": {}}],
        [{
            "name": "Hall",
            "card": "grid",
            "settings": {"children": {"sensor.demo": "gauge", "sensor.gone": "button"}},
        }],
        {"Hall": "Hall"},
    )
    assert draft[0]["settings"]["children"] == {"sensor.demo": "gauge"}


def test_filter_settings_round_trip():
    settings, shown = round_trip(
        "entity-filter",
        {
            "state": "on, open",
            "invert": True,
            "above": " ",
            "rules": [{"operator": "below", "value": "5"}],
            "match_any": True,
            "content_layout": "glance",
        },
    )
    assert settings == {
        "state_not": "on, open",
        "rules": [{"operator": "below", "value": "5"}],
        "match_any": True,
        "content_layout": "glance",
    }
    assert shown["invert"] is True
    room = {"card": "conditional", "settings": {}, "entities": ["sensor.demo"]}
    values = {"entity": "sensor.demo", "state": "on"}
    panel_card_flow.save(room, panel_card_flow.form(room, None, ZONES)(values))
    assert room["settings"] == {"entity": "sensor.demo", "state": "on"}


def test_picture_glance_keeps_only_its_image():
    room = {"card": "picture-glance", "settings": {}, "entities": ["sensor.demo"]}
    schema = panel_card_flow.form(room, None, ZONES)
    assert set(schema.schema) == {"image"}
    panel_card_flow.save(room, schema({"image": "image.plan"}))
    assert room["settings"] == {"image": "image.plan"}


def test_conditional_page_with_rules_only():
    from homeassistant.core import State

    from custom_components.bticino_c300x import panel_boards, panel_canvas

    pantry, porch = "sensor.pantry_level", "binary_sensor.porch_motion"
    room = {"card": "conditional", "settings": {}, "entities": [pantry, porch]}
    rule = {"entity": porch, "operator": "state", "value": "on"}
    panel_card_flow.save(room, panel_card_flow.form(room, None, ZONES)({"rules": [rule]}))
    assert room["settings"] == {"rules": [rule]}
    # Tests on the page entity still need that entity.
    with pytest.raises(ValueError):
        panel_card_flow.save(room, {"state": "on", "rules": [rule]})
    rooms = {"cellar": {**room, "card": "conditional"}}
    states = {pantry: State(pantry, "3"), porch: State(porch, "off")}
    assert panel_boards.visible_tabs(["lights", "cellar"], rooms, states) == ["lights"]
    states[porch] = State(porch, "on")
    assert panel_boards.visible_tabs(["lights", "cellar"], rooms, states) == [
        "lights",
        "cellar",
    ]
    rows = [(112 + i, k, k, s.state, s) for i, (k, s) in enumerate(states.items())]
    panel_canvas.render(
        "conditional", room["settings"], rows, None, False, {}, None, None, 0, (0, 0), 0
    )

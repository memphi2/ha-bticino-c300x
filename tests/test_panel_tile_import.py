"""Import chosen dashboard cards into the shared tile settings."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import panel_tile_import as tile_import
from custom_components.bticino_c300x.panel_design import Design
from tests.test_ha_dashboard_page import _step
from tests.test_panel_tile_form import TOKEN, _flow

SCRIPT = {
    "action": "perform-action",
    "perform_action": "script.turn_on",
    "target": {"entity_id": "script.party"},
}
VIEW = {
    "title": "Home",
    "sections": [
        {
            "cards": [
                {"type": "tile", "entity": "light.desk", "name": "Desk", "tap_action": {"action": "toggle"}},
                {"type": "vertical-stack", "cards": [
                    {"type": "entity", "entity": "sensor.temp", "attribute": "battery_level"},
                    {"type": "button", "entity": "switch.fan", "show_state": True},
                ]},
                {"type": "picture-entity", "entity": "camera.door", "show_name": True},
                {"type": "light", "entity": "light.hall"},
                {"type": "thermostat", "entity": "climate.office"},
                {"type": "humidifier", "entity": "humidifier.bath"},
                {"type": "tile", "entity": "cover.blind", "tap_action": {
                    "action": "perform-action", "perform_action": "cover.stop_cover",
                    "target": {"entity_id": "cover.blind"},
                }},
                {"type": "tile", "entity": "switch.pump", "hold_action": SCRIPT},
                {"type": "map", "entities": ["device_tracker.phone"]},
                {"type": "button", "entity": "switch.hidden", "show_name": False},
                {"type": "conditional", "cards": [{"type": "tile", "entity": "light.cond"}]},
            ]
        }
    ],
}


class _Dashboard:
    def __init__(self, config):
        self.config = config

    async def async_load(self, force):
        if isinstance(self.config, Exception):
            raise self.config
        return self.config


def _choices(config=None, refused=None):
    return asyncio.run(tile_import.choices(_Dashboard({"views": [config or VIEW]}), refused))


def _by_entity(choices):
    return {card["entity"]: (key, label, card) for key, (label, card) in choices.items()}


def test_supported_cards_become_tiles():
    cards = _by_entity(_choices())
    assert set(cards) == {
        "light.desk", "sensor.temp", "switch.fan", "camera.door", "light.hall",
        "climate.office", "humidifier.bath", "cover.blind", "switch.pump", "switch.hidden",
    }
    assert cards["light.desk"][1] == "Home · 1 · light.desk"
    assert cards["sensor.temp"][2]["state_content"] == ["battery_level"]
    assert cards["switch.fan"][2]["vertical"] and "hide_state" not in cards["switch.fan"][2]
    assert cards["switch.fan"][2]["tap_action"] == "toggle"
    assert cards["camera.door"][2]["show_entity_picture"]
    # A button without its name keeps the icon; a picture never shows one.
    assert cards["switch.hidden"][2]["hide_name"] and "hide_icon" not in cards["switch.hidden"][2]
    assert cards["camera.door"][2]["hide_icon"] and "hide_name" not in cards["camera.door"][2]
    assert cards["light.hall"][2]["features"] == ["light-brightness"]
    assert cards["climate.office"][2]["features"] == ["target-temperature"]
    assert cards["humidifier.bath"][2]["features"] == ["target-humidity"]
    assert cards["light.hall"][1].endswith(" · light")
    # A script on another target is no gesture the panel can run.
    assert cards["switch.pump"][1].endswith("⚠ hold")
    assert cards["cover.blind"][1] == "Home · 8 · cover.blind"


@pytest.mark.parametrize(("source", "expected"), [
    ({"type": "entity-button", "entity": "switch.fan"},
     {"vertical": True, "hide_state": True, "tap_action": "toggle"}),
    ({"type": "media-control", "entity": "media_player.tv"}, {"features": ["media-player-playback"]}),
    ({"type": "todo-list", "entity": "todo.shopping"}, {"features": ["todo-add"]}),
    ({"type": "timer-list", "entity": "timer_list.kitchen"}, {"features": ["none"]}),
    ({"type": "sensor", "entity": "sensor.temp", "graph": "line"}, {"features": "trend-graph"}),
    ({"type": "sensor", "entity": "sensor.temp"}, {"features": "none"}),
    ({"type": "plant-status", "entity": "plant.fern"}, {"features": ["none"]}),
    ({"type": "weather-forecast", "entity": "weather.home"}, {"features": "temperature-forecast"}),
    ({"type": "weather-forecast", "entity": "weather.home", "show_forecast": False}, {"features": "none"}),
    ({"type": "alarm-panel", "entity": "alarm_control_panel.house"},
     {"features": ["alarm-modes"], "alarm_modes": ["armed_home", "armed_away", "disarmed"]}),
    ({"type": "alarm-panel", "entity": "alarm_control_panel.house", "states": ["arm_night", "arm_custom_bypass"]},
     {"alarm_modes": ["armed_night", "armed_custom_bypass", "disarmed"]}),
    ({"type": "button", "entity": "sensor.temp", "show_name": False, "show_icon": False, "show_state": True},
     {"hide_name": True, "hide_icon": True}),
    ({"type": "picture-entity", "entity": "camera.door", "show_name": False, "show_state": False},
     {"hide_name": True, "hide_icon": True, "hide_state": True, "show_entity_picture": True}),
    ({"type": "sensor", "entity": "sensor.temp", "graph": "none", "color": "primary", "unit": "kW"},
     {"features": "none", "color": "primary", "unit": "kW"}),
    ({"type": "sensor", "entity": "sensor.power", "graph": "line", "unit": "W", "hours_to_show": 6,
      "detail": 2, "limits": {"min": -2, "max": 100}},
     {"features": "trend-graph", "graph_detail": "fine", "hours_to_show": 6, "unit": "W",
      "graph_min": -2, "graph_max": 100}),
    # The panel draws at most 24 hours; a longer graph keeps the newest 24.
    ({"type": "sensor", "entity": "sensor.temp", "graph": "line", "hours_to_show": 48},
     {"features": "trend-graph", "hours_to_show": 24}),
    ({"type": "weather-forecast", "entity": "weather.home", "show_current": False, "forecast_type": "twice_daily"},
     {"hide_state": True, "forecast_type": "twice_daily"}),
    ({"type": "weather-forecast", "entity": "weather.home", "forecast_type": "hourly", "round_temperature": True},
     {"forecast_type": "hourly", "round_temperature": True, "state_content": ["temperature", "forecast_summary"]}),
])
def test_each_further_card_type_maps_like_the_sister_project(source, expected):
    choices = _choices({"cards": [{"type": "grid", "cards": [source]}]})
    [(label, card)] = choices.values()
    assert label == f"1 · 1 · {source['entity']} · {source['type']}"
    assert card["type"] == "tile" and card["entity"] == source["entity"]
    assert card.items() >= expected.items()
    assert card["tap_action"] in ("toggle", "more-info")
    merged = tile_import.merge([], choices, list(choices), tile_import.PAGES["favorites"])
    assert [row["entity"] for row in merged] == [source["entity"]]


@pytest.mark.parametrize("source", [
    {"type": "media-control", "entity": "light.desk"},
    {"type": "todo-list", "entity": "sensor.temp"},
    {"type": "timer-list", "entity": "timer.tea"},
    {"type": "sensor", "entity": "sensor.temp", "graph": "bar"},
    {"type": "sensor", "entity": "light.desk"},
    {"type": "plant-status", "entity": "sensor.temp"},
    {"type": "weather-forecast", "entity": "weather.home", "forecast_type": "weekly"},
    {"type": "weather-forecast", "entity": "weather.home", "show_current": False, "show_forecast": False},
    {"type": "alarm-panel", "entity": "alarm_control_panel.house", "states": ["disarm"]},
    {"type": "alarm-panel", "entity": "alarm_control_panel.house", "states": ["arm_invalid"]},
    {"type": "entity-button", "entity": "switch.fan", "show_name": "off"},
    # A button without name, icon and state would leave an empty tile.
    {"type": "button", "entity": "light.desk", "show_name": False, "show_icon": False},
    {"type": "sensor", "entity": "sensor.temp", "graph": "line", "limits": {"min": 100, "max": 10}},
    {"type": "sensor", "entity": "sensor.temp", "graph": "line", "limits": {"bogus": 10}},
    {"type": "sensor", "entity": "sensor.temp", "graph": "line", "hours_to_show": 0},
    {"type": "sensor", "entity": "sensor.temp", "graph": "line", "detail": 0},
])
def test_further_card_types_with_other_targets_or_fields_are_skipped(source):
    assert _choices({"cards": [source]}) == {}


def test_further_card_types_check_gestures_like_tiles():
    source = {"type": "media-control", "entity": "media_player.tv", "hold_action": SCRIPT}
    choices = _choices({"cards": [{"type": "vertical-stack", "cards": [source]}]})
    [(label, card)] = choices.values()
    assert label.endswith("· media-control ⚠ hold, icon_hold")
    with pytest.raises(ValueError):
        tile_import.merge([], choices, list(choices), tile_import.PAGES["favorites"])
    [row] = tile_import.merge(
        [], choices, list(choices), tile_import.PAGES["favorites"], disable_unsupported=True
    )
    assert row["hold_action"] == row["icon_hold_action"] == "none"


def test_unreadable_dashboards_offer_nothing():
    for config in (HomeAssistantError(), None, {"views": "x"}):
        assert asyncio.run(tile_import.choices(_Dashboard(config))) == {}


def test_merge_is_atomic_and_needs_consent_to_disable():
    choices = _choices()
    cards = _by_entity(choices)
    current = [{"entity": "light.desk", "name": "Old"}, {"entity": "light.other", "width": 6}]
    pump = cards["switch.pump"][0]
    for selected in ([], ["missing"], [pump], [cards["light.desk"][0], pump]):
        try:
            tile_import.merge(current, choices, selected, tile_import.PAGES["favorites"])
        except ValueError:
            continue
        raise AssertionError(selected)
    merged = tile_import.merge(
        current, choices, [cards["light.desk"][0], pump], tile_import.PAGES["favorites"],
        disable_unsupported=True,
    )
    assert merged == [
        {"entity": "light.other", "width": 6},
        {"entity": "light.desk", "name": "Desk", "tap_action": "toggle"},
        {"entity": "switch.pump", "hold_action": "none"},
    ]


def _import_flow(monkeypatch, **options):
    entry, flow = _flow(monkeypatch, **options)
    flow.hass.data[LOVELACE_DATA] = SimpleNamespace(
        dashboards={None: _Dashboard({"views": [VIEW]}), "empty": _Dashboard({"views": []})}
    )
    return entry, flow


def _open_import(flow, dashboard="/"):
    """Choose a dashboard in the Smart Home form and submit it."""
    schema = _step(flow, "panel_pages")["data_schema"]
    return _step(flow, "panel_pages", schema({"import_tiles": {"dashboard": dashboard}}))


def _cards(form):
    return {o["label"]: o["value"] for o in form["data_schema"].schema["tiles"].config["options"]}


def _editor_values(form):
    return form["data_schema"].schema["pages"].config["editor"]["values"]


def test_import_fills_the_smart_home_form_and_saves_with_it(monkeypatch):
    entry, flow = _import_flow(monkeypatch, smart_home_tiles=[{"entity": "light.hall", "name": "Kept"}])
    section = _step(flow, "panel_pages")["data_schema"].schema["import_tiles"]
    assert section.options["collapsed"]
    fields = {str(k): v for k, v in section.schema.schema.items()}
    assert fields["dashboard"].config["options"] == ["/", "/empty"]
    empty = _open_import(flow, "/empty")
    assert (empty["step_id"], empty["errors"]) == ("panel_pages", {"base": "tile_empty"})
    assert not empty["data_schema"].schema["import_tiles"].options["collapsed"]
    form = _open_import(flow)
    assert form["step_id"] == "tile_import"
    desk = next(v for k, v in _cards(form).items() if k.endswith("light.desk"))
    # Nothing chosen: back to the form without an import.
    assert _step(flow, "tile_import", {"tiles": []})["step_id"] == "panel_pages"
    assert [t["entity"] for t in flow._area_options["smart_home_tiles"]] == ["light.hall"]
    form = _open_import(flow)
    pages = _step(flow, "tile_import", {"tiles": [desk]})
    assert pages["step_id"] == "panel_pages"
    assert list(_editor_values(pages)) == ["light.hall", "light.desk"]
    assert entry.options["smart_home_tiles"] == [{"entity": "light.hall", "name": "Kept"}]
    assert _step(flow, "panel_pages", pages["data_schema"]({}))["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [
        {"entity": "light.hall", "name": "Kept"},
        {"entity": "light.desk", "name": "Desk", "tap_action": "toggle"},
    ]
    assert Design(flow.hass, entry, False, ({}, {})).item("light.desk")["name"] == "Desk"


def test_refused_gestures_are_marked_and_only_imported_disabled(monkeypatch):
    entry, flow = _import_flow(monkeypatch)
    blind = _cards(_open_import(flow))["Home · 8 · cover.blind ⚠ tap"]
    assert _step(flow, "tile_import", {"tiles": [blind]})["errors"] == {"base": "tile_import_invalid"}
    pages = _step(flow, "tile_import", {"tiles": [blind], "disable_unsupported": True})
    assert _editor_values(pages)["cover.blind"]["tap_action"] == "none"
    assert "smart_home_tiles" not in entry.options
    # Once the shade can stop, the same card imports unchanged.
    flow.hass.states["cover.blind"] = State("cover.blind", "open", {"supported_features": 11})
    form = _open_import(flow)
    pages = _step(flow, "tile_import", {"tiles": [_cards(form)["Home · 8 · cover.blind"]]})
    assert _editor_values(pages)["cover.blind"]["tap_action"] == "stop_cover"
    assert _step(flow, "panel_pages", pages["data_schema"]({}))["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [{"entity": "cover.blind", "tap_action": "stop_cover"}]


def test_refused_gestures_follow_the_tile_script_grant():
    card = {"type": "tile", "entity": "light.desk", "tap_action": TOKEN}
    granted = set()

    def refused(item):
        return [] if TOKEN in granted else ["tap_action"]

    assert tile_import.unsupported(card, refused) == ["tap_action"]
    granted.add(TOKEN)
    assert tile_import.unsupported(card, refused) == []


def test_import_without_dashboards_or_after_a_wall_edit(monkeypatch):
    entry, flow = _flow(monkeypatch)
    flow.hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={})
    assert "import_tiles" not in _step(flow, "panel_pages")["data_schema"].schema
    entry, flow = _import_flow(monkeypatch)
    form = _open_import(flow)
    entry.options["smart_home_tiles"] = [{"entity": "light.desk", "name": "Wall"}]
    desk = next(v for k, v in _cards(form).items() if k.endswith("light.desk"))
    assert _step(flow, "tile_import", {"tiles": [desk]})["reason"] == "panel_tiles_changed"
    entry, flow = _import_flow(monkeypatch)
    form = _open_import(flow)
    pages = _step(flow, "tile_import", {"tiles": [desk]})
    entry.options["smart_home_tiles"] = [{"entity": "light.desk", "name": "Wall"}]
    assert _step(flow, "panel_pages", pages["data_schema"]({}))["reason"] == "panel_tiles_changed"
    assert entry.options["smart_home_tiles"] == [{"entity": "light.desk", "name": "Wall"}]


def test_import_description_names_every_imported_card():
    import json
    from pathlib import Path

    from custom_components.bticino_c300x.panel_tile_import import CARD_TYPES

    strings = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x/strings.json"
    section = json.loads(strings.read_text(encoding="utf-8"))["options"]["step"][
        "panel_pages"
    ]["sections"]["import_tiles"]
    # The legacy entity-button card is a button card.
    words = {"tile": "tiles", "todo-list": "to-do list", "entity-button": "button"}
    for kind in CARD_TYPES:
        assert words.get(kind, kind.replace("-", " ")) in section["description"], kind

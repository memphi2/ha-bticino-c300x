"""Exercise the monitor's page order and tile settings together."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import config_validation as cv

from custom_components.bticino_c300x import config_flow_panel_order as order
from custom_components.bticino_c300x import panel_pages
from custom_components.bticino_c300x.schema_compat import vol
from tests.test_display_mode_options import _monitor
from tests.test_ha_dashboard_page import _options_flow, _step


def _flow(monkeypatch, **options):
    entry = _monitor(
        display_mode="app",
        smart_home_pages={
            "favorites": ["light.desk"], "lights": ["light.desk"], "cameras": ["camera.promo"],
        },
        smart_home_rooms=[{"name": "Office", "entities": ["sensor.temp"], "position": 2}],
        **options,
    )
    flow = _options_flow(entry)
    flow.hass.states = {}
    flow.hass.config.language = "en"
    monkeypatch.setattr(order.translation, "async_get_translations", AsyncMock(return_value={
        "component.bticino_c300x.selector.panel_tabs.options.cameras": "TV and cameras",
    }))
    return entry, flow


def test_only_missing_pages_offered_and_tiles_editable(monkeypatch):
    style = [{"entity": "light.desk", "width": 6}]
    entry, flow = _flow(monkeypatch, smart_home_tiles=style)
    schema = _step(flow, "panel_pages")["data_schema"]
    assert vol.to_field_list(schema, custom_serializer=cv.custom_serializer)
    fields = schema.schema["pages"].config["add"]["object"]["fields"]
    choices = fields["name"]["selector"]["select"]
    assert choices["custom_value"]
    assert set(choices["options"]) == {"climate", "shades", "more", "alarm", "energy"}
    data = schema({})
    rows = data["pages"]
    assert rows[3]["name"] == "TV and cameras"
    assert rows[3]["video"]["video_items"] == ["camera.promo"]
    assert rows[1]["room_0"]["room_0_items"] == ["sensor.temp"]
    rows[3]["video"]["video_items"].append("camera.garden")
    rows.insert(0, rows.pop(3))
    rows.append({"name": "climate"})
    rows.append({"name": "energy"})
    add = _step(flow, "panel_pages", schema(data))
    assert list(add["data_schema"].schema) == ["entities"]
    review = _step(flow, "panel_add", {"entities": ["climate.office"]})
    assert review["data_schema"].schema["pages"].config["definitions"]["climate"]["expanded"]
    assert "climate" not in entry.options["smart_home_pages"]
    assert _step(flow, "panel_pages", review["data_schema"]({}))["step_id"] == "display"
    saved = _step(flow, "panel_pages")["data_schema"]({})["pages"]
    assert saved[0]["name"] == "TV and cameras"
    assert saved[0]["video"]["video_items"] == ["camera.promo", "camera.garden"]
    assert [r["name"] for r in saved[-2:]] == ["climate", "energy"]
    assert entry.options["smart_home_tiles"] == style


def test_repeated_page_or_wrong_entity_is_not_saved(monkeypatch):
    entry, flow = _flow(monkeypatch)
    before = dict(entry.options)
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"].append({"name": "lights"})
    assert _step(flow, "panel_pages", data)["errors"]["pages"] == "panel_page_name"
    data["pages"][-1] = {"name": "climate"}
    assert _step(flow, "panel_pages", data)["step_id"] == "panel_add"
    assert _step(flow, "panel_add", {"entities": ["light.desk"]})["errors"]["entities"] == "panel_items"
    assert entry.options == before


def test_automatic_alarm_is_not_pinned_by_reordering(monkeypatch):
    entry, flow = _flow(monkeypatch)
    entry.options["smart_home_pages"]["favorites"].append("alarm_control_panel.house")
    data = _step(flow, "panel_pages")["data_schema"]({})
    rows = data["pages"]
    assert next(r for r in rows if r["name"] == "alarm")["security"]["security_items"] == ["alarm_control_panel.house"]
    rows.reverse()
    assert _step(flow, "panel_pages", data)["step_id"] == "display"
    assert "alarm" not in entry.options["smart_home_pages"]


def test_wall_edit_during_page_form_is_not_overwritten(monkeypatch):
    entry, flow = _flow(monkeypatch)
    data = _step(flow, "panel_pages")["data_schema"]({})
    entry.options["smart_home_pages"]["cameras"] = ["camera.other"]
    assert _step(flow, "panel_pages", data)["reason"] == "panel_tiles_changed"


def test_rename_redirects_tile_and_icon_gestures(monkeypatch):
    style = {
        "entity": "light.desk", "tap_action": "navigate:room:Office",
        "icon_hold_action": "navigate:room:Office", "double_tap_action": "navigate:lights",
    }
    entry, flow = _flow(monkeypatch, smart_home_tiles=[style])
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"][1]["room_0"]["room_0_title"] = "Study"
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [
        {**style, "tap_action": "navigate:room:Study", "icon_hold_action": "navigate:room:Study"}
    ]
    assert style["tap_action"] == "navigate:room:Office"


def test_expand_pages_in_display_order_and_reorder_without_crossing_entities(monkeypatch):
    entry, flow = _flow(monkeypatch)
    thresholds = {"yellow": 30, "red": 60}
    entry.options["smart_home_rooms"][0].update(card="gauge", settings=thresholds.copy())
    form = _step(flow, "panel_pages")
    schema = form["data_schema"]
    assert form["description_placeholders"]["room_0"] == "Office"
    definitions = schema.schema["pages"].config["definitions"]
    assert [d["key"] for d in definitions.values()] == ["favorites", "room_0", "lights", "video", "visitors"]
    assert not any(d["expanded"] for d in definitions.values())
    data = schema({})
    room = data["pages"][1]["room_0"]
    video = data["pages"][3]["video"]
    assert room["room_0_items"] == ["sensor.temp"]
    assert video["video_items"] == ["camera.promo"]
    video["video_items"].append("camera.new")
    room["room_0_items"] = ["sensor.new"]
    room["room_0_title"] = "Study"
    data["pages"].reverse()
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    assert entry.options["smart_home_rooms"][0]["name"] == "Study"
    assert entry.options["smart_home_rooms"][0]["settings"] == thresholds
    assert entry.options["smart_home_rooms"][0]["entities"] == ["sensor.new"]
    assert entry.options["smart_home_pages"]["cameras"] == ["camera.promo", "camera.new"]
    assert entry.options["smart_home_pages"]["lights"] == ["light.desk"]


@pytest.mark.parametrize(
    ("count", "sizes"),
    [(0, [0]), (5, [5]), (16, [16]), (17, [16, 1]), (33, [16, 16, 1])],
)
def test_add_room_populates_tiles_and_keeps_edits(monkeypatch, count, sizes):
    entry = _monitor(display_mode="app")
    flow = _options_flow(entry)
    flow.hass.states = {}
    flow.hass.config.language = "en"
    monkeypatch.setattr(order.translation, "async_get_translations", AsyncMock(return_value={}))
    area = SimpleNamespace(name="Study")
    monkeypatch.setattr(
        order.area_registry,
        "async_get",
        lambda _: SimpleNamespace(async_get_area=lambda _: area),
    )

    def entity(key, **overrides):
        return SimpleNamespace(
            **(
                {
                    "entity_id": key,
                    "domain": key.split(".")[0],
                    "area_id": "study",
                    "disabled_by": None,
                    "hidden_by": None,
                    "entity_category": None,
                }
                | overrides
            )
        )

    keys = [f"light.study_{i:02}" for i in range(count)]
    records = [entity(k) for k in reversed(keys)] + [
        entity("camera.front"),
        entity("sensor.hidden", hidden_by="user"),
        entity("light.disabled", disabled_by="user"),
        entity("sensor.diagnostic", entity_category="diagnostic"),
        entity("switch.other", area_id="elsewhere"),
    ]
    monkeypatch.setattr(
        panel_pages.er,
        "async_get",
        lambda _: SimpleNamespace(entities={r.entity_id: r for r in records}),
    )
    schema = _step(flow, "panel_pages")["data_schema"]
    result = _step(flow, "panel_pages", schema({"add_room": ["study"]}))
    assert result["step_id"] == "panel_pages"
    form = result["data_schema"]
    data = form({})
    groups = [
        row[key][key + "_items"]
        for row in data["pages"]
        for key in row if key.startswith("room_")
    ]
    assert list(map(len, groups)) == sizes
    assert [key for group in groups for key in group] == keys
    assert not entry.options.get("smart_home_rooms")
    if count:
        groups[0].pop()
        keys.pop(min(16, count) - 1)
    assert _step(flow, "panel_pages", form(data))["step_id"] == "display"
    assert [key for room in entry.options["smart_home_rooms"] for key in room["entities"]] == keys


def test_energy_views_are_chosen_on_the_energy_page(monkeypatch):
    entry, flow = _flow(monkeypatch, smart_home_power=True)
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    row = next(r for r in data["pages"] if r["name"] == "energy")
    assert row["energy"]["smart_home_energy_start"] == "overview"
    assert all(row["energy"][f"smart_home_energy_{v}"] for v in ("profile", "flow"))
    row["energy"]["smart_home_energy_start"] = "flow"
    row["energy"]["smart_home_energy_profile"] = False
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    assert entry.options["smart_home_energy_start"] == "flow"
    assert entry.options["smart_home_energy_profile"] is False
    row = next(
        r
        for r in _step(flow, "panel_pages")["data_schema"]({})["pages"]
        if r["name"] == "energy"
    )
    assert row["energy"]["smart_home_energy_start"] == "flow"
    assert row["energy"]["smart_home_energy_profile"] is False


def test_area_page_turns_into_a_time_page_without_its_suggestions(monkeypatch):
    entry = _monitor(
        display_mode="app",
        smart_home_rooms=[{"name": "Study", "area": "study", "entities": []}],
    )
    flow = _options_flow(entry)
    flow.hass.states = {}
    flow.hass.config.language = "en"
    monkeypatch.setattr(order.translation, "async_get_translations", AsyncMock(return_value={}))
    record = SimpleNamespace(
        entity_id="light.study", domain="light", area_id="study",
        disabled_by=None, hidden_by=None, entity_category=None,
    )
    monkeypatch.setattr(
        panel_pages.er,
        "async_get",
        lambda _: SimpleNamespace(entities={"light.study": record}),
    )
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    row = next(r for r in data["pages"] if "room_0" in r)["room_0"]
    assert row["room_0_items"] == ["light.study"]
    row["room_0_layout"]["card"] = "clock"
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    room = entry.options["smart_home_rooms"][0]
    assert (room["card"], room["entities"], "area" in room) == ("clock", [], False)

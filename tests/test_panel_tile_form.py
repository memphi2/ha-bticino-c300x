"""The tile settings in the Smart Home form share the wall editor's per-entity settings."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State
from homeassistant.helpers import config_validation as cv

from custom_components.bticino_c300x import config_flow_panel_order as order
from custom_components.bticino_c300x import config_flow_panel_tiles as tile_form
from custom_components.bticino_c300x import panel_scripts, panel_tiles
from custom_components.bticino_c300x.panel_design import Design
from custom_components.bticino_c300x.schema_compat import vol
from tests.test_display_mode_options import _monitor
from tests.test_ha_dashboard_page import _options_flow, _step

GRANT = {"tile": "light.desk", "label": "Party", "script": "script.party"}
TOKEN = "script:" + panel_scripts.action_key(GRANT)


def _flow(monkeypatch, **options):
    entry = _monitor(
        **{
            "display_mode": "app",
            "smart_home_pages": {"favorites": ["light.desk", "cover.blind"]},
            "smart_home_rooms": [{"name": "Office", "entities": ["sensor.temp"], "position": 2}],
            **options,
        }
    )
    flow = _options_flow(entry)
    flow.hass.states = {
        "light.desk": State("light.desk", "on"),
        "cover.blind": State("cover.blind", "open", {"supported_features": 3}),
    }
    flow.hass.config.language = "en"
    monkeypatch.setattr(order.translation, "async_get_translations", AsyncMock(return_value={
        "component.bticino_c300x.selector.panel_gesture.options.toggle": "Toggle",
    }))
    return entry, flow


def _editor(form):
    return form["data_schema"].schema["pages"].config["editor"]


def _gestures(form):
    fields = _editor(form)["fields"]
    return {o["value"]: o["label"] for o in fields["tap_action"]["selector"]["select"]["options"]}


def _edit(flow, edits):
    """Open the Smart Home form and set tile settings in the page rows."""
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    for entity, settings in edits.items():
        row = next(
            r for r in data["pages"]
            if any(entity in v.get(k + "_items", ()) for k, v in r.items() if isinstance(v, dict))
        )
        row.setdefault("tile_edits", {})[entity] = settings
    return schema(data)


def _save(flow, edits):
    return _step(flow, "panel_pages", _edit(flow, edits))


def test_display_menu_offers_one_smart_home_form(monkeypatch):
    _, flow = _flow(monkeypatch)
    menu = _step(flow, "display")["menu_options"]
    assert "panel_pages" in menu
    assert not {"panel_tiles", "tile_dashboard", "access"} & set(menu)
    schema = _step(flow, "panel_pages")["data_schema"]
    shown = [k for k in map(str, schema.schema) if k in ("smart_home_access", "pages", "scripts")]
    assert shown == ["smart_home_access", "pages", "scripts"]


def test_form_and_wall_editor_share_one_entry_per_entity(monkeypatch):
    raw = {
        "entity": "light.desk",
        "grid_options": {"columns": 6},
        "tap_action": {"action": "toggle"},
    }
    entry, flow = _flow(monkeypatch, smart_home_tiles=[raw])
    form = _step(flow, "panel_pages")
    assert vol.to_field_list(form["data_schema"], custom_serializer=cv.custom_serializer)
    shown = _editor(form)["values"]
    assert shown == {"light.desk": panel_tiles.editable(raw)}
    assert panel_tiles.editable(raw) == {"entity": "light.desk", "width": 6, "tap_action": "toggle"}
    # Untouched entries keep their saved representation.
    assert _save(flow, {"light.desk": {"width": 6, "tap_action": "toggle"}})["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [raw]
    edited = {"light.desk": {"width": 6, "tap_action": "toggle", "name": "Desk"}, "cover.blind": {"tap_action": "open_cover"}}
    assert _save(flow, edited)["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [{**v, "entity": k} for k, v in edited.items()]
    wall = Design(flow.hass, entry, False, ({}, {}))
    assert wall.item("light.desk") == {"entity": "light.desk", **edited["light.desk"]}
    assert wall.item("cover.blind") == {"entity": "cover.blind", **edited["cover.blind"]}
    assert _save(flow, {"light.desk": {}, "cover.blind": {}})["step_id"] == "display"
    assert "smart_home_tiles" not in entry.options


def test_a_tile_edit_is_saved_when_the_form_is_submitted(monkeypatch):
    entry, flow = _flow(monkeypatch)
    data = _edit(flow, {"light.desk": {"name": "Desk"}})
    assert "smart_home_tiles" not in entry.options
    assert _step(flow, "panel_pages", data)["step_id"] == "display"
    # Saved at once, not when the dialog ends.
    assert entry.options["smart_home_tiles"] == [{"entity": "light.desk", "name": "Desk"}]
    assert flow._panel_draft is None


def test_one_entity_has_one_tile_on_every_page(monkeypatch):
    _, flow = _flow(monkeypatch)
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"][0]["tile_edits"] = {"sensor.temp": {"name": "Elsewhere"}}
    with pytest.raises(vol.Invalid):
        schema(data)
    data["pages"][0]["tile_edits"] = {"light.desk": {"entity": "light.other"}}
    with pytest.raises(vol.Invalid):
        schema(data)


def test_gesture_targets_are_pages_and_granted_scripts(monkeypatch):
    entry, flow = _flow(monkeypatch, smart_home_tile_scripts=[GRANT])
    form = _step(flow, "panel_pages")
    gestures = _gestures(form)
    assert gestures["toggle"] == "Toggle"
    assert gestures["navigate:room:Office"] == "→ Office"
    assert gestures[TOKEN] == "light.desk / Party"
    assert "assist" not in gestures
    assert _editor(form)["scripts"] == {TOKEN: "light.desk"}
    assert _save(flow, {"light.desk": {"hold_action": TOKEN}})["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [{"entity": "light.desk", "hold_action": TOKEN}]


def test_script_gesture_needs_a_grant_for_this_tile(monkeypatch):
    other = {**GRANT, "tile": "cover.blind"}
    entry, flow = _flow(monkeypatch, smart_home_tile_scripts=[other])
    before = dict(entry.options)
    for token in (TOKEN, "script:" + panel_scripts.action_key(other)):
        result = _save(flow, {"light.desk": {"tap_action": token}})
        assert result["errors"] == {"base": "tile_settings"}
    assert entry.options == before


def test_service_gesture_needs_the_entity_feature(monkeypatch):
    entry, flow = _flow(monkeypatch)
    result = _save(flow, {"cover.blind": {"tap_action": "stop_cover"}})
    assert result["errors"] == {"base": "tile_settings"}
    assert "smart_home_tiles" not in entry.options
    flow.hass.states["cover.blind"] = State("cover.blind", "open", {"supported_features": 11})
    assert _save(flow, {"cover.blind": {"tap_action": "stop_cover"}})["step_id"] == "display"


def test_saved_gesture_stays_while_its_entity_is_unavailable(monkeypatch):
    saved = {"entity": "cover.blind", "tap_action": "stop_cover", "hold_action": TOKEN}
    entry, flow = _flow(monkeypatch, smart_home_tiles=[saved])
    flow.hass.states["cover.blind"] = State("cover.blind", "unavailable")
    settings = {k: v for k, v in saved.items() if k != "entity"}
    assert _save(flow, {"cover.blind": {**settings, "name": "Blind"}})["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [{**saved, "name": "Blind"}]
    assert _gestures(_step(flow, "panel_pages"))[TOKEN] == "⚠ " + TOKEN


def test_assist_gesture_needs_a_satellite(monkeypatch):
    _, flow = _flow(monkeypatch)
    assert _save(flow, {"light.desk": {"tap_action": "assist"}})["errors"] == {"base": "tile_settings"}
    monkeypatch.setattr(tile_form, "panel_satellite", lambda _: SimpleNamespace())
    assert "assist" in _gestures(_step(flow, "panel_pages"))
    assert _save(flow, {"light.desk": {"tap_action": "assist"}})["step_id"] == "display"


def test_invalid_tile_and_concurrent_wall_edit_are_not_saved(monkeypatch):
    entry, flow = _flow(monkeypatch)
    assert _save(flow, {"light.desk": {"width": 13}})["errors"] == {"base": "tile_settings"}
    data = _edit(flow, {"light.desk": {"name": "Form"}})
    # The wall editor saves while the form is open.
    entry.options["smart_home_tiles"] = [{"entity": "light.desk", "name": "Wall"}]
    result = _step(flow, "panel_pages", data)
    assert result["reason"] == "panel_tiles_changed"
    assert entry.options["smart_home_tiles"] == [{"entity": "light.desk", "name": "Wall"}]


def test_page_target_chosen_in_the_form_follows_a_rename(monkeypatch):
    entry, flow = _flow(monkeypatch)
    assert _save(flow, {"light.desk": {"tap_action": "navigate:room:Office"}})["step_id"] == "display"
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    row = next(r for r in data["pages"] if "room_0" in r)
    row["room_0"]["room_0_title"] = "Study"
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [{"entity": "light.desk", "tap_action": "navigate:room:Study"}]


def test_a_refused_tile_edit_stays_in_the_form(monkeypatch):
    entry, flow = _flow(monkeypatch)
    result = _save(flow, {"light.desk": {"tap_action": TOKEN, "name": "Desk"}})
    assert result["errors"] == {"base": "tile_settings"}
    rows = result["data_schema"]({})["pages"]
    assert rows[0]["tile_edits"] == {"light.desk": {"tap_action": TOKEN, "name": "Desk"}}
    rows[0]["tile_edits"]["light.desk"].pop("tap_action")
    assert _step(flow, "panel_pages", result["data_schema"]({"pages": rows}))["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [{"entity": "light.desk", "name": "Desk"}]


@pytest.mark.parametrize("saved", [[], [{"entity": "cover.blind", "name": "Blind"}]])
def test_a_page_target_edited_with_a_rename_follows_it(monkeypatch, saved):
    entry, flow = _flow(monkeypatch, **({"smart_home_tiles": saved} if saved else {}))
    data = _edit(flow, {"light.desk": {"tap_action": "navigate:room:Office"}})
    row = next(r for r in data["pages"] if "room_0" in r)
    row["room_0"]["room_0_title"] = "Study"
    assert _step(flow, "panel_pages", data)["step_id"] == "display"
    assert entry.options["smart_home_tiles"] == [
        *saved, {"entity": "light.desk", "tap_action": "navigate:room:Study"},
    ]


def test_a_tile_hiding_name_icon_and_state_gets_its_own_error(monkeypatch):
    entry, flow = _flow(monkeypatch)
    hidden = {"hide_name": True, "hide_icon": True, "hide_state": True}
    assert _save(flow, {"light.desk": hidden})["errors"] == {"base": "tile_blank"}
    assert "smart_home_tiles" not in entry.options
    assert _save(flow, {"light.desk": {**hidden, "hide_state": False}})["step_id"] == "display"


def test_a_saved_picture_only_camera_tile_does_not_block_other_edits(monkeypatch):
    camera = {"entity": "camera.door", "hide_name": True, "hide_icon": True, "hide_state": True}
    entry, flow = _flow(
        monkeypatch,
        smart_home_rooms=[{"name": "Door", "entities": ["camera.door"], "position": 2}],
        smart_home_tiles=[camera],
    )
    flow.hass.states["camera.door"] = State("camera.door", "idle")
    assert panel_tiles.validate([camera], {"camera"})
    assert _save(flow, {"light.desk": {"name": "Desk"}})["step_id"] == "display"

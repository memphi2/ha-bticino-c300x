"""The Display selector owns the shortcuts and renderer activation together."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x import dashboard_pairing
from custom_components.bticino_c300x.const import (
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_HA_DASHBOARD_PAGE,
)
from custom_components.bticino_c300x.display_mode import display_mode
from custom_components.bticino_c300x.smart_home import LISTEN
from tests.test_ha_dashboard_page import (
    ON,
    TOUCH,
    _addresses,
    _entry,
    _options_flow,
    _step,
)


def _monitor(**options):
    entry = _entry(**options)
    entry.runtime_data.smart_home = object()
    return entry


@pytest.mark.parametrize(("settings", "expected"), [
    ({}, "app"),
    ({CONF_HA_DASHBOARD_PAGE: ON}, "renderer"),
    ({CONF_HA_DASHBOARD_PAGE: ON, LISTEN: True}, "app"),
    ({"display_mode": "qml", CONF_HA_DASHBOARD_PAGE: ON, LISTEN: True}, "qml"),
])
def test_mode_selector_reads_existing_destination_without_writing(settings, expected):
    entry = _monitor(**settings)
    before = dict(entry.options)
    flow = _options_flow(entry)
    form = _step(flow, "display_mode")
    schema = form["data_schema"]
    assert schema({}) == {"display_mode": expected}
    assert schema.schema["display_mode"].config["options"] == ["app", "qml", "renderer"]
    assert entry.options == before


def test_panel_without_live_camera_offers_app_but_not_renderer():
    entry = _monitor(capabilities={"display": {"live_camera": False}, "smart_home_panel": True})
    form = _step(_options_flow(entry), "display_mode")["data_schema"]
    assert form.schema["display_mode"].config["options"] == ["app", "qml"]
    assert form({}) == {"display_mode": "app"}


@pytest.mark.parametrize("mode", ["app", "renderer"])
def test_alarm_panel_can_be_repaired_without_replacing_qml_shortcut(mode):
    entry = _monitor(display_mode=mode, alarm_page_entity_id="button.light")
    flow = _options_flow(entry)
    assert "dashboard_alarm" in _step(flow, "display")["menu_options"]
    schema = _step(flow, "dashboard_alarm")["data_schema"]
    assert set(schema.schema) == {"alarm_entity_id"}
    result = _step(flow, "dashboard_alarm", schema({"alarm_entity_id": "alarm_control_panel.home"}))
    assert result["step_id"] == "display"
    assert entry.options["alarm_entity_id"] == "alarm_control_panel.home"
    assert entry.options["alarm_page_entity_id"] == "button.light"


def test_without_a_panel_the_default_remains_qml():
    assert display_mode(_entry()) == "qml"


def test_switching_app_and_qml_marks_both_changes_and_keeps_layouts():
    entry = _monitor(device_ui_enabled=False, display_mode="qml")
    before = dict(entry.options)
    flow = _options_flow(entry)
    result = _step(flow, "display_mode", {"display_mode": "app"})
    assert result["menu_options"] == ["display_mode", "panel_pages", "dashboard_alarm", "display_controls", "init"]
    assert entry.data.pop(CONF_DISPLAY_SETTING_PENDING)
    assert entry.options[CONF_DEVICE_UI_ENABLED] is True and entry.options[LISTEN] is True
    flow.hass.states = SimpleNamespace(get=lambda _: None)
    assert LISTEN not in _step(flow, "panel_pages")["data_schema"].schema
    result = _step(flow, "display_mode", {"display_mode": "qml"})
    assert "dashboard_alarm" in result["menu_options"] and "panel_pages" not in result["menu_options"]
    assert entry.data[CONF_DISPLAY_SETTING_PENDING] and entry.options[LISTEN] is False
    assert {**before, CONF_DEVICE_UI_ENABLED: True}.items() <= entry.options.items()


def test_empty_app_layout_requires_a_page_before_switching():
    # No QML entities either, so the app starts without a page.
    entry = _monitor(display_mode="qml", smart_home_visitors=False, dashboard_entities=[])
    flow = _options_flow(entry)
    flow.hass.states = SimpleNamespace(get=lambda _: None)
    form = _step(flow, "display_mode", {"display_mode": "app"})
    assert form["step_id"] == "panel_pages"
    assert _step(flow, "panel_pages", {"panel_visit_filter": "off"})["errors"]
    assert display_mode(entry) == "qml" and CONF_DISPLAY_SETTING_PENDING not in entry.data
    menu = _step(flow, "panel_pages", {"panel_visit_filter": "all"})
    assert menu["menu_options"] == ["display_mode", "panel_pages", "dashboard_alarm", "display_controls", "init"]
    assert entry.options.get("smart_home_visitors", True) is True
    assert entry.options[LISTEN] and entry.data[CONF_DISPLAY_SETTING_PENDING]


def test_leaving_unfinished_app_setup_keeps_qml_and_discards_the_draft():
    # No QML entities either, so the app starts without a page.
    entry = _monitor(display_mode="qml", smart_home_visitors=False, dashboard_entities=[])
    flow = _options_flow(entry)
    before = dict(entry.options)
    assert _step(flow, "display_mode", {"display_mode": "app"})["step_id"] == "panel_pages"
    assert "dashboard" in _step(flow, "display")["menu_options"]
    assert not flow._activating_panel and flow._panel_draft is None
    assert entry.options == before and CONF_DISPLAY_SETTING_PENDING not in entry.data


def test_shared_pages_follow_the_active_layout_without_copying_permissions():
    energy = {"enabled": True, "position": 3, "views": ["now"]}
    entry = _monitor(display_mode="qml", weather_entity_id="weather.home", energy_page=energy, dashboard_visitors=False)
    flow = _options_flow(entry)
    _step(flow, "display_mode", {"display_mode": "app"})
    assert entry.options["smart_home_weather"] == "weather.home"
    assert entry.options["smart_home_visitors"] is False
    assert entry.options["smart_home_power"] is True
    assert "smart_home_access" not in entry.options
    entry.options = {**entry.options, "smart_home_weather": "sensor.outside", "smart_home_power": False}
    _step(flow, "display_mode", {"display_mode": "qml"})
    assert entry.options["energy_page"] == {**energy, "enabled": False}
    assert entry.options["weather_entity_id"] == "weather.home"
    assert entry.options["dashboard_visitors"] is False
    _step(flow, "display_mode", {"display_mode": "app"})
    assert _step(flow, "panel_pages")["step_id"] == "panel_pages"
    assert entry.options["smart_home_weather"] == "sensor.outside"


def test_app_pages_show_editor_switch_above_grouped_pages():
    favorites = ["sensor.b", "sensor.a"]
    flow = _options_flow(_monitor(display_mode="app", smart_home_pages={"favorites": favorites}))
    form = _step(flow, "panel_pages")["data_schema"]
    assert list(map(str, form.schema)) == [
        "smart_home_wall_edit", "smart_home_access", "display", "pages", "add_room", "scripts",
    ]
    values = form({})
    assert values["pages"][0]["favorites"]["favorites_items"] == favorites
    assert [row["name"] for row in values["pages"]] == ["favorites", "visitors"]
    assert list(form.schema["display"].schema.schema) == [
        "smart_home_assist", "smart_home_online_maps", "smart_home_weather",
        "smart_home_return_after",
    ]
    assert values["display"]["smart_home_assist"] is True
    assert values["display"]["smart_home_online_maps"] is False
    assert values["pages"][1]["visitors"] == {"panel_visit_filter": "all"}
    assert values["display"]["smart_home_return_after"] == "60"
    assert list(form.schema["scripts"].schema.schema) == ["smart_home_tile_scripts"]


def test_online_maps_are_off_by_default_and_saved_only_when_chosen():
    entry = _monitor(display_mode="app", smart_home_pages={"favorites": ["sensor.a"]})
    for wanted in (True, False):
        flow = _options_flow(entry)
        form = _step(flow, "panel_pages")["data_schema"]
        values = form({})
        values["display"]["smart_home_online_maps"] = wanted
        assert _step(flow, "panel_pages", form(values))["step_id"] == "display"
        assert entry.options.get("smart_home_online_maps", False) is wanted
        assert ("smart_home_online_maps" in entry.options) is wanted


def test_script_permission_is_scoped_to_one_tile_and_removable():
    entry = _monitor(display_mode="app", smart_home_pages={"favorites": ["sensor.a"]})
    row = {"tile": "sensor.a", "script": "script.study", "label": "Study"}
    for rows in ([row], []):
        flow = _options_flow(entry)
        form = _step(flow, "panel_pages")["data_schema"]
        values = form({"scripts": {"smart_home_tile_scripts": rows}})
        assert _step(flow, "panel_pages", values)["step_id"] == "display"
        saved = _step(_options_flow(entry), "panel_pages")["data_schema"]({})
        assert saved["scripts"]["smart_home_tile_scripts"] == rows
        assert not entry.options.get("smart_home_access")


def test_lock_permission_is_granted_in_the_smart_home_form():
    entry = _monitor(display_mode="app", smart_home_pages={"favorites": ["sensor.a"]})
    flow = _options_flow(entry)
    form = _step(flow, "panel_pages")["data_schema"]
    assert _step(flow, "panel_pages", form({"smart_home_access": ["lock.front"]}))["step_id"] == "display"
    assert entry.options["smart_home_access"] == ["lock.front"]
    assert "lock.front" in entry.options["smart_home_pages"]["more"]
    saved = _step(_options_flow(entry), "panel_pages")["data_schema"]({})
    assert saved["smart_home_access"] == ["lock.front"]


def test_alarmo_is_an_alarm_page_feature_and_does_not_grant_control():
    entry = _monitor(display_mode="app", smart_home_pages={"alarm": ["alarm_control_panel.house"]})
    flow = _options_flow(entry)
    values = _step(flow, "panel_pages")["data_schema"]({})
    assert values["pages"][0]["security"]["smart_home_alarmo"] is False
    values["pages"][0]["security"]["smart_home_alarmo"] = True
    assert _step(flow, "panel_pages", values)["step_id"] == "display"
    saved = _step(_options_flow(entry), "panel_pages")["data_schema"]({})
    assert saved["pages"][0]["security"]["smart_home_alarmo"] is True
    assert not entry.options.get("smart_home_access")


def test_reorder_energy_rooms_and_visitors_with_the_same_order_as_the_panel(monkeypatch):
    from custom_components.bticino_c300x import config_flow_panel_order as order
    from custom_components.bticino_c300x.panel_pages import ENERGY, VISITOR

    entry = _monitor(
        display_mode="app", smart_home_pages={"favorites": ["sensor.x"], "lights": ["light.y"]},
        smart_home_rooms=[{"name": "Office", "entities": [], "position": 2}], smart_home_power=True,
    )
    flow = _options_flow(entry)
    flow.hass.config.language = "de"
    monkeypatch.setattr(order.translation, "async_get_translations", AsyncMock(return_value={
        "component.bticino_c300x.selector.panel_tabs.options.energy": "Energie",
    }))
    assert "panel_order" not in _step(flow, "display")["menu_options"]
    form = _step(flow, "panel_pages")["data_schema"]
    data = form({})
    rows = data["pages"]
    assert [row["name"] for row in rows] == ["favorites", "Office", "lights", "Energie", "visitors"]
    for source, target in [(4, 1), (5, 2), (4, 3)]:
        rows.insert(target - 1, rows.pop(source - 1))
    result = _step(flow, "panel_pages", form(data))
    assert result["step_id"] == "display"
    assert order.visible_tabs(entry.options)[0] == [ENERGY, VISITOR, 0, "favorites", "lights"]
    flow = _options_flow(entry)
    flow.hass.config.language = "de"
    data = _step(flow, "panel_pages")["data_schema"]({})
    entry.options["smart_home_rooms"][0]["name"] = "Kitchen"
    assert _step(flow, "panel_pages", data)["reason"] == "panel_tiles_changed"
    assert order.visible_tabs(entry.options)[0][0] == ENERGY


def test_standard_off_keeps_selection_custom_removal_deletes_only_that_page():
    entry = _monitor(display_mode="app", smart_home_pages={"lights": ["light.desk"]})
    flow = _options_flow(entry)
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"].pop(0)
    data["pages"].extend([{"name": "Office"}, {"name": "Study"}])
    first = _step(flow, "panel_pages", schema(data))
    assert first["step_id"] == "panel_add"
    second = _step(flow, "panel_add", first["data_schema"]({"entities": ["sensor.office"]}))
    review = _step(flow, "panel_add", second["data_schema"]({}))
    assert review["step_id"] == "panel_pages"
    schema = review["data_schema"]
    data = schema({})
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    assert entry.options["smart_home_pages"] == {"lights": ["light.desk"]}
    assert entry.options["smart_home_hidden_pages"] == ["lights"]
    data = _step(flow, "panel_pages")["data_schema"]({})
    assert [item["name"] for item in data["pages"]] == ["visitors", "Office", "Study"]
    data["pages"].pop(1)
    data["pages"].append({"name": "lights"})
    add = _step(flow, "panel_pages", data)
    assert add["data_schema"]({})["entities"] == ["light.desk"]
    review = _step(flow, "panel_add", add["data_schema"]({}))
    data = review["data_schema"]({})
    assert _step(flow, "panel_pages", data)["step_id"] == "display"
    assert [room["name"] for room in entry.options["smart_home_rooms"]] == ["Study"]
    assert not entry.options.get("smart_home_hidden_pages")
    data = _step(flow, "panel_pages")["data_schema"]({})
    assert [item["name"] for item in data["pages"]] == ["visitors", "Study", "lights"]


def test_remove_standard_row_preserves_selection_and_other_pages():
    entry = _monitor(display_mode="app", smart_home_pages={"lights": ["light.desk"]})
    flow = _options_flow(entry)
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"].pop(0)
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    data = _step(flow, "panel_pages")["data_schema"]({})
    assert entry.options["smart_home_pages"]["lights"] == ["light.desk"]
    assert len(data["pages"]) == 1
    data["pages"].clear()
    assert _step(flow, "panel_pages", data)["errors"] == {"base": "panel_selection"}
    assert entry.options.get("smart_home_visitors", True)


def test_only_requested_clock_settings_open_after_reordering():
    entry = _monitor(display_mode="app", smart_home_rooms=[
        {"name": "Time", "card": "clock", "settings": {"analog": True}},
    ])
    flow = _options_flow(entry)
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"].reverse()
    assert _step(flow, "panel_pages", schema(data))["step_id"] == "display"
    assert entry.options["smart_home_rooms"][0]["settings"] == {"analog": True}
    schema = _step(flow, "panel_pages")["data_schema"]
    data = schema({})
    data["pages"][1]["room_0"]["room_0_layout"]["edit_card"] = True
    followup = _step(flow, "panel_pages", schema(data))
    assert followup["step_id"] == "panel_card"
    zones = followup["data_schema"].schema["time_zone"].config["options"]
    assert "Europe/Berlin" in zones
    assert "hide_date" not in followup["data_schema"].schema
    # Switching the style shows the options of the new style before saving.
    digital = _step(flow, "panel_card", followup["data_schema"]({"analog": False}))
    assert digital["step_id"] == "panel_card"
    assert "hide_date" in digital["data_schema"].schema
    assert "face" not in digital["data_schema"].schema
    done = _step(flow, "panel_card", digital["data_schema"]({"hide_date": True}))
    assert done["step_id"] == "display"
    assert entry.options["smart_home_rooms"][0]["settings"] == {
        "analog": False,
        "hide_date": True,
    }


def test_app_wall_editor_defaults_on_and_remembers_an_explicit_opt_out():
    entry = _monitor(display_mode="app")
    flow = _options_flow(entry)
    values = _step(flow, "panel_pages")["data_schema"]({})
    assert values["smart_home_wall_edit"] is True
    for enabled in (False, True, False):
        values["smart_home_wall_edit"] = enabled
        assert _step(flow, "panel_pages", values)["step_id"] == "display"
        values = _step(_options_flow(entry), "panel_pages")["data_schema"]({})
        assert values["smart_home_wall_edit"] is enabled


def test_qml_and_app_use_the_same_visit_choice():
    entry = _monitor()
    flow = _options_flow(entry)
    _step(flow, "display")
    values = _step(flow, "dashboard")["data_schema"]({})
    assert values["dashboard_visitors"] == "off"
    values["dashboard_visitors"] = "missed"
    assert _step(flow, "dashboard", values)["step_id"] == "display"
    _step(flow, "display_mode", {"display_mode": "app"})
    app = _step(flow, "panel_pages")["data_schema"]({})
    assert app["pages"][0]["visitors"]["panel_visit_filter"] == "missed"
    app["pages"][0]["visitors"]["panel_visit_filter"] = "all"
    assert _step(flow, "panel_pages", app)["step_id"] == "display"
    _step(flow, "display_mode", {"display_mode": "qml"})
    assert _step(flow, "dashboard")["data_schema"]({})["dashboard_visitors"] == "all"


def test_renderer_requires_successful_setup_before_enabling_display():
    entry = _monitor(device_ui_enabled=False)
    flow = _options_flow(entry)
    before = dict(entry.options)
    form = _step(flow, "display_mode", {"display_mode": "renderer"})
    assert form["step_id"] == "ha_dashboard_page"
    assert "enabled" not in form["data_schema"].schema
    assert _step(flow, form["step_id"], {})["errors"]
    assert entry.options == before and CONF_DISPLAY_SETTING_PENDING not in entry.data
    menu = _step(flow, form["step_id"], _addresses(ON))
    assert menu["menu_options"] == ["display_mode", "ha_dashboard_page", "dashboard_alarm", "display_controls", "init"]
    assert entry.options[CONF_DEVICE_UI_ENABLED] is True
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == ON
    assert entry.data[CONF_DISPLAY_SETTING_PENDING] and display_mode(entry) == "renderer"


def test_release_failure_does_not_commit_or_sync_then_retry_switches_to_app(monkeypatch):
    entry = _monitor(**{CONF_HA_DASHBOARD_PAGE: {**ON, "touch_url": TOUCH}})
    flow = _options_flow(entry)
    release = AsyncMock(side_effect=[RuntimeError(), None])
    monkeypatch.setattr(dashboard_pairing, "release_owned_renderer", release)
    before = dict(entry.options)
    result = _step(flow, "display_mode", {"display_mode": "app"})
    assert result["step_id"] == "display_mode"
    assert result["errors"] == {"base": "dashboard_release_failed"}
    assert entry.options == before and CONF_DISPLAY_SETTING_PENDING not in entry.data
    _step(flow, "display_mode", {"display_mode": "app"})
    assert release.await_count == 2 and display_mode(entry) == "app"
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == {**ON, "enabled": False}


def test_c100x_has_no_mode_or_renderer_even_with_live_capability():
    entry = _monitor()
    entry.runtime_data.agent_info = {"model": "C100X"}
    entry.runtime_data.capabilities = {
        "display": {"live_camera": True}, "display_bridge": {"supported": True},
        "c100x_display": {"confirmed": True},
    }
    flow = _options_flow(entry)
    menu = _step(flow, "display")["menu_options"]
    assert "dashboard_page_list" in menu
    assert not {"display_mode", "panel_pages", "display_controls", "ha_dashboard_page"}.intersection(menu)
    for step in ("display_mode", "ha_dashboard_page"):
        assert _step(flow, step)["reason"] == "unsupported_display"


@pytest.mark.parametrize("mode", ["app", "renderer"])
def test_monitor_controls_preserve_pages_and_only_restart_for_layout(mode):
    entry = _monitor(display_mode=mode, **{CONF_HA_DASHBOARD_PAGE: ON if mode == "renderer" else {},
                                       "smart_home_pages": {"lights": ["light.one"]}})
    flow = _options_flow(entry)
    before = dict(entry.options)
    assert "display_controls" in _step(flow, "display")["menu_options"]
    schema = _step(flow, "display_controls")["data_schema"]
    assert set(schema.schema) == {"actions_json", "dashboard_dynamic_homepage"}
    assert _step(flow, "display_controls", schema({}))["step_id"] == "display"
    assert entry.options == before
    bad = {"actions_json": "{", "dashboard_dynamic_homepage": "side_by_side"}
    assert _step(flow, "display_controls", bad)["errors"] == {"actions_json": "invalid_action_map"}
    assert entry.options == before
    action = '{"test":{"domain":"button","service":"press"}}'
    _step(flow, "display_controls", {"actions_json": action})
    assert entry.options["actions"]["test"]["service"] == "press"
    assert CONF_DISPLAY_SETTING_PENDING not in entry.data
    _step(flow, "display_controls", {"dashboard_dynamic_homepage": "side_by_side"})
    assert entry.options == {**before, "actions": {}, "dashboard_dynamic_homepage": False}
    assert entry.data[CONF_DISPLAY_SETTING_PENDING] is True
    assert _step(flow, "display_controls")["data_schema"]({})["dashboard_dynamic_homepage"] == "side_by_side"


def test_energy_page_with_all_views_off_stays_hidden_until_explicitly_enabled():
    from custom_components.bticino_c300x.dashboard_energy import energy_views

    entry = _monitor(
        display_mode="qml", energy_page={"enabled": True, "position": 3, "views": []},
        smart_home_pages={"lights": ["light.desk"]},
    )
    flow = _options_flow(entry)
    _step(flow, "display_mode", {"display_mode": "app"})
    form = _step(flow, "panel_pages")["data_schema"]({})
    assert not any(row["name"] == "energy" for row in form["pages"])
    form["pages"].append({"name": "energy"})
    review = _step(flow, "panel_pages", form)
    form = review["data_schema"]({})
    assert _step(flow, "panel_pages", form)["step_id"] == "display"
    _step(flow, "display_mode", {"display_mode": "qml"})
    energy = entry.options["energy_page"]
    assert energy["position"] == 3 and energy["enabled"]
    assert energy_views(energy.get("views")) == energy_views(None)


def test_wall_edit_help_names_what_its_protection_leaves_out():
    """Only locks and alarms keep their permissions; the help must not suggest more."""

    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x"
    words = {"en": "garage doors", "de": "Garagentore", "es": "garaje", "fr": "garage", "it": "garage"}
    for language, word in words.items():
        text = json.loads((root / f"translations/{language}.json").read_text(encoding="utf-8"))
        assert word in text["options"]["step"]["panel_pages"]["data_description"]["smart_home_wall_edit"], language
    strings = json.loads((root / "strings.json").read_text(encoding="utf-8"))
    assert "garage doors" in strings["options"]["step"]["panel_pages"]["data_description"]["smart_home_wall_edit"]


def test_switching_to_the_app_brings_the_qml_pages_past_the_empty_4_0_0_page():
    entry = _monitor(
        display_mode="qml",
        device_ui_enabled=True,
        smart_home_rooms=[{"name": "Smart Home", "entities": []}],
    )
    flow = _options_flow(entry)
    result = _step(flow, "display_mode", {"display_mode": "app"})
    assert "panel_pages" in result["menu_options"]
    assert entry.options["smart_home_rooms"] == [{"name": "Hall", "entities": ["light.hall"]}]

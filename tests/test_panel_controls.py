"""Detail controls are resolved from the visible entity at press time."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x.panel_controls import options
from custom_components.bticino_c300x.smart_home import detail_rows, dispatch


def press(state, command, expanded=32):
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )
    asyncio.run(
        dispatch(hass, {32: state.entity_id}, "32 ?" + command, expanded=expanded)
    )
    call.assert_awaited_once()
    return call.await_args.args


@pytest.mark.parametrize(
    ("domain", "flags", "attrs", "service", "pos", "data"),
    [
        (
            "light",
            0,
            {
                "supported_color_modes": ["color_temp"],
                "min_color_temp_kelvin": 2000,
                "max_color_temp_kelvin": 6500,
            },
            "turn_on",
            " 500",
            {"color_temp_kelvin": 4250},
        ),
        (
            "light",
            4,
            {"effect_list": ["Sparkle"]},
            "turn_on",
            "",
            {"effect": "Sparkle"},
        ),
        ("cover", 128, {}, "set_cover_tilt_position", " 770", {"tilt_position": 77}),
        ("cover", 64, {}, "stop_cover_tilt", "", {}),
        (
            "climate",
            4,
            {"min_humidity": 30, "max_humidity": 70},
            "set_humidity",
            " 250",
            {"humidity": 40},
        ),
        (
            "climate",
            8,
            {"fan_modes": ["auto"]},
            "set_fan_mode",
            "",
            {"fan_mode": "auto"},
        ),
        (
            "climate",
            16,
            {"preset_modes": ["eco"]},
            "set_preset_mode",
            "",
            {"preset_mode": "eco"},
        ),
        (
            "climate",
            32,
            {"swing_modes": ["both"]},
            "set_swing_mode",
            "",
            {"swing_mode": "both"},
        ),
        (
            "climate",
            512,
            {"swing_horizontal_modes": ["left"]},
            "set_swing_horizontal_mode",
            "",
            {"swing_horizontal_mode": "left"},
        ),
        ("media_player", 4, {}, "volume_set", " 375", {"volume_level": 0.375}),
        (
            "media_player",
            8,
            {"is_volume_muted": True},
            "volume_mute",
            "",
            {"is_volume_muted": False},
        ),
        (
            "media_player",
            32768,
            {"shuffle": False},
            "shuffle_set",
            "",
            {"shuffle": True},
        ),
        (
            "media_player",
            65536,
            {"sound_mode_list": ["Stereo"]},
            "select_sound_mode",
            "",
            {"sound_mode": "Stereo"},
        ),
    ],
)
def test_control(domain, flags, attrs, service, pos, data):
    state = State(domain + ".sample", "on", {"supported_features": flags, **attrs})
    (key,) = (key for key, c in options(state).items() if not c.editor)
    assert press(state, key + pos) == (
        domain,
        service,
        {"entity_id": state.entity_id, **data},
    )


def test_revalidate_selection():
    def player(sources):
        return State(
            "media_player.sample",
            "playing",
            {"supported_features": 2048, "source_list": sources},
        )

    label = "Radio\nA\tB"
    original = player([label, "Second"])
    key = next(iter(options(original)))
    assert len(detail_rows(original).splitlines()) == 3
    assert press(player(["Second", label]), key)[2]["source"] == label
    for state, command, expanded in (
        (player(["Second"]), key, 32),
        (original, key, 33),
        (original, key, None),
        (original, key + " 0", 32),
        (original, "turn_off", 32),
        (State(original.entity_id, "unavailable"), key, 32),
    ):
        with pytest.raises(ValueError):
            press(state, command, expanded)


def test_ranges_and_bounds():
    state = State(
        "light.sample",
        "on",
        {
            "supported_color_modes": ["color_temp", "rgb"],
            "min_color_temp_kelvin": 2000,
            "max_color_temp_kelvin": 6500,
            "color_temp_kelvin": 3000,
        },
    )
    assert detail_rows(state).splitlines()[3].endswith(b"\t222\t2000\t6500\t3000")
    key = next(iter(options(state)))
    for suffix in ("", " -1", " 1001", " 1.0", " 10000"):
        with pytest.raises(ValueError):
            press(state, key + suffix)
    assert len(("32 ?" + key + " 1000\n").encode()) == 20
    state = State(
        "light.sample",
        "on",
        {"supported_features": 4, "effect_list": [str(i) * 64 for i in range(90)]},
    )
    lines = detail_rows(state).splitlines()
    assert (
        lines[1] == b"?^0 12"
        and len(lines) == 10
        and all(len(row) < 128 for row in lines)
    )


def test_only_advertised_features():
    for state in (
        None,
        State("cover.sample", "closed"),
        State("media_player.sample", "off", {"supported_features": 4}),
        State("alarm_control_panel.sample", "armed_home"),
        State("climate.sample", "unavailable", {"hvac_modes": ["heat"]}),
    ):
        assert detail_rows(state) == b"?\n"


def test_read_only_status():
    from custom_components.bticino_c300x.smart_home import tile

    for state, label in (
        (
            State("binary_sensor.sample", "on", {"device_class": "motion"}),
            b"Motion detected",
        ),
        (
            State(
                "alarm_control_panel.sample", "armed_home", {"open_sensors": ["a", "b"]}
            ),
            b"Open sensors: 2",
        ),
    ):
        assert label in tile(0, state.entity_id, state)
        assert not options(state)


@pytest.mark.parametrize(
    ("domain", "raw", "attrs", "service", "pos", "data"),
    [
        (
            "fan",
            "on",
            {"supported_features": 1, "percentage": 50},
            "set_percentage",
            " 750",
            {"percentage": 75},
        ),
        (
            "fan",
            "on",
            {"supported_features": 2, "oscillating": False},
            "oscillate",
            "",
            {"oscillating": True},
        ),
        ("scene", "unknown", {}, "turn_on", "", {}),
        ("button", "unknown", {}, "press", "", {}),
        ("input_button", "unknown", {}, "press", "", {}),
        ("script", "off", {}, "turn_on", "", {}),
        ("script", "on", {}, "turn_off", "", {}),
        (
            "number",
            "-1",
            {"min": -2, "max": 2, "step": 0.5},
            "set_value",
            " 400",
            {"value": -0.5},
        ),
        (
            "input_number",
            "0.1",
            {"min": 0, "max": 1, "step": 0.1},
            "set_value",
            " 300",
            {"value": 0.3},
        ),
        (
            "input_select",
            "one",
            {"options": ["two", "one"]},
            "select_option",
            "",
            {"option": "two"},
        ),
        (
            "select",
            "one",
            {"options": ["two", "one"]},
            "select_option",
            "",
            {"option": "two"},
        ),
    ],
)
def test_more_controls(domain, raw, attrs, service, pos, data):
    state = State(domain + ".demo", raw, attrs)
    key = next(iter(options(state)))
    assert press(state, key + pos) == (
        domain,
        service,
        {"entity_id": state.entity_id, **data},
    )


def test_water_heater_current_features_and_bounds():
    from custom_components.bticino_c300x.panel_details import adjust
    from custom_components.bticino_c300x.smart_home import describe, tile

    attrs = {
        "temperature": 55,
        "min_temp": 40,
        "max_temp": 60,
        "current_temperature": 49,
        "operation_list": ["eco", "heat_pump"],
        "away_mode": "off",
        "supported_features": 15,
    }
    state = State("water_heater.demo", "eco", attrs)
    assert b"water_heater" in tile(24, state.entity_id, state)
    assert describe(state)[1]["more"] == ("set_temperature", {"temperature": 56})
    assert adjust(state, 1000) == ("set_temperature", {"temperature": 60})
    controls = [c for c in options(state).values() if not c.editor]
    assert [c.service for c in controls] == [
        "turn_off",
        "set_operation_mode",
        "set_operation_mode",
        "set_away_mode",
    ]
    assert press(state, controls[-1].key) == (
        "water_heater",
        "set_away_mode",
        {"entity_id": state.entity_id, "away_mode": True},
    )
    assert press(state, controls[2].key)[2]["operation_mode"] == "heat_pump"
    for disabled in (
        State(state.entity_id, "off", attrs),
        State(state.entity_id, "eco", {**attrs, "supported_features": 0}),
    ):
        with pytest.raises(ValueError):
            adjust(disabled, 500)
        assert not describe(disabled)[1]
    with pytest.raises(ValueError):
        press(disabled, controls[2].key)


def test_all_installed_platforms_have_cards():
    from homeassistant.const import Platform

    from custom_components.bticino_c300x.panel_details import DEFAULTS
    from custom_components.bticino_c300x.smart_home import slots, tile

    for domain in Platform:
        key = f"{domain}.example"
        assert slots({"favorites": [key]}) == {0: key}
        assert domain in DEFAULTS
        state = State(key, "idle")
        assert len(tile(0, key, state).strip().split(b"\t")) == 15
        assert detail_rows(State(key, "unavailable")) == b"?\n"


@pytest.mark.parametrize(
    ("domain", "feature", "attr", "service"),
    [
        ("humidifier", 1, {"available_modes": ["eco"]}, "set_mode"),
        ("lawn_mower", 4, {}, "dock"),
        ("remote", 4, {"activity_list": ["TV"]}, "turn_on"),
        ("siren", 1, {}, "turn_on"),
        ("vacuum", 32, {"fan_speed_list": ["low"]}, "set_fan_speed"),
        ("climate", 256, {}, "turn_on"),
    ],
)
def test_feature_advertised(domain, feature, attr, service):
    key = f"{domain}.example"
    assert not options(State(key, "off", attr))
    state = State(key, "off", dict(attr, supported_features=feature))
    assert press(state, next(iter(options(state))))[:2] == (domain, service)


@pytest.mark.parametrize(
    ("domain", "value", "field", "service"),
    [
        ("date", "2028-02-29", "date", "set_value"),
        ("time", "10:20", "time", "set_value"),
        ("datetime", "2028-02-29 10:20", "datetime", "set_value"),
        ("input_text", "Demo 1", "value", "set_value"),
        ("input_datetime", "10:20", "time", "set_datetime"),
        ("notify", "Demo", "message", "send_message"),
        ("todo", "Demo", "item", "add_item"),
    ],
)
def test_editor_dispatch(domain, value, field, service):
    state = State(f"{domain}.demo", "idle", {"has_time": True, "supported_features": 1})
    key = next(iter(options(state)))
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )

    def enter(text, expanded=0):
        asyncio.run(
            dispatch(hass, {0: state.entity_id}, f"0 ={key} {text}", expanded=expanded)
        )

    with pytest.raises(ValueError):
        enter(value, 1)
    with pytest.raises(ValueError):
        enter("bad\nline")
    if field in ("date", "time", "datetime"):
        with pytest.raises(ValueError):
            enter("2027-02-29")
    enter(value)
    call.assert_awaited_once_with(
        domain,
        service,
        {
            "entity_id": state.entity_id,
            field: value + (":00" if field.endswith("time") else ""),
        },
        blocking=True,
    )


def test_password_masked_and_valve_position():
    from custom_components.bticino_c300x.panel_details import adjust
    from custom_components.bticino_c300x.smart_home import describe, tile

    for domain in ("input_text", "text"):
        state = State(f"{domain}.demo", "hidden-example", {"mode": "password"})
        assert b"hidden-example" not in tile(0, state.entity_id, state)
        assert not options(state)
    state = State(
        "valve.demo", "open", {"current_position": 40, "supported_features": 15}
    )
    assert adjust(state, 620) == ("set_valve_position", {"position": 62})
    assert describe(state)[1]["stop"] == ("stop_valve", {})


@pytest.mark.parametrize("mode", ["hs", "xy", "rgb", "rgbw", "rgbww"])
def test_color_wheel(mode):
    import probatio as vol
    from homeassistant.components.light import LIGHT_TURN_ON_SCHEMA

    state = State(
        "light.demo",
        "on",
        {
            "supported_color_modes": [mode],
            "color_mode": mode,
            "hs_color": [359.9, 60.3],
        },
    )
    assert b"?@0 60\n" in detail_rows(state)
    assert b"?@" not in detail_rows(
        State("light.demo", "on", {"supported_color_modes": ["color_temp"]})
    )
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )

    def choose(value, expanded=1):
        asyncio.run(
            dispatch(hass, {1: state.entity_id}, f"1 hs {value}", expanded=expanded)
        )

    for value in ("0 0", "359 100", "120 50"):
        choose(value)
        data = {"hs_color": [int(v) for v in value.split()]}
        vol.Schema(LIGHT_TURN_ON_SCHEMA)(data)
        call.assert_awaited_with(
            "light", "turn_on", {"entity_id": state.entity_id, **data}, blocking=True
        )
    for value in ("0", "1.5 10", "0 101", "-1 60", "360 50", "1 5 1"):
        with pytest.raises(ValueError):
            choose(value)
    with pytest.raises(ValueError):
        choose("15 50", None)
    for status, modes in [
        ("unavailable", [mode]),
        ("on", ["color_temp"]),
        ("on", "rgb"),
    ]:
        hass.states[state.entity_id] = State(
            state.entity_id, status, {"supported_color_modes": modes}
        )
        with pytest.raises(ValueError):
            choose("15 50")
    assert call.await_count == 3

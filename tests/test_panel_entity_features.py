"""Panel controls respect per-entity modes and speed levels."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x.panel_controls import options
from custom_components.bticino_c300x.smart_home import dispatch


def press(state, command):
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )
    asyncio.run(dispatch(hass, {1: state.entity_id}, "1 " + command, expanded=1))
    call.assert_awaited_once()
    return call.await_args.args


def fan(step):
    return State(
        "fan.demo",
        "on",
        {"supported_features": 1, "percentage": 33, "percentage_step": step},
    )


@pytest.mark.parametrize(
    ("position", "expected"), [(0, 0), (300, 33), (500, 66), (720, 66), (1000, 100)]
)
def test_fan_speed_level_matches_in_tile_and_details(position, expected):
    state = fan(100 / 3)
    key = next(iter(options(state)))
    for command in (f"set {position}", f"?{key} {position}"):
        assert press(state, command) == (
            "fan",
            "set_percentage",
            {"entity_id": state.entity_id, "percentage": expected},
        )


def test_changed_fan_speed_levels_reject_stale_control():
    key = next(iter(options(fan(25))))
    with pytest.raises(ValueError):
        press(fan(50), f"?{key} 250")


@pytest.mark.parametrize("step", [None, "bad", 0, 1, 150])
def test_continuous_fan_slider(step):
    assert press(fan(step), "set 320")[2]["percentage"] == 32


def test_native_white_mode_selected_and_revalidated():
    def light(modes):
        return State(
            "light.demo", "on", {"supported_color_modes": modes, "color_mode": "white"}
        )

    state = light(["hs", "white"])
    (control,) = [c for c in options(state).values() if c.label == "White"]
    assert control.selected
    assert press(state, "?" + control.key) == (
        "light",
        "turn_on",
        {"entity_id": state.entity_id, "white": True},
    )
    rgb = light(["hs"])
    with pytest.raises(ValueError):
        press(rgb, "?" + control.key)
    white = next(c for c in options(rgb).values() if c.label == "White")
    assert press(rgb, "?" + white.key)[2]["rgb_color"] == [255, 255, 255]


@pytest.mark.parametrize("domain", ["humidifier", "climate"])
def test_humidity_step_applies_to_tile_and_detail(domain):
    from custom_components.bticino_c300x import panel_features

    attrs = {
        "min_humidity": 25,
        "max_humidity": 75,
        "humidity": 45,
        "supported_features": 4,
        "target_humidity_step": 5.0,
    }
    state = State(domain + ".office", "on", attrs)
    token = next(iter(options(state)))
    assert press(state, "?" + token + " 540")[2]["humidity"] == 50
    assert panel_features.resolve(state, "target-humidity", "range 550", {}) == (
        "set_humidity",
        {"humidity": 55},
    )
    changed = State(state.entity_id, "on", {**attrs, "target_humidity_step": 1})
    with pytest.raises(ValueError):
        press(changed, "?" + token + " 540")


def test_siren_mixed_tones_keep_service_type():
    attrs = {"supported_features": 5, "available_tones": [1, "bell_tone", False, None]}
    state = State("siren.demo", "off", attrs)
    tones = [c for c in options(state).values() if c.field == "tone"]
    assert [c.value for c in tones] == [1, "bell_tone"]
    assert press(state, "?" + tones[0].key)[2]["tone"] == 1
    with pytest.raises(ValueError):
        press(State(state.entity_id, "on", attrs), "?" + tones[0].key)


def test_running_timer_new_duration_rechecks_state():
    state = State("timer.demo", "active")
    editor = next(
        c for c in options(state).values() if c.service == "start" and c.editor
    )
    command = "=" + editor.key + " 60"
    assert press(state, command) == (
        "timer",
        "start",
        {"entity_id": "timer.demo", "duration": 60},
    )
    with pytest.raises(ValueError):
        press(State(state.entity_id, "idle"), command)

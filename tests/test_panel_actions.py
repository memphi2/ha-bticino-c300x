"""HA detail actions stay tied to current state and feature flags."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State
from homeassistant.util import dt

from custom_components.bticino_c300x.panel_catalog import Catalog
from custom_components.bticino_c300x.panel_controls import options
from custom_components.bticino_c300x.panel_entry import command as parse_command
from custom_components.bticino_c300x.smart_home import detail_rows, dispatch


def action(state, name):
    return next(c for c in options(state).values() if c.service == name)


def send(state, control, text=None):
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )
    line = "?" + control.key if text is None else "=" + control.key + " " + text
    asyncio.run(dispatch(hass, {0: state.entity_id}, "0 " + line, expanded=0))
    call.assert_awaited_once()
    return call.await_args.args


def test_counter_limits():
    counter = State("counter.demo", "0", {"minimum": -10, "maximum": 2})
    control = action(counter, "set_value")
    assert send(counter, control, "-10") == (
        "counter",
        "set_value",
        {"entity_id": counter.entity_id, "value": -10},
    )
    for invalid in ("-11", "3", "2.1", "1_0", "--1", ""):
        with pytest.raises(ValueError):
            send(counter, control, invalid)


def test_timer_bounds_and_pause(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(dt, "utcnow", lambda: now)
    state = State(
        "timer.demo",
        "active",
        {
            "duration": "0:02:00",
            "finishes_at": (now + timedelta(seconds=90)).isoformat(),
        },
    )
    control = action(state, "change")
    for value in (30, -89):
        assert send(state, control, str(value)) == (
            "timer",
            "change",
            {"entity_id": state.entity_id, "duration": value},
        )
    for invalid in ("31", "-90", "0", "now"):
        with pytest.raises(ValueError):
            send(state, control, invalid)
    paused = State(state.entity_id, "paused")
    with pytest.raises(ValueError):
        send(paused, control, "1")
    assert send(paused, action(paused, "finish")) == (
        "timer",
        "finish",
        {"entity_id": state.entity_id},
    )


def test_update_tap_only_applies_to_displayed_version():
    def version(latest, **extra):
        return State(
            "update.demo",
            "on",
            {"installed_version": "1", "latest_version": latest, **extra},
        )

    state = version("2")
    control = action(state, "skip")
    assert send(state, control) == ("update", "skip", {"entity_id": state.entity_id})
    with pytest.raises(ValueError):
        send(version("3"), control)
    for other in (
        version("1"),
        version("2", auto_update=True),
        version("2", in_progress=True),
    ):
        assert not options(other)
    skipped = State(
        state.entity_id, "off", {"latest_version": "2", "skipped_version": "2"}
    )
    assert send(skipped, action(skipped, "clear_skipped"))[1] == "clear_skipped"


def test_feature_and_group_changes():
    group = {
        "supported_features": 524288,
        "group_members": ["media_player.demo", "media_player.two"],
    }
    state = State("media_player.demo", "playing", group)
    control = action(state, "unjoin")
    assert send(state, control) == (
        "media_player",
        "unjoin",
        {"entity_id": state.entity_id},
    )
    for other in (
        {"supported_features": 0},
        {"group_members": [state.entity_id]},
        {"group_members": [state.entity_id, "media_player.other"]},
    ):
        with pytest.raises(ValueError):
            send(State(state.entity_id, "playing", {**group, **other}), control)


def test_satellite_and_image_processing():
    state = State("assist_satellite.demo", "idle", {"supported_features": 1})
    assert b"=Durchsage" in detail_rows(state, de=True)
    control = action(state, "announce")
    assert send(state, control, "Dinner") == (
        "assist_satellite",
        "announce",
        {"entity_id": state.entity_id, "message": "Dinner"},
    )
    for other in (
        State(state.entity_id, "idle"),
        State(state.entity_id, "listening", state.attributes),
    ):
        assert not options(other)
    scan = State("image_processing.demo", "0")
    assert send(scan, action(scan, "scan")) == (
        "image_processing",
        "scan",
        {"entity_id": scan.entity_id},
    )


def test_speed_steps_and_navigation_for_long_lists():
    state = State("fan.demo", "on", {"supported_features": 1, "percentage": 100})
    assert send(state, action(state, "decrease_speed"))[1] == "decrease_speed"
    assert not any(c.service == "increase_speed" for c in options(state).values())
    for domain in ("input_select", "select"):
        state = State(domain + ".demo", "0", {"options": [str(i) for i in range(100)]})
        menu = Catalog(None, asyncio.Event(), False)
        menu.select(state.entity_id)
        keys = []
        for page in range(13):
            menu.turn(page)
            lines = detail_rows(state, catalog=menu).decode().splitlines()
            assert lines[1] == f"?^{page} 13"
            assert len(lines) <= 10
            keys.extend(row[1:11] for row in lines[2:])
        choices = options(state)
        assert list(choices) == keys and len(keys) == 100
        last = choices[keys[-1]]
        assert send(state, last) == (
            domain,
            "select_option",
            {"entity_id": state.entity_id, "option": "99"},
        )
        menu.turn(13)
        assert menu.page == 12
        changed = State(state.entity_id, "0", {"options": ["0", "1"]})
        assert b"?^" not in detail_rows(changed, catalog=menu)
        assert menu.page == 0
        with pytest.raises(ValueError):
            send(changed, last)


@pytest.mark.parametrize("mode,expected", [("playing", 45), ("paused", 25)])
def test_relative_seek_at_press(monkeypatch, mode, expected):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(dt, "utcnow", lambda: now)
    state = State(
        "media_player.demo",
        mode,
        {
            "supported_features": 2,
            "media_position": 10,
            "media_duration": 60,
            "media_position_updated_at": now - timedelta(seconds=20),
        },
    )
    forward = next(c for c in options(state).values() if c.label == "+15 s")
    assert send(state, forward)[2]["seek_position"] == expected
    later = State(state.entity_id, mode, dict(state.attributes, media_position=15))
    assert send(later, forward)[2]["seek_position"] == expected + 5
    new_track = State(state.entity_id, mode, dict(state.attributes, media_title="Next"))
    with pytest.raises(ValueError):
        send(new_track, forward)
    disconnected = State(state.entity_id, "unavailable")
    with pytest.raises(ValueError):
        send(disconnected, forward)


def test_siren_duration_volume_and_capability_change():
    state = State("siren.sample", "off", {"supported_features": 27})
    both = next(
        c for c in options(state).values() if c.field == "duration volume_level"
    )
    assert send(state, both, "5 20")[2] == {
        "entity_id": state.entity_id,
        "duration": 5,
        "volume_level": 0.2,
    }
    for value in ("0 50", "2 101", "2", "2 -1", "2 1 4"):
        with pytest.raises(ValueError):
            send(state, both, value)
    with pytest.raises(ValueError):
        send(State(state.entity_id, "off", {"supported_features": 19}), both, "5 20")


def test_timer_custom_start():
    state = State("timer.sample", "paused")
    editor = next(c for c in options(state).values() if c.editor)
    assert send(state, editor, "90")[2]["duration"] == 90
    for value in ("-10", "0", "86401"):
        with pytest.raises(ValueError):
            send(state, editor, value)


def test_full_volume_on_a_three_digit_panel_slot():
    player = State("media_player.tv", "playing", {"supported_features": 4})
    volume = action(player, "volume_set")
    message = parse_command(f"151 ?{volume.key} 1000\n".encode())
    assert message is not None
    call = AsyncMock()
    hass = SimpleNamespace(states={player.entity_id: player}, services=SimpleNamespace(async_call=call))
    asyncio.run(dispatch(hass, {151: player.entity_id}, message, expanded=151))
    call.assert_awaited_once_with(
        "media_player", "volume_set", {"entity_id": player.entity_id, "volume_level": 1.0}, blocking=True
    )


def test_seek_slider_binds_to_visible_track(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(dt, "utcnow", lambda: now)
    key = "media_player.demo"
    attrs = {
        "supported_features": 2,
        "media_position": 10,
        "media_duration": 200,
        "media_position_updated_at": now - timedelta(seconds=12),
        "media_content_id": "private address",
        "media_title": "First",
    }
    states = {key: State(key, "playing", attrs)}
    call = AsyncMock()
    hass = SimpleNamespace(states=states, services=SimpleNamespace(async_call=call))
    row = detail_rows(states[key]).decode().splitlines()[1]
    command = row.split()[0][1:]
    assert row.endswith(" 22 200 1")
    assert "private" not in row
    assert len(f"99 {command} 1000\n") == 20
    maximum = f"151 {command} 1000"
    assert parse_command((maximum + "\n").encode()) == maximum
    # A position past the end is no seek, even though the line is accepted.
    with pytest.raises(ValueError):
        asyncio.run(dispatch(hass, {151: key}, maximum + "0", expanded=151))
    call.assert_not_awaited()
    asyncio.run(dispatch(hass, {151: key}, maximum, expanded=151))
    call.assert_awaited_once_with(
        "media_player", "media_seek", {"entity_id": key, "seek_position": 200}, blocking=True
    )
    call.reset_mock()

    def move(value, slot=99):
        asyncio.run(dispatch(hass, {99: key}, f"99 {command} {value}", expanded=slot))

    for value in ("0", "625", "1000"):
        move(value)
        call.assert_awaited_with(
            "media_player",
            "media_seek",
            {"entity_id": key, "seek_position": int(value) / 5},
            blocking=True,
        )
    for value in ("-1", "1001", "nan", "2 3", "٥"):
        with pytest.raises(ValueError):
            move(value)
    with pytest.raises(ValueError):
        move("500", None)
    states[key] = State(key, "paused", attrs)
    assert b" 10 200 0\n" in detail_rows(states[key])
    for change in (
        {"media_title": "Second"},
        {"media_content_id": "changed"},
        {"supported_features": 0},
        {"media_duration": 0},
        {"media_position": -1},
    ):
        states[key] = State(key, "playing", {**attrs, **change})
        with pytest.raises(ValueError):
            move("500")
    assert call.await_count == 3


def test_track_navigation_is_not_duplicated():
    attrs = {"media_duration": 240, "media_position": 60}
    for flags in (48, 50):
        state = State(
            "media_player.demo", "paused", {**attrs, "supported_features": flags}
        )
        buttons = {c.service for c in options(state).values()}
        for name in ("media_previous_track", "media_next_track"):
            assert (name in buttons) == (flags == 48)


@pytest.mark.parametrize("domain", ["number", "input_number"])
def test_exact_number_entry(domain):
    attrs = {"min": -1.05, "max": 100, "step": 0.1}
    state = State(domain + ".demo", "0.05", attrs)
    editor = next(c for c in options(state).values() if c.editor)
    for value in ["-0.15", "0.05", "99.95", "-1.05"]:
        assert send(state, editor, value) == (
            domain,
            "set_value",
            {"entity_id": state.entity_id, "value": float(value)},
        )
    for invalid in ["", "-1.15", "0", "100", "100.05", "inf", "NaN", "1e9", "1:2"]:
        with pytest.raises(ValueError):
            send(state, editor, invalid)
    changed = State(state.entity_id, "0.05", dict(attrs, step=0.05))
    with pytest.raises(ValueError):
        send(changed, editor, "0.05")


@pytest.mark.parametrize(
    ("domain", "raw", "flags", "attrs", "field", "text", "expected"),
    [
        ("valve", "open", 4, {"current_position": 5}, "position", "100", 100),
        ("cover", "open", 4, {"current_position": 5}, "position", "0", 0),
        ("cover", "open", 128, {"current_tilt_position": 70}, "tilt_position", "24", 24),
        ("fan", "on", 1, {"percentage": 50, "percentage_step": 25}, "percentage", "75", 75),
        ("light", "on", 0, {"brightness": 200}, "brightness_pct", "70", 70),
        ("media_player", "playing", 4, {"volume_level": 0.6}, "volume_level", "73", 0.73),
        ("humidifier", "on", 0, {"humidity": 50, "min_humidity": 20, "max_humidity": 80}, "humidity", "65", 65),
        ("climate", "heat", 1, {"min_temp": 10, "max_temp": 30, "temperature": 20}, "temperature", "21,5", 21.5),
        ("water_heater", "eco", 1, {"min_temp": 35, "max_temp": 60, "temperature": 46}, "temperature", "48", 48),
        ("light", "on", 0, {"supported_color_modes": ["color_temp"], "color_temp_kelvin": 3000,
                           "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6000}, "color_temp_kelvin", "3245", 3245),
    ],
)
def test_exact_entry(domain, raw, flags, attrs, field, text, expected):
    state = State(domain + ".demo", raw, dict(attrs, supported_features=flags))
    editor = next(c for c in options(state).values() if c.editor and c.field == field)
    assert b"\tnumber|" in detail_rows(state)
    assert send(state, editor, text)[2] == {"entity_id": state.entity_id, field: expected}
    for invalid in ("-1", "99999", "1.23456", "nan", ""):
        with pytest.raises(ValueError):
            send(state, editor, invalid)
    with pytest.raises(ValueError):
        send(State(state.entity_id, raw), editor, text)
    if field == "brightness_pct":
        assert send(state, editor, "0") == ("light", "turn_off", {"entity_id": state.entity_id})

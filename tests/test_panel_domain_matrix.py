"""One reproducible state and expected service contract per panel domain."""

import asyncio
import os
import subprocess
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import Platform
from homeassistant.core import State
from homeassistant.util import dt

from custom_components.bticino_c300x import panel_controls, panel_tiles, smart_home

STAMP = "2026-01-01T10:00:00+00:00"
THERMAL = {"min_temp": 10, "max_temp": 65, "current_temperature": 20, "temperature": 22}
CHOICES = {"options": ["Eco", "Comfort"]}

# State, attributes and a required representative action (empty for status
# or a dedicated view, which must not grant an ordinary shortcut).
CASES = {
    "ai_task": (STAMP, {}, None),
    "air_quality": ("43", {}, None),
    "alarm_control_panel": ("disarmed", {"supported_features": 3}, None),
    "alert": ("on", {}, None),
    "assist_satellite": ("idle", {"supported_features": 1}, "announce"),
    "automation": ("on", {}, "trigger"),
    "binary_sensor": ("on", {"device_class": "window"}, None),
    "button": (STAMP, {}, "press"),
    "calendar": (
        "on",
        {"message": "Meeting", "start_time": STAMP, "supported_features": 1},
        "create_event",
    ),
    "camera": ("idle", {}, None),
    "climate": (
        "heat",
        dict(THERMAL, supported_features=1, hvac_modes=["heat", "off"]),
        "set_temperature",
    ),
    "configurator": ("configure", {}, None),
    "conversation": (STAMP, {}, None),
    "counter": ("4", {"minimum": 0, "maximum": 10}, "increment"),
    "cover": (
        "open",
        {
            "supported_features": 255,
            "current_position": 30,
            "current_tilt_position": 55,
        },
        "stop_cover",
    ),
    "date": ("2026-01-01", {}, "set_value"),
    "datetime": (STAMP, {}, "set_value"),
    "device_tracker": ("not_home", {"battery_level": 70}, None),
    "event": (STAMP, {"event_type": "ring"}, None),
    "fan": (
        "on",
        {
            "percentage": 40,
            "supported_features": 63,
            "oscillating": False,
            "direction": "forward",
            "preset_modes": ["eco", "sleep"],
        },
        "increase_speed",
    ),
    "geo_location": ("5", {"unit_of_measurement": "km"}, None),
    "group": ("on", {}, None),
    "humidifier": (
        "on",
        {
            "min_humidity": 25,
            "max_humidity": 75,
            "humidity": 50,
            "available_modes": ["normal", "eco"],
            "supported_features": 1,
        },
        "set_humidity",
    ),
    "image": (STAMP, {}, None),
    "image_processing": ("1", {}, "scan"),
    "infrared": ("unknown", {}, None),
    "input_boolean": ("off", {}, "turn_on"),
    "input_button": (STAMP, {}, "press"),
    "input_datetime": (
        "2026-01-01 10:00:00",
        {"has_date": True, "has_time": True},
        "set_datetime",
    ),
    "input_number": ("4", {"min": 0, "max": 10, "step": 0.5}, "set_value"),
    "input_select": ("Eco", CHOICES, "select_option"),
    "input_text": ("Hello", {"min": 0, "max": 32}, "set_value"),
    "lawn_mower": ("mowing", {"supported_features": 15}, "pause"),
    "light": (
        "on",
        {"brightness": 160, "supported_color_modes": ["brightness"]},
        "turn_off",
    ),
    "lock": ("locked", {"supported_features": 1}, None),
    "media_player": (
        "playing",
        {
            "media_title": "Radio",
            "volume_level": 0.4,
            "is_volume_muted": False,
            "supported_features": 63,
        },
        "media_pause",
    ),
    "notify": (STAMP, {}, "send_message"),
    "number": ("5", {"min": 0, "max": 10, "step": 1}, "set_value"),
    "persistent_notification": ("notifying", {"title": "Notice"}, None),
    "person": ("home", {}, None),
    "plant": (
        "ok",
        {
            "moisture": 50,
            "temperature": 20.5,
            "battery": 78,
            "unit_of_measurement_dict": {
                "temperature": "°C",
                "moisture": "%",
                "battery": "%",
            },
        },
        None,
    ),
    "proximity": ("2", {"unit_of_measurement": "km"}, None),
    "radio_frequency": ("unknown", {}, None),
    "remember_the_milk": ("connected", {}, None),
    "remote": ("on", {}, "turn_off"),
    "scene": (STAMP, {}, "turn_on"),
    "schedule": ("off", {}, None),
    "script": ("off", {}, "turn_on"),
    "select": ("Eco", CHOICES, "select_option"),
    "sensor": (
        "20.5",
        {"device_class": "temperature", "unit_of_measurement": "°C"},
        None,
    ),
    "siren": ("off", {"supported_features": 3}, "turn_on"),
    "stt": (STAMP, {}, None),
    "sun": ("above_horizon", {"elevation": 30}, None),
    "switch": ("on", {}, "turn_off"),
    "tag": (STAMP, {}, None),
    "text": ("Hello", {"min": 0, "max": 32}, "set_value"),
    "time": ("12:30:00", {}, "set_value"),
    "timer": ("active", {"duration": "0:02:00", "remaining": "0:01:00"}, "pause"),
    "timer_list": ("2", {"supported_features": 63}, "create_timer"),
    "todo": ("2", {"supported_features": 1}, "add_item"),
    "tts": (STAMP, {}, None),
    "update": (
        "on",
        {"installed_version": "1", "latest_version": "2", "supported_features": 1},
        "skip",
    ),
    "vacuum": ("cleaning", {"supported_features": 63}, "pause"),
    "valve": ("open", {"current_position": 30, "supported_features": 15}, "stop_valve"),
    "wake_word": (STAMP, {}, None),
    "water_heater": (
        "eco",
        dict(THERMAL, supported_features=3, operation_list=["eco", "off"]),
        "set_temperature",
    ),
    "weather": (
        "sunny",
        {"temperature": 22, "temperature_unit": "°C", "humidity": 45},
        None,
    ),
    "zone": ("2", {}, None),
}


def sample(domain):
    raw, attrs, _ = CASES[domain]
    if domain == "timer":
        attrs = {
            **attrs,
            "finishes_at": (dt.utcnow() + timedelta(seconds=60)).isoformat(),
        }
    return State(
        domain + ".example",
        raw,
        dict(attrs, friendly_name=domain.replace("_", " ").title()),
    )


def test_plant_readings_are_labels_only():
    state = sample("plant")
    rows = smart_home.detail_rows(state, de=True).decode().splitlines()
    assert [r.split("\t")[1] for r in rows[1:]] == [
        "Feuchte / 50 %",
        "Temperatur / 20.5 deg C",
        "Batterie / 78 %",
    ]
    assert all(r.startswith("?-\t") for r in rows[1:])
    assert not panel_controls.options(state)


def test_complete_domain_inventory():
    assert set(Platform) <= CASES.keys()
    assert list(CASES) == list(smart_home.PAGES["favorites"])


@pytest.mark.parametrize("domain", CASES)
def test_domain(domain):
    state = sample(domain)
    expected = CASES[domain][2]
    opts = {"entity": state.entity_id, "features": "auto", "vertical": True}
    panel_tiles.validate([opts], CASES)
    for de in (False, True):
        fields = (
            smart_home.tile(0, state.entity_id, state, style=opts, de=de)
            .strip()
            .split(b"\t")
        )
        assert len(fields) == 16 and fields[1] == domain.encode()
        assert fields[3] and fields[4] and fields[5]
        assert smart_home.detail_rows(state, de=de).startswith(b"?\n")
    actions = smart_home.describe(state)[1]
    controls = panel_controls.options(state)
    if expected is None:
        assert not actions and not controls
        return
    commands = [(service, key) for key, (service, _) in actions.items()]
    for key, c in controls.items():
        if c.editor:
            if c.unit:
                value = str(c.value[1])
            elif domain == "calendar":
                value = {
                    "date": "2026-02-02 Test",
                    "datetime": "2026-02-02 12:30 Test",
                    "range": "2026-02-02 12:30 13:30 Test",
                }[c.field]
            elif domain in ("input_number", "number", "counter", "timer", "timer_list"):
                value = "5"
            else:
                value = {
                    "date": "2026-02-02",
                    "time": "12:30",
                    "datetime": "2026-02-02 12:30",
                }.get(c.field, "Test")
            commands.append((c.service, f"={key} {value}"))
        else:
            commands.append((c.service, f"?{key}" + (" 500" if c.scale else "")))
    assert expected in dict(commands)
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )

    async def check():
        for service, command in commands:
            call.reset_mock()
            await smart_home.dispatch(
                hass, {0: state.entity_id}, "0 " + command, expanded=0
            )
            call.assert_awaited_once()
            assert call.await_args.args[:2] == (domain, service)
            assert call.await_args.args[2]["entity_id"] == state.entity_id
        hass.states[state.entity_id] = State(state.entity_id, "unavailable")
        with pytest.raises(ValueError):
            await smart_home.dispatch(
                hass, {0: state.entity_id}, "0 " + dict(commands)[expected], expanded=0
            )
        call.assert_awaited_once()

    asyncio.run(check())


def panel_binary():
    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build the host panel with make -C panel dev first")
    return binary


@pytest.mark.parametrize("domain", CASES)
def test_touch_detail(domain):
    binary = panel_binary()
    state = sample(domain)
    rows = []
    for vertical in (False, True):
        for gesture in panel_tiles.GESTURES:
            style = {
                "entity": state.entity_id,
                "features": "auto",
                "vertical": vertical,
                **dict.fromkeys(panel_tiles.GESTURES, "none"),
                gesture: "more-info",
            }
            panel_tiles.validate([style], CASES)
            rows.append(
                smart_home.tile(0, state.entity_id, state, style=style, de=vertical)
                + smart_home.detail_rows(state, de=vertical)
                + b"+\n"
            )
    result = subprocess.run(
        [binary, "--check-taps"],
        input=b"".join(rows),
        capture_output=True,
        timeout=5,
        check=True,
    )
    assert result.stdout.splitlines() == [b"V 0 0 48 0"] * len(rows) + [
        str(len(rows)).encode()
    ]


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        ("button", "Drücken"),
        ("input_button", "Drücken"),
        ("scene", "Szene starten"),
        ("valve", "30% offen"),
        ("weather", "Sonnig"),
        ("sensor", "20,5 deg C"),
        ("fan", "40%"),
        ("input_text", "Hello"),
        ("text", "Hello"),
        ("assist_satellite", "Leerlauf"),
        ("update", "Update verfügbar"),
    ],
)
def test_german_face(domain, expected):
    state = sample(domain)
    assert (
        smart_home.tile(0, state.entity_id, state, de=True).decode().split("\t")[4]
        == expected
    )


@pytest.mark.parametrize("domain", CASES)
def test_lost_entity(domain):
    state = sample(domain)
    offline = State(state.entity_id, "unavailable", dict(state.attributes))
    for obj in (None, offline):
        row = smart_home.tile(0, state.entity_id, obj, de=True).decode().split("\t")
        assert row[2] == "0" and row[5] == "warning"
        assert not smart_home.describe(obj)[1]
        assert not panel_controls.options(obj)


@pytest.mark.parametrize(
    ("feature", "domain"),
    [(f, d) for f, domains in panel_tiles.FEATURES.items() for d in sorted(domains)],
)
def test_feature_touch(feature, domain):
    binary = panel_binary()
    state = sample(domain)
    extra = {
        "climate": {
            "supported_features": 573 | 128,
            "min_humidity": 25,
            "max_humidity": 85,
            "humidity": 55,
            "fan_modes": ["auto", "low"],
            "preset_modes": ["eco", "home"],
            "swing_modes": ["off", "on"],
            "swing_horizontal_modes": ["left", "right"],
        },
        "light": {
            "supported_features": 4,
            "supported_color_modes": ["color_temp", "hs"],
            "min_color_temp_kelvin": 2200,
            "max_color_temp_kelvin": 6000,
            "color_temp_kelvin": 3000,
            "effect_list": ["Pulse", "Fade"],
        },
        "vacuum": {"fan_speed_list": ["low", "high"]},
        "water_heater": {"supported_features": 15, "away_mode": "off"},
        "remote": {"supported_features": 4, "activity_list": ["TV", "Radio"]},
        "media_player": {
            "supported_features": 68671 | 32768 | 262144 | 4096 | 256,
            "shuffle": False,
            "repeat": "one",
            "source_list": ["Radio", "TV"],
            "sound_mode_list": ["Movie", "Music"],
        },
    }
    state = State(
        state.entity_id, state.state, {**state.attributes, **extra.get(domain, {})}
    )
    opts = {"entity": state.entity_id, "features": feature}
    if feature in panel_tiles.panel_features.PRESETS:
        opts["presets"] = ["2.0", "5"] if feature == "number-presets" else ["25", "75"]
    if feature == "media-player-seek":
        state = State(
            state.entity_id,
            state.state,
            {
                **state.attributes,
                "media_duration": 120,
                "media_position": 60,
                "media_title": "Track",
            },
        )
    if feature == "light-color-favorites":
        opts["colors"] = ["#ffa500", "#11ccaa"]
    if feature == "counter-presets":
        opts["presets"] = ["2", "7"]
    if feature == "timer-presets":
        state = State(state.entity_id, "idle")
    panel_tiles.validate([opts], CASES)
    row = smart_home.tile(0, state.entity_id, state, style=opts)
    if feature in ("temperature-forecast", "precipitation-forecast"):
        row = row.rstrip() + b"\tWMon 20%\tWTue 30%\n"
    result = subprocess.run(
        [binary, "--check-feature"],
        input=row + b"+\n",
        capture_output=True,
        timeout=5,
        check=True,
    )
    command, count = result.stdout.decode().splitlines()
    assert count == "1"
    if feature in (
        "notify-message",
        "satellite-announce",
        "timer-duration",
        "counter-value",
        "siren-controls",
        "lock-commands",
        "lock-open-door",
        "date-set",
        "time-set",
        "text-set",
        "calendar-add",
        "todo-add",
        "light-color",
        "update-actions",
    ):
        assert b"\tD" in row
        assert command == "V 0 0 48 0"
        return
    if feature in (
        "temperature-forecast",
        "precipitation-forecast",
        "timer-progress",
        "counter-range",
        "bar-gauge",
        "gauge",
        "trend-graph",
        "select-options",
        "alarm-modes",
    ):
        assert command == "V 0 0 48 0"
        return
    call = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=call)
    )
    if feature in ("button", "numeric-input") or command.startswith(
        ("0 !", "0 range ")
    ):
        index, action = command.split(" ", 1)
        assert index == "0"
        asyncio.run(
            panel_tiles.activate(
                hass, {panel_tiles.TILES: [opts]}, state.entity_id, action
            )
        )
    else:
        asyncio.run(smart_home.dispatch(hass, {0: state.entity_id}, command))
    expected = {
        "select-neighbors": "select_option",
        "select-buttons": "select_option",
        "remote-activities": "turn_on",
        "media-player-mute": "volume_mute",
        "media-player-shuffle": "shuffle_set",
        "media-player-repeat": "repeat_set",
        "water-heater-away": "set_away_mode",
        "device-power": "turn_off",
        "automation-run": "trigger",
        "media-player-stop": "media_stop",
        "image-scan": "scan",
        "toggle": "turn_on" if state.state == "off" else "turn_off",
        "light-brightness": "turn_on",
        "fan-speed": "set_percentage",
        "valve-position": "set_valve_position",
        "cover-position": "set_cover_position",
        "valve-open-close": "stop_valve",
        "cover-open-close": "stop_cover",
        "target-temperature": "set_temperature",
        "button": "press",
        "media-player-playback": "media_pause",
        "numeric-input": "set_value",
        "cover-position-favorite": "set_cover_position",
        "cover-tilt-favorite": "set_cover_tilt_position",
        "valve-position-favorite": "set_valve_position",
        "light-brightness-presets": "turn_on",
        "fan-speed-presets": "set_percentage",
        "fan-speed-buttons": "decrease_speed",
        "media-player-volume-presets": "volume_set",
        "media-player-seek": "media_seek",
        "media-player-tracks": "media_previous_track",
        "humidity-presets": "set_humidity",
        "temperature-presets": "set_temperature",
        "number-presets": "set_value",
        "counter-presets": "set_value",
        "select-step": "select_option",
        "timer-adjust": "change",
        "number-steps": "set_value",
        "timer-presets": "start",
        "light-color-temp": "turn_on",
        "light-color-favorites": "turn_on",
        "cover-tilt-position": "set_cover_tilt_position",
        "media-player-volume-slider": "volume_set",
        "target-humidity": "set_humidity",
        "climate-hvac-modes": "set_hvac_mode",
        "climate-preset-modes": "set_preset_mode",
        "climate-fan-modes": "set_fan_mode",
        "climate-swing-modes": "set_swing_mode",
        "climate-swing-horizontal-modes": "set_swing_horizontal_mode",
        "fan-direction": "set_direction",
        "fan-oscillate": "oscillate",
        "fan-preset-modes": "set_preset_mode",
        "humidifier-modes": "set_mode",
        "light-effect": "turn_on",
        "media-player-source": "select_source",
        "media-player-sound-mode": "select_sound_mode",
        "vacuum-fan-speed": "set_fan_speed",
        "water-heater-operation-modes": "set_operation_mode",
        "cover-tilt": "open_cover_tilt",
        "media-player-volume-buttons": "volume_down",
        "counter-actions": "decrement",
        "timer-actions": "pause",
        "vacuum-commands": "pause",
        "lawn-mower-commands": "start_mowing",
        "humidifier-toggle": "turn_off",
    }
    call.assert_awaited_once()
    assert call.await_args.args[:2] == (domain, expected[feature])
    assert call.await_args.args[2]["entity_id"] == state.entity_id
    if feature == "automation-run":
        assert call.await_args.args[2]["skip_condition"] is False


@pytest.mark.parametrize("domain", CASES)
def test_tile_editor_roundtrip(domain):
    state = sample(domain)
    name = "Example"
    card = {
        "entity": state.entity_id,
        "type": "tile",
        "name": name,
        "color": "#12ab34",
        "icon": "mdi:home",
        "visibility": [
            {"condition": "state", "entity": state.entity_id, "state": state.state}
        ],
        "state_content": ["state", "last_changed"],
        "tap_action": {"action": "more-info"},
        "grid_options": {"columns": 6, "rows": 2},
        "features": [],
    }
    opts = panel_tiles.editable(card)
    panel_tiles.validate([opts], CASES)
    style = panel_tiles.settings({panel_tiles.TILES: [opts]})[state.entity_id]
    assert style["_columns"] == 6 and style["size"] == "medium"
    assert style["tap_action"] == "more-info"
    assert panel_tiles.visible(style, state)
    assert not panel_tiles.visible(style, State(state.entity_id, "unavailable"))
    face = smart_home.tile(0, state.entity_id, state, style=style).decode().split("\t")
    assert face[3] == name and face[5] == "house" and face[14] == "12ab34"
    assert face[4].endswith(" min")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    ("domain", "attrs", "features", "fields"),
    [
        (
            "light",
            {
                "brightness": 175,
                "supported_color_modes": ["color_temp"],
                "min_color_temp_kelvin": 2000,
                "max_color_temp_kelvin": 6000,
                "color_temp_kelvin": 4000,
            },
            ["light-brightness", "light-color-temp"],
            ["brightness_pct", "color_temp_kelvin"],
        ),
        (
            "cover",
            {
                "current_position": 66,
                "current_tilt_position": 40,
                "supported_features": 255,
            },
            ["cover-position", "cover-tilt-position"],
            ["position", "tilt_position"],
        ),
        (
            "media_player",
            {
                "supported_features": 68671,
                "source_list": ["Radio", "TV"],
                "sound_mode_list": ["Movie", "Music"],
            },
            ["media-player-source", "media-player-sound-mode"],
            ["source", "sound_mode"],
        ),
    ],
)
def test_feature_pair_native_touch(domain, attrs, features, fields, reverse):
    """Tap both rows, then switch the compact tile and tap its second control."""
    from custom_components.bticino_c300x.panel_session import PanelSession

    if reverse:
        features, fields = features[::-1], fields[::-1]
    entity = f"{domain}.example"
    state = State(entity, sample(domain).state, attrs)
    card = {"entity": entity, "features": [{"type": f} for f in features]}
    item = panel_tiles.editable(card)
    assert item == {"entity": entity, "features": features[0], "secondary": features[1]}
    options = {panel_tiles.TILES: panel_tiles.validate([item], CASES)}
    style = panel_tiles.settings(options)[entity]
    row = smart_home.tile(0, entity, state, style=style)
    result = subprocess.run(
        [panel_binary(), "--check-feature"],
        input=row + b"+\n",
        capture_output=True,
        timeout=5,
        check=True,
    )
    first, second, compact, count = result.stdout.decode().splitlines()
    assert count == "1"
    call = AsyncMock()
    session = PanelSession(
        hass=SimpleNamespace(
            states={entity: state}, services=SimpleNamespace(async_call=call)
        ),
        entry=SimpleNamespace(options=options, runtime_data=SimpleNamespace(feed=None)),
    )

    async def run():
        for command, field in zip(
            (first, second, compact), (*fields, fields[1]), strict=True
        ):
            await session._act({0: entity}, command, -1)
            call.assert_awaited_once()
            assert call.await_args.args[0] == domain
            payload = call.await_args.args[2]
            assert payload["entity_id"] == entity
            assert field in payload
            call.reset_mock()

    asyncio.run(run())


@pytest.mark.parametrize(
    "features",
    [
        ["light-brightness", "light-brightness"],
        ["light-brightness", "cover-position"],
        ["auto", "light-color-temp"],
        ["none", "light-color-temp"],
        ["light-brightness", "light-color-temp", "toggle"],
    ],
)
def test_bad_feature_pairs(features):
    with pytest.raises(ValueError):
        panel_tiles.validate(
            [{"entity": "light.example", "features": [{"type": f} for f in features]}],
            CASES,
        )


def test_native_renderer_all_feature_pairs():
    """Import and render both orders of each supported pair."""
    from itertools import permutations

    rows = []
    for domain in CASES:
        state = sample(domain)
        entity = state.entity_id
        choices = [
            f for f, domains in panel_tiles.FEATURES.items() if domain in domains
        ]
        for pair in permutations(choices, 2):
            if set(pair) == {"toggle", "humidifier-toggle"}:
                continue
            card = {
                "type": "tile",
                "entity": entity,
                "features": [{"type": f} for f in pair],
            }
            if "light-color-favorites" in pair:
                card["colors"] = ["#ffff00"]
            if any(f in panel_tiles.panel_features.PRESETS for f in pair):
                card["presets"] = ["25", "75"]
            item = panel_tiles.editable(card)
            panel_tiles.validate([item], CASES)
            for size in ("fill", "compact"):
                style = {**item, "size": size}
                row = smart_home.tile(0, entity, state, style=style)
                assert b"\t~" in row
                rows.append(row + smart_home.detail_rows(state) + b"+\n")
    result = subprocess.run(
        [panel_binary(), "--check-tiles"],
        input=b"".join(rows),
        capture_output=True,
        timeout=30,
        check=True,
    )
    assert int(result.stdout.strip()) == len(rows) > 0


@pytest.mark.parametrize("domain", ["select", "input_select"])
def test_neighbors_follow_current_choice(domain):
    key = domain + ".sample"
    opts = {"entity": key, "features": "select-neighbors"}
    settings = {panel_tiles.TILES: [opts]}
    attrs = {"options": ["Blue", "Red", "White", "Green"]}
    state = State(key, "Blue", attrs)
    row = smart_home.tile(0, key, state, style=opts).decode().strip().split("\t")
    assert [cell[11:] for cell in row[-3:-1]] == ["Green", "Red"]
    assert row[-1] == "+"
    call = AsyncMock()
    hass = SimpleNamespace(states={key: state}, services=SimpleNamespace(async_call=call))
    command = "!" + row[-2][1:11]
    asyncio.run(panel_tiles.activate(hass, settings, key, command))
    call.assert_awaited_once_with(domain, "select_option", {"entity_id": key, "option": "Red"}, blocking=True)
    hass.states[key] = State(key, "Red", attrs)
    with pytest.raises(ValueError):
        asyncio.run(panel_tiles.activate(hass, settings, key, command))


@pytest.mark.parametrize(
    "domain,value,color,icon",
    [
        ("vacuum", "error", "ff727d", "warning"),
        ("lawn_mower", "mowing", "72e2b7", None),
        ("timer", "paused", "ffd17c", None),
        ("assist_satellite", "listening", "72e2b7", "mic"),
        ("assist_satellite", "responding", "c5a5ff", "sound"),
        ("assist_satellite", "idle", "aebacc", "assist"),
    ],
)
def test_activity_appearance(domain, value, color, icon):
    state = State(f"{domain}.example", value)
    fields = (
        smart_home.tile(
            0,
            state.entity_id,
            state,
            style={"entity": state.entity_id, "size": "medium"},
        )
        .decode()
        .split("\t")
    )
    assert fields[14] == color
    if icon:
        assert fields[5] == icon


def test_ordered_dropdown_native_touch():
    entity = "climate.example"
    state = State(
        entity,
        "heat",
        {
            "hvac_modes": ["heat", "dry", "cool", "auto"],
            "fan_modes": ["high", "low"],
            "fan_mode": "low",
            "supported_features": 8,
        },
    )
    style = panel_tiles.editable(
        {
            "entity": entity,
            "features": [
                {
                    "type": "climate-hvac-modes",
                    "hvac_modes": ["cool", "dry", "heat", "auto"],
                },
                {
                    "type": "climate-fan-modes",
                    "style": "dropdown",
                    "fan_modes": ["high", "low"],
                },
            ],
        }
    )
    row = smart_home.tile(0, entity, state, style=style)
    result = subprocess.run(
        [panel_binary(), "--check-feature"],
        input=row + b"+\n",
        capture_output=True,
        timeout=5,
        check=True,
    )
    first, second, compact, count = result.stdout.decode().splitlines()
    assert count == "1" and second == compact
    assert first.startswith("0 !") and second.startswith("0 ^!")
    for command, opts, expected in [
        (first[2:], style, {"hvac_mode": "cool"}),
        (second[3:], panel_tiles.secondary(style), {"fan_mode": "high"}),
    ]:
        assert (
            panel_tiles.panel_features.resolve(state, opts["features"], command, opts)[
                1
            ]
            == expected
        )

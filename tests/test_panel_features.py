"""Exercise the same feature types HA publishes before JSON serialization."""

from enum import IntFlag
from importlib import import_module

import pytest
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.core import State

from custom_components.bticino_c300x.panel_access import _policy
from custom_components.bticino_c300x.panel_details import adjust, feature_mask
from custom_components.bticino_c300x.panel_extras import forecast_mask
from custom_components.bticino_c300x.smart_home import (
    PAGES,
    describe,
    detail_rows,
    tile,
)


class Feature(IntFlag):
    FIRST = 1


@pytest.mark.parametrize("domain", PAGES["favorites"])
def test_in_memory_and_serialized_features_agree(domain):
    name = domain
    # Use real platform flags where the panel consumes a feature set.
    classes = {
        "alarm_control_panel": "AlarmControlPanel",
        "calendar": "Calendar",
        "climate": "Climate",
        "cover": "Cover",
        "fan": "Fan",
        "humidifier": "Humidifier",
        "lawn_mower": "LawnMower",
        "light": "Light",
        "lock": "Lock",
        "media_player": "MediaPlayer",
        "remote": "Remote",
        "siren": "Siren",
        "todo": "TodoList",
        "update": "Update",
        "vacuum": "Vacuum",
        "valve": "Valve",
        "water_heater": "WaterHeater",
        "weather": "Weather",
    }
    flags = Feature.FIRST if name == "assist_satellite" else Feature(0)
    if name in classes:
        cls = getattr(
            import_module(f"homeassistant.components.{name}.const"),
            classes[name] + "EntityFeature",
        )
        flags = cls(sum(int(item) for item in cls))
    attrs = {
        "current_position": 32,
        "current_tilt_position": 55,
        "percentage": 60,
        "temperature": 21,
        "min_temp": 16,
        "max_temp": 26,
        "target_temp_step": 0.5,
        "target_temp_low": 19,
        "target_temp_high": 24,
        "humidity": 45,
        "min_humidity": 25,
        "max_humidity": 75,
    }
    modes = {
        "cover": "open",
        "valve": "open",
        "climate": "heat",
        "water_heater": "eco",
        "alarm_control_panel": "disarmed",
        "media_player": "playing",
        "lock": "locked",
        "siren": "off",
        "assist_satellite": "idle",
    }
    key = f"{name}.sample"
    for mode in (
        [modes[name], "heat_cool"] if name == "climate" else [modes.get(name, "on")]
    ):

        def render(mask, mode=mode):
            state = State(key, mode, dict(attrs, supported_features=mask))
            return (
                tile(0, key, state),
                describe(state),
                detail_rows(state),
                _policy(state, None)
                if name in ("lock", "alarm_control_panel")
                else None,
                forecast_mask(state),
            )

        result = render(flags)
        assert result == render(int(flags))
        if (
            name in ("cover", "valve", "climate", "water_heater", "fan")
            and mode != "heat_cool"
        ):
            assert int(result[0].split(b"\t")[8]) >= 0
        if name == "climate" and mode == "heat_cool":
            assert b"Lower target" in result[2]


def test_cover_actions_and_slider_are_independent():
    for mask in (CoverEntityFeature(15), 15):
        state = State(
            "cover.sample",
            "opening",
            {"supported_features": mask, "current_position": 30},
        )
        assert set(describe(state)[1]) == {"open", "stop", "close"}
        assert adjust(state, 750) == ("set_cover_position", {"position": 75})
        no_feedback = State("cover.sample", "open", {"supported_features": mask})
        assert describe(no_feedback)[1] == describe(state)[1]
        with pytest.raises(ValueError):
            adjust(no_feedback, 750)


@pytest.mark.parametrize("value", [True, False, -1, 1.0, "1", None, []])
def test_bad_flags_do_not_enable_actions(value):
    assert feature_mask(value) == 0
    assert (
        describe(State("cover.sample", "open", {"supported_features": value}))[1] == {}
    )

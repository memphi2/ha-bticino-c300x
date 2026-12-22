"""HA climate ranges use a pair of setpoints, never the single-target dial."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.climate.services import SET_TEMPERATURE_SCHEMA
from homeassistant.core import State

from custom_components.bticino_c300x.panel_controls import options
from custom_components.bticino_c300x.panel_details import adjust
from custom_components.bticino_c300x.smart_home import (
    describe,
    detail_rows,
    dispatch,
    tile,
)


def climate(mode="heat_cool", **attrs):
    return State(
        "climate.example",
        mode,
        {
            "current_temperature": 21,
            "temperature": 20,
            "target_temp_low": 19.5,
            "target_temp_high": 23,
            "target_temp_step": 0.5,
            "min_temp": 16,
            "max_temp": 26,
            "supported_features": 3,
            **attrs,
        },
    )


def test_both_targets_in_each_request():
    state = climate()
    service = AsyncMock()
    hass = SimpleNamespace(
        states={state.entity_id: state}, services=SimpleNamespace(async_call=service)
    )

    def press(command):
        asyncio.run(dispatch(hass, {0: state.entity_id}, "0 " + command, expanded=0))

    assert b"19.5-23" in tile(0, state.entity_id, state)
    assert b"Untergrenze" in detail_rows(state, de=True)
    assert b"Obergrenze" in detail_rows(state, de=True)
    with pytest.raises(ValueError):
        adjust(state, 500)

    commands = ["less", "more", *("?" + key for key in options(state))]
    assert len(commands) == 6
    for cmd, (low, high) in zip(
        commands,
        [(19, 22.5), (20, 23.5), (19, 23), (20, 23), (19.5, 22.5), (19.5, 23.5)],
        strict=True,
    ):
        press(cmd)
        expected = {
            "entity_id": state.entity_id,
            "target_temp_low": low,
            "target_temp_high": high,
        }
        SET_TEMPERATURE_SCHEMA(expected)
        service.assert_awaited_with(
            "climate", "set_temperature", expected, blocking=True
        )
    hass.states[state.entity_id] = climate(target_temp_high=25)
    with pytest.raises(ValueError):
        press(commands[2])
    assert service.await_count == 6


def test_range_bounds_and_modes():
    both = climate(target_temp_low=16, target_temp_high=26)
    assert not describe(both)[1]
    assert len(options(both)) == 2
    for c in options(climate(target_temp_low=23)).values():
        _, args = c.resolve(None)
        assert args["target_temp_low"] <= args["target_temp_high"]
    assert adjust(climate("heat"), 500) == ("set_temperature", {"temperature": 21})
    (editor,) = options(climate("heat")).values()
    assert editor.typed(climate("heat"), "21.5") == ("set_temperature", {"temperature": 21.5})
    assert len(options(climate("auto", supported_features=2))) == 4


@pytest.mark.parametrize(
    "attrs",
    [
        {"target_temp_low": None},
        {"target_temp_low": 24},
        {"target_temp_high": float("inf")},
        {"target_temp_step": 0},
        {"target_temp_step": True},
        {"supported_features": 0},
    ],
)
def test_bad_range_is_read_only(attrs):
    state = climate(**attrs)
    assert not options(state)
    assert not describe(state)[1]
    with pytest.raises(ValueError):
        adjust(state, 500)


@pytest.mark.parametrize(
    ("domain", "step", "target", "expected"),
    [
        ("climate", 0.5, 20.5, 21.5),
        ("climate", 0.25, 20.25, 21.75),
        ("water_heater", 1, 21, 22),
    ],
)
def test_dial_receives_step_and_reported_target(domain, step, target, expected):
    state = State(
        f"{domain}.example",
        "heat",
        {
            "temperature": target,
            "min_temp": 16,
            "max_temp": 26,
            "target_temp_step": step,
            "supported_features": 1,
        },
    )
    fields = tile(0, state.entity_id, state).decode().split("\t")
    assert fields[10] == f"26:{step}:{target}"
    assert adjust(state, 573) == ("set_temperature", {"temperature": expected})

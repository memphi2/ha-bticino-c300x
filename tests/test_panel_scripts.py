"""Only the current tile can request a configured script."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import State

from custom_components.bticino_c300x.panel_catalog import Catalog
from custom_components.bticino_c300x.panel_scripts import validate
from custom_components.bticino_c300x.smart_home import (
    PAGES,
    _text,
    detail_rows,
    dispatch,
)

ROW = {"tile": "sensor.room", "label": "Licht", "script": "script.lights"}


@pytest.mark.parametrize(
    "bad",
    [
        {"script": "light.test"},
        {"script": "script.all"},
        {"tile": "lock.door"},
        {"tile": "alarm_control_panel.home"},
        {"tile": "weather.home"},
        {"label": "x" * 25},
        {"label": "\n"},
        {"data": {}},
        {"label": " "},
    ],
)
def test_bad_script(bad):
    with pytest.raises(ValueError):
        validate([ROW | bad], PAGES["favorites"], _text)


def test_script_button_scoped_to_open_card():
    sensor = State(ROW["tile"], "21")
    hass = SimpleNamespace(
        states={sensor.entity_id: sensor, ROW["script"]: State(ROW["script"], "off")},
        services=SimpleNamespace(async_call=AsyncMock()),
    )
    scripts = validate([ROW], PAGES["favorites"], _text)
    line = detail_rows(sensor, de=True, scripts=scripts).decode().splitlines()[1]
    assert "Skript / Licht" in line and "script.lights" not in line
    command = line.split("\t")[0]

    def tap(items, expanded=0, suffix=""):
        asyncio.run(
            dispatch(
                hass,
                {0: sensor.entity_id},
                "0 " + command + suffix,
                expanded=expanded,
                scripts=items,
            )
        )

    tap(scripts)
    hass.services.async_call.assert_awaited_once_with(
        "script", "turn_on", {"entity_id": ROW["script"]}, blocking=True
    )
    for items, index, suffix in (
        ([], 0, ""),
        (scripts, 1, ""),
        (scripts, 0, " 10"),
        ([ROW | {"script": "script.other"}], 0, ""),
    ):
        with pytest.raises(ValueError):
            tap(items, index, suffix)
    hass.states[ROW["script"]] = State(ROW["script"], "unavailable")
    with pytest.raises(ValueError):
        tap(scripts)
    hass.states[sensor.entity_id] = State(sensor.entity_id, "unavailable")
    assert detail_rows(hass.states[sensor.entity_id], scripts=scripts) == b"?\n"
    assert hass.services.async_call.await_count == 1


def test_script_limit_and_slider_order():
    with pytest.raises(ValueError):
        validate([ROW, ROW], PAGES["favorites"], _text)
    with pytest.raises(ValueError):
        validate([ROW | {"label": str(i)} for i in range(9)], PAGES["favorites"], _text)
    player = State(
        "media_player.tv",
        "playing",
        {"supported_features": 2052, "source_list": [str(i) for i in range(80)]},
    )
    menu = Catalog(None, asyncio.Event(), False)
    menu.select(player.entity_id)
    scripts = [ROW | {"tile": player.entity_id}]
    lines = detail_rows(player, scripts=scripts, catalog=menu).splitlines()
    assert lines[1] == b"?^0 11" and b"Volume" in lines[2] and len(lines) == 9
    for page in range(1, 11):
        menu.turn(page)
        lines = detail_rows(player, scripts=scripts, catalog=menu).splitlines()
    assert b"Script / Licht" in lines[-1]


def test_tile_reference_matches_domains():
    import re
    from pathlib import Path

    from custom_components.bticino_c300x.smart_home import PAGES

    doc = Path(__file__).parents[1] / "docs/classe-300x/panel-entities.md"
    if not doc.is_file():
        pytest.skip("The panel tile reference is not part of this checkout")
    text = doc.read_text()
    documented = {
        key
        for row in text.splitlines()
        if row.startswith("| `")
        for key in re.findall(r"`([a-z_]+)`", row.split("|")[1])
    }
    assert documented == set(PAGES["favorites"])


@pytest.mark.parametrize("data", [None, [ROW] * 65])
def test_reject_invalid_script_collection(data):
    with pytest.raises(ValueError, match="Invalid script list"):
        validate(data, PAGES["favorites"], _text)

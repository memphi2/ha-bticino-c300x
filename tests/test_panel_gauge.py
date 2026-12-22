"""Gauge thresholds, pointer and settings round trip."""

import pytest
from PIL import ImageColor

from custom_components.bticino_c300x import panel_boards, panel_canvas, panel_card_flow


def room():
    return {"card": "gauge", "settings": {}, "entities": ["sensor.power"]}


def test_gauge_reverse_thresholds():
    card = room()
    settings = {
        "min": 0,
        "max": 100,
        "needle": True,
        "green": 60,
        "yellow": 30,
        "red": 0,
    }
    panel_card_flow.save(card, panel_card_flow.form(card)(settings))
    assert card["settings"] == settings
    assert panel_card_flow.form(card)({})["needle"]
    c = panel_canvas.Canvas(False)
    panel_canvas._dial(c, 150, 150, 100, 100, settings)
    for pt, color in [
        ((56, 150), "#ff7986"),
        ((150, 56), "#ffce71"),
        ((244, 150), c.color(1)),
    ]:
        assert c.im.getpixel(pt) == ImageColor.getrgb(color)


@pytest.mark.parametrize(
    "opts", [{"needle": 1}, {"green": float("inf")}, {"green": 20, "yellow": 20}]
)
def test_gauge_invalid(opts):
    card = room()
    with pytest.raises(ValueError):
        panel_boards.validate({**card, "settings": opts}, card["entities"])


def test_gauge_pointer_only_when_available():
    c = panel_canvas.Canvas(False)
    settings = {"needle": True}
    panel_canvas._dial(c, 150, 150, 100, None, settings)
    assert c.im.getpixel((150, 56)) == ImageColor.getrgb("#334458")
    panel_canvas._dial(c, 150, 150, 100, 50, settings)
    assert c.im.getpixel((150, 56)) == ImageColor.getrgb(panel_canvas.WHITE)


def test_named_color_and_empty_input():
    from custom_components.bticino_c300x import panel_gauge

    assert panel_gauge.opaque("deep-orange") == "#ff5722"
    with pytest.raises(ValueError):
        panel_gauge.opaque(" ")


def test_page_segments_override_severity_and_replace_measurements(monkeypatch):
    from homeassistant.core import State

    card = room()
    settings = {
        "min": 0,
        "max": 100,
        "needle": True,
        "yellow": 35,
        "color": "orange",
        "unit": "kW",
        "segments": [
            {"from": 75, "color": "#f00", "label": "High"},
            {"from": 0, "color": "#04a"},
        ],
    }
    panel_card_flow.save(card, panel_card_flow.form(card)(settings))
    opts = card["settings"]
    assert opts["segments"] == [
        {"from": 0, "color": "#0044aa"},
        {"from": 75, "color": "#ff0000", "label": "High"},
    ]
    assert opts["color"] == "#ffa500"
    c = panel_canvas.Canvas(False)
    panel_canvas._dial(c, 150, 150, 100, 10, opts)
    assert c.im.getpixel((150, 56)) == (0, 68, 170)
    assert c.im.getpixel((244, 150)) == (255, 0, 0)
    labels = []
    monkeypatch.setattr(c, "text", lambda x, y, label, *args: labels.append(label))
    for raw in ("74", "75", "unavailable"):
        panel_canvas.gauges(
            c, [(0, "sensor.power", "Output", raw, State("sensor.power", raw))], opts, 0
        )
    assert labels == ["74 kW", "Output", "High", "Output", "unavailable", "Output"]


@pytest.mark.parametrize(
    "opts",
    [
        {"unit": "x\ny"},
        {"segments": [{"from": 2, "color": "orange", "label": "x" * 49}]},
        {"segments": [{"from": 2, "color": "red", "label": False}]},
    ],
)
def test_bad_page_fields(opts):
    card = room()
    with pytest.raises(ValueError):
        panel_boards.validate({**card, "settings": opts}, card["entities"])


@pytest.mark.parametrize("kind", ["grid", "horizontal-stack", "vertical-stack"])
def test_nested_gauge_uses_tile_scale(kind):
    import asyncio

    asyncio.run(_nested_gauge(kind))


async def _nested_gauge(kind):
    import asyncio
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock, Mock

    from homeassistant.core import State

    from custom_components.bticino_c300x.panel_gauge import child_scale

    key = "sensor.power"
    settings = {"children": {key: "gauge"}}
    room = {"card": kind, "settings": settings}
    style = {
        "min": -50,
        "max": 50,
        "color": "green",
        "needle": True,
        "segments": [{"from": 10, "color": "#ff0000"}],
        "tap_action": "none",
    }
    expected = {
        "min": -50,
        "max": 50,
        "color": "#4caf50",
        "needle": True,
        "segments": style["segments"],
    }
    assert child_scale(style) == expected
    assert child_scale({"color": "#456abc"}) == {"color": "#456abc"}
    assert child_scale({}) == {}
    hass = Mock()
    hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *args: fn(*args))
    feed = panel_boards.Boards(
        hass, {key: style}, asyncio.Event(), False, {"page": room}
    )
    feed.select("page", {112: key})
    feed.job = asyncio.current_task()
    rows = [(112, key, "Power", "0 W", State(key, "0"))]
    now = datetime.now(UTC)
    await feed.load(rows, now, None)
    assert "scales" not in settings

    def draw(opts):
        return panel_canvas.render(
            kind, opts, rows, now, False, {}, None, None, 0, (0, 0), 0
        )[0]

    assert feed.packet == draw({**settings, "scales": {key: expected}})
    assert feed.packet != draw(settings)
    assert [action for _, action in feed.targets] == [112]

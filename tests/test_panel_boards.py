"""Synthetic page data through the native display protocol."""

import io
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from homeassistant.core import State
from PIL import Image, ImageChops, ImageStat

from custom_components.bticino_c300x import (
    panel_boards,
    panel_camera,
    panel_canvas,
    panel_pages,
)


def scene(kind):
    now = datetime(2026, 8, 12, 14, 30, tzinfo=UTC)
    rows = []
    data = {}
    background = io.BytesIO()
    Image.new("RGB", (900, 400), "#485666").save(background, "PNG")
    for n, (name, value) in enumerate(
        [("Kitchen", 33), ("Office", 62), ("Garden", 17)]
    ):
        key = f"sensor.example_{n}"
        attrs = {
            "latitude": 10 + n * 0.002,
            "longitude": 20 + n * 0.006,
            "unit_of_measurement": "W",
        }
        state = State(
            key, "on" if kind == "alert" else str(value), attrs, last_updated=now
        )
        rows.append(
            (112 + n, key, name, "On" if kind == "alert" else f"{value} W", state)
        )
        data[key] = [
            {"start": (now - timedelta(hours=h)).timestamp(), "mean": value + h % 4 * 3}
            if kind in ("statistics-graph", "statistic")
            else State(
                key,
                str(value + h % 4 * 3),
                attrs,
                last_updated=now - timedelta(hours=h),
            )
            for h in range(23 if kind in ("statistics-graph", "statistic") else 6, 0, -1)
        ]
    opts = {
        "markdown": {
            "content": "# Overview\n- Kitchen {sensor.example_0}\n- Office {sensor.example_1}"
        },
        "picture-elements": {"image": "image.plan"},
        "picture-glance": {"image": "image.plan"},
        "conditional": {"entity": rows[0][1], "state": "33"},
        "clock": {"analog": True},
        "gauge": {"yellow": 30, "red": 60},
    }.get(kind, {})
    room = {
        "name": kind,
        "entities": [r[1] for r in rows],
        "card": kind,
        "settings": opts,
    }
    assert panel_pages.layout({panel_pages.ROOMS: [room]})[1][0]["card"] == kind
    if kind == "map":
        from custom_components.bticino_c300x.panel_map import point

        data = {key: [point(state) for state in states] for key, states in data.items()}
    return panel_canvas.render(
        kind,
        opts,
        rows,
        now,
        False,
        data,
        panel_canvas.fit_background(background.getvalue())
        if kind in ("picture-elements", "picture-glance")
        else None,
        None,
        0,
        (0, 0),
        0,
    )


def preview(kind, jpeg, *, detail=False):
    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build host panel first")
    command = "MAP 7\t" if kind == "map" else "BOARD 7"
    layout = f"!E00000003000000:7:0060\n~7\tstar\t{kind}\n{command}\n+\n".encode()
    slot = 112
    if detail:
        layout = b"!E10000000000000:0:0060\nMAP 0\tDemo\n+\n"
        slot = 0
    ppm = subprocess.run(
        [binary, "--detail" if detail else "--preview"],
        input=layout + panel_camera.packet(slot, "B", 988, 424, jpeg, 1),
        capture_output=True,
        check=True,
        timeout=5,
    ).stdout
    return Image.open(io.BytesIO(ppm))


@pytest.mark.parametrize("kind", panel_boards.KINDS[1:])
def test_card(kind):
    jpeg, targets = scene(kind)
    image = Image.open(io.BytesIO(jpeg))
    assert image.size == (988, 424)
    assert max(ImageStat.Stat(image).stddev) > 6
    if kind not in ("markdown", "date", "clock"):
        assert any(action == 112 for _, action in targets)


@pytest.mark.parametrize("kind", panel_boards.KINDS[1:])
def test_display(kind):
    jpeg, _ = scene(kind)
    actual = preview(kind, jpeg).crop((18, 78, 1006, 502))
    diff = ImageChops.difference(Image.open(io.BytesIO(jpeg)), actual)
    assert max(ImageStat.Stat(diff).mean) < 6


@pytest.mark.parametrize(
    ("kind", "opts"),
    [
        ("map", {"tiles": True}),
        ("map", {"zoom": 0}),
        ("map", {"url": "external"}),
        ("grid", {"columns": 0}),
        ("gauge", {"min": 100}),
        ("conditional", {"entity": "sensor.other", "state": "on"}),
        ("picture-elements", {"image": "file.path"}),
        ("picture-glance", {"image": "file.path"}),
        ("picture-glance", {"image": "image.plan", "positions": {}}),
        ("markdown", {"content": ""}),
    ],
)
def test_bad_options(kind, opts):
    with pytest.raises(ValueError):
        panel_boards.validate({"card": kind, "settings": opts}, ["sensor.x"])


def test_native_person_detail_map():
    jpeg, _ = scene("map")
    actual = preview("map", jpeg, detail=True).crop((18, 78, 1006, 502))
    diff = ImageChops.difference(Image.open(io.BytesIO(jpeg)), actual)
    assert max(ImageStat.Stat(diff).mean) < 6


def test_offline_map(tmp_path):
    folder = tmp_path / "1" / "1"
    folder.mkdir(parents=True)
    Image.new("RGB", (256, 256), "#ff0000").save(folder / "1.png")
    state = State("person.a", "home", {"latitude": 0, "longitude": 0})
    jpeg, hits = panel_canvas.render(
        "map",
        {"tiles": True, "attribution": "Example", "zoom": 1},
        [(112, "person.a", "Test", "home", state)],
        datetime.now(UTC),
        False,
        {},
        None,
        tmp_path,
        0,
        (0, 0),
        0,
    )
    assert Image.open(io.BytesIO(jpeg)).getpixel((600, 300))[0] > 230
    assert {"+", "-", "reset", 112}.issubset({action for _, action in hits})


def test_offline_map_ignores_tiles_linked_outside_the_folder(tmp_path):
    outside = tmp_path / "outside.png"
    Image.new("RGB", (256, 256), "#ff0000").save(outside)
    root = tmp_path / "tiles"
    (root / "1" / "1").mkdir(parents=True)
    (root / "1" / "1" / "1.png").symlink_to(outside)
    state = State("person.a", "home", {"latitude": 0, "longitude": 0})
    jpeg, _ = panel_canvas.render(
        "map",
        {"tiles": True, "attribution": "Example", "zoom": 1},
        [(112, "person.a", "Test", "home", state)],
        datetime.now(UTC),
        False,
        {},
        None,
        root,
        0,
        (0, 0),
        0,
    )
    assert Image.open(io.BytesIO(jpeg)).getpixel((600, 300))[0] < 120


def test_navigation_is_bound_to_the_displayed_frame():
    import asyncio

    feed = panel_boards.Boards(
        None, {}, asyncio.Event(), True, {7: {"card": "map", "settings": {}}}
    )
    feed.select(7, {112: "sensor.example_0"})
    feed.serial = 2
    _, feed.targets = scene("map")

    def tap(action, serial=2):
        left, top, right, bottom = next(
            box for box, target in feed.targets if target == action
        )
        return feed.touch(serial, (left + right) // 2, (top + bottom) // 2)

    assert tap(112, 1) is None
    assert tap(112) == 112
    tap("+")
    assert feed.zoom == 1
    tap((220, 0))
    assert feed.pan == (220, 0)
    tap("reset")
    assert feed.pan == (0, 0) and feed.zoom == 0
    feed.select(None, {})
    assert not feed.targets and feed.update() is None


def test_map_zoom_stays_within_the_rendered_frame(monkeypatch):
    import asyncio

    feed = panel_boards.Boards(
        None, {}, asyncio.Event(), True, {7: {"card": "map", "settings": {}}}
    )
    feed.select(7, {112: "sensor.example_0"})
    feed.serial = 2
    _, feed.targets = scene("map")
    base = feed.targets.base_zoom
    box = next(box for box, target in feed.targets if target == "+")
    for _ in range(25):
        feed.touch(2, box[0] + 1, box[1] + 1)
    assert base + feed.zoom == 19
    box = next(box for box, target in feed.targets if target == "-")
    feed.touch(2, box[0] + 1, box[1] + 1)
    assert base + feed.zoom == 18
    assert feed.touch(2, -1, box[1] + 1) is None and base + feed.zoom == 18
    labels = []
    original = panel_canvas.Canvas.text

    def text(self, x, y, label, *args, **kwargs):
        labels.append(label)
        return original(self, x, y, label, *args, **kwargs)

    monkeypatch.setattr(panel_canvas.Canvas, "text", text)
    state = State("person.a", "home", {"latitude": 0, "longitude": 0})
    panel_canvas.render(
        "map",
        {"tiles": True, "attribution": "x" * 200, "zoom": 3},
        [(112, "person.a", "Test", "home", state)],
        datetime.now(UTC),
        False,
        {},
        None,
        None,
        0,
        (0, 0),
        0,
    )
    assert "Z3" in labels


def test_private_and_hidden_entities(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    draw = Mock(return_value=(b"frame", []))
    monkeypatch.setattr(panel_boards, "render", draw)

    async def run():
        states = {
            "input_text.pin": State("input_text.pin", "123", {"mode": "password"}),
            "light.office": State("light.office", "off"),
        }
        feed = panel_boards.Boards(
            SimpleNamespace(states=states, async_add_executor_job=asyncio.to_thread),
            {"light.office": {"visibility": "state", "states": ["on"]}},
            asyncio.Event(),
            False,
            {7: {"card": "entities", "settings": {}}},
        )
        feed.select(7, {112: "input_text.pin", 113: "light.office"})
        assert feed.update() is None
        await feed.job
        assert feed.update() == b"frame"
        assert draw.call_args.args[2] == []
        feed.next_draw = 0
        assert feed.update() is None
        assert feed.job is None
        await feed.close()

    asyncio.run(run())


def test_activity_draws_history_not_live_values(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    key = "sensor.power"
    clock = [0]
    draw = Mock(wraps=panel_boards.render)
    history = Mock(return_value={key: [State(key, "42")]})
    monkeypatch.setattr(panel_boards, "monotonic", lambda: clock[0])
    monkeypatch.setattr(panel_boards, "get_instance", lambda hass: hass)
    monkeypatch.setattr(panel_boards, "_history", history)
    monkeypatch.setattr(panel_boards, "render", draw)

    async def run():
        states = {}
        hass = SimpleNamespace(states=states, async_add_executor_job=asyncio.to_thread)
        feed = panel_boards.Boards(
            hass, {}, asyncio.Event(), False, {7: {"card": "activity", "settings": {}}},
        )
        feed.select(7, {112: key})

        async def sample(second, name="Power"):
            clock[0] = second
            states[key] = State(key, str(second), {"friendly_name": name})
            feed.update()
            if feed.job:
                await feed.job

        for second in range(10):
            await sample(second)
        assert (history.call_count, draw.call_count) == (1, 1)
        await sample(10, "Meter")
        feed.index = 1
        await sample(11, "Meter")
        assert (history.call_count, draw.call_count) == (1, 3)
        feed.select(None, {})
        feed.select(7, {112: key})
        await sample(59, "Meter")
        assert (history.call_count, draw.call_count) == (1, 4)
        await sample(60, "Meter")
        assert (history.call_count, draw.call_count) == (2, 5)
        feed.rooms[7]["settings"]["hours"] = 12
        feed.select(7, {112: key})
        await sample(61, "Meter")
        assert history.call_count == 3
        await feed.close()

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["statistics-graph", "statistic"])
def test_statistics_only_draws_completed_hours_and_retries_gaps(monkeypatch, kind):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    key = "sensor.power"
    hour = datetime(2026, 8, 12, 14, tzinfo=UTC)
    now = [hour + timedelta(seconds=20)]
    data = {key: [{"start": hour.timestamp() - 3600, "mean": 12}]}
    fetch = AsyncMock(return_value=data)
    draw = Mock(return_value=(b"plot", []))
    monkeypatch.setattr(panel_boards.dt, "now", lambda: now[0])
    monkeypatch.setattr(panel_boards, "monotonic", lambda: now[0].timestamp())
    monkeypatch.setattr(panel_boards.panel_history, "fetch", fetch)
    monkeypatch.setattr(panel_boards, "render", draw)

    async def run():
        states = {}
        hass = SimpleNamespace(states=states, async_add_executor_job=asyncio.to_thread)
        feed = panel_boards.Boards(
            hass, {}, asyncio.Event(), False, {7: {"card": kind, "settings": {}}},
        )
        feed.select(7, {112: key})

        async def sample(seconds, name="Power"):
            now[0] = hour + timedelta(seconds=seconds)
            states[key] = State(key, str(seconds), {"friendly_name": name}, last_updated=now[0])
            feed.update()
            if feed.job:
                await feed.job

        for seconds in (20, 930, 1840, 2750, 3610):
            await sample(seconds)
        assert fetch.await_count == 1
        assert draw.call_count == 1
        assert draw.call_args.args[3] == hour
        await sample(3611, "Meter")
        assert draw.call_count == 2 and fetch.await_count == 1
        await sample(3616)
        assert fetch.await_args.args[2] == hour + timedelta(hours=1)
        await sample(3650)
        assert fetch.await_count == 2
        await sample(3677)
        await sample(3740)
        assert fetch.await_count == 3
        await feed.close()

    asyncio.run(run())


def test_empty_clock_has_tab():
    mapping = {}
    tabs, _, _ = panel_pages.navigation(
        {panel_pages.ROOMS: [{"name": "Time", "card": "clock"}]}, mapping
    )
    assert tabs == [7] and mapping == {112: "_empty"}


def test_trails_include_position_changes(monkeypatch):
    from unittest.mock import Mock

    from homeassistant.components.recorder import history

    from custom_components.bticino_c300x.panel_map import point

    states = [State("person.a", "home", {"latitude": 10, "longitude": n}) for n in range(130)]
    query = Mock(return_value={"person.a": states})
    monkeypatch.setattr(history, "get_significant_states", query)
    data = panel_boards._history(None, ["person.a"], 1, True)
    assert query.call_args.kwargs["significant_changes_only"] is False
    assert data["person.a"] == [point(state) for state in states[2:]]


def test_map_requests_history_only_for_visible_points(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from homeassistant.components.recorder import history

    trail = [
        State("person.a", "home", {"latitude": 0, "longitude": 0, "friendly_name": "Private"}),
        State("person.a", "unavailable", {"latitude": 10, "longitude": 20}),
        State("person.a", "home", {"latitude": 10, "longitude": 200}),
    ]
    monkeypatch.setattr(history, "get_significant_states", lambda *a, **kw: {"person.a": trail})
    read = AsyncMock(side_effect=asyncio.to_thread)
    monkeypatch.setattr(panel_boards, "get_instance", lambda hass: SimpleNamespace(async_add_executor_job=read))
    draw = Mock(return_value=(b"map", []))
    monkeypatch.setattr(panel_boards, "render", draw)

    async def run():
        states = {"person.a": State("person.a", "unknown"), "person.b": State("person.b", "home")}
        feed = panel_boards.Boards(
            SimpleNamespace(states=states, async_add_executor_job=asyncio.to_thread),
            {}, asyncio.Event(), False, {7: {"card": "map", "settings": {"hours": 6}}},
        )
        feed.select(7, {112: "person.a", 113: "person.b"})
        feed.update()
        await feed.job
        read.assert_not_awaited()
        states["person.a"] = State("person.a", "home", {"latitude": 10, "longitude": 20})
        feed.next_draw = 0
        feed.update()
        await feed.job
        read.assert_awaited_once()
        assert read.await_args.args[2] == ["person.a"]
        # Only the projected origin survives in the cache and render input.
        assert feed.data == draw.call_args.args[5] == {"person.a": [(0.5, 0.5)]}
        feed.select(None, {})
        assert feed.data == {}
        await feed.close()

    asyncio.run(run())


def test_area_switch_only_for_pinned_selected_entities():
    import asyncio
    from types import SimpleNamespace

    key = "switch.example"
    opts = {"area_controls": [key]}
    state = State(key, "on")
    rooms = {7: panel_boards.validate({"card": "area", "settings": opts}, [key])}
    hass = SimpleNamespace(states={key: state})
    feed = panel_boards.Boards(hass, {}, asyncio.Event(), False, rooms)
    feed.select(7, {112: key})
    rows = [(112, key, "Outlet", "On", state)]
    _, feed.targets = panel_canvas.render(
        "area", opts, rows, datetime.now(UTC), False, {}, None, None, 0, (0, 0), 0
    )
    rect, action = feed.targets[-1]
    assert action == ("power", 112, "on")
    assert feed.touch(0, rect[0], rect[1]) == action
    assert feed.touch(1, rect[0], rect[1]) is None
    hass.states[key] = State(key, "off")
    assert feed.touch(0, rect[0], rect[1]) is None
    for target in ("switch.other", "lock.example", "switch.all"):
        with pytest.raises(ValueError):
            panel_boards.validate(
                {"card": "area", "settings": {"area_controls": [target]}},
                [key, "lock.example", "switch.all"],
            )


def test_picture_reuses_scaled_background_until_image_changes(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    source = io.BytesIO()
    Image.new("RGB", (1600, 800)).save(source, "PNG")
    fetch = AsyncMock(return_value=SimpleNamespace(content=source.getvalue()))
    monkeypatch.setattr(panel_boards.ha_image, "async_get_image", fetch)

    async def run():
        states = {"image.plan": State("image.plan", "1")}
        feed = panel_boards.Boards(
            SimpleNamespace(states=states, async_add_executor_job=asyncio.to_thread),
            {},
            asyncio.Event(),
            False,
            {7: {"card": "picture-elements", "settings": {"image": "image.plan"}}},
        )
        feed.select(7, {112: "sensor.temp"})
        for value in ("20", "21", "22"):
            states["image.plan"] = State(
                "image.plan", "2" if value == "22" else "1", {"label": value}
            )
            states["sensor.temp"] = State("sensor.temp", value)
            feed.next_draw = 0
            assert feed.update() is None
            await feed.job
            assert feed.update()
            assert feed.background.size == (848, 424)
            assert fetch.await_count == (2 if value == "22" else 1)
        await feed.close()
        assert feed.background is None

    asyncio.run(run())


def test_paged_board_turns_only_its_displayed_frame():
    import asyncio

    feed = panel_boards.Boards(
        None, {}, asyncio.Event(), True, {7: {"card": "entities", "settings": {}}}
    )
    feed.select(7, {112: "sensor.example_0"})
    feed.serial = 2
    feed.targets = [((0, 0, 10, 10), 112)]
    assert not feed.paged
    feed.turn(2, 1)
    assert feed.index == 0 and not feed.changed.is_set()
    feed.targets = [((0, 0, 10, 10), "next"), ((20, 0, 30, 10), "previous")]
    assert feed.paged
    for serial, direction in ((1, 1), (2, 2)):
        feed.turn(serial, direction)
    assert feed.index == 0
    feed.turn(2, 1)
    assert feed.index == 1 and feed.changed.is_set()
    feed.turn(2, -1)
    assert feed.index == 0
    assert feed.touch(2, 5, 5) is None and feed.index == 1


def test_map_detail_scoped_and_frame_bound():
    import asyncio
    from types import SimpleNamespace

    key = "person.demo"
    hass = SimpleNamespace(
        states={key: State(key, "home", {"latitude": 0, "longitude": 0})}
    )
    opts = {"hours": 3, "zoom": 12}
    feed = panel_boards.Boards(
        hass,
        {},
        asyncio.Event(),
        False,
        {7: {"card": "map", "settings": opts, "entities": [key]}},
    )
    feed.location({1: "sensor.demo"})
    assert not feed.room
    feed.location({1: key})
    assert feed.room["settings"] == {"hours": 0, "zoom": 12} and opts["hours"] == 3
    feed.serial = 2
    _, feed.targets = scene("map")
    base = feed.targets.base_zoom
    for args in (
        (1, 1, 400, 200, 0, 0),
        (2, 9, 400, 200, 0, 0),
        (2, 1, 998, 200, 0, 0),
    ):
        feed.gesture(*args)
        assert not feed.changed.is_set()
    feed.gesture(2, 0, 480, 222, 10, 5)
    assert feed.pan == (-10, -5) and feed.zoom == 0
    feed.gesture(2, 1, 460, 212, 0, 0)
    assert feed.pan == (-20, -10) and base + feed.zoom == min(19, base + 1)
    feed.select(None, {})
    hass.states[key] = State(key, "home")
    feed.location({1: key})
    assert not feed.room


def test_online_map_viewport_cache_and_attribution(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from custom_components.bticino_c300x import panel_map_tiles as provider

    requests = []
    output = io.BytesIO()
    Image.new("RGB", (256, 256), "red").save(output, "PNG")

    class Response:
        content_type = "image/png"

        def __init__(self, status):
            self.status = status
            self.headers = {"ETag": '"abc"', "Cache-Control": "max-age=300"}
            self.content = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def iter_chunked(self, size):
            yield output.getvalue()

    def request(url, **kwargs):
        requests.append((url, kwargs))
        return Response(304 if "If-None-Match" in kwargs["headers"] else 200)

    async def run():
        cache = provider.TileCache(SimpleNamespace(get=request))
        monkeypatch.setattr(provider, "cache", lambda hass: cache)
        rows = [
            (
                112,
                "person.a",
                "Test",
                "home",
                State("person.a", "home", {"latitude": 0, "longitude": 0}),
            )
        ]
        args = (None, {"zoom": 1}, rows, {}, 0, (0, 0))
        data = await provider.visible_tiles(*args)
        assert len(data) == len(requests) == 4
        assert await provider.visible_tiles(*args) == data
        assert len(requests) == 4
        cache.entries[1, 0, 0].until = 0
        assert await provider.visible_tiles(*args) == data
        assert len(requests) == 5
        url, options = requests[-1]
        assert url == "https://tile.openstreetmap.org/1/0/0.png"
        assert not options["allow_redirects"]
        assert options["headers"]["If-None-Match"] == '"abc"'
        assert "BTicino" in options["headers"]["User-Agent"]
        jpeg, _ = panel_canvas.render(
            "map", args[1], rows, datetime.now(UTC), False, {}, None, data, 0, (0, 0), 0
        )
        assert Image.open(io.BytesIO(jpeg)).getpixel((600, 300))[0] > 230
        assert provider._freshness({}) == 604800
        assert provider._freshness({"cache-control": "no-store"}) is None
        assert provider._freshness({"cache-control": "max-age=60", "age": "15"}) == 45

    asyncio.run(run())


def test_online_tile_requests_follow_the_osm_tile_policy(monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    from custom_components.bticino_c300x import panel_map, panel_map_tiles

    requests = []
    png = io.BytesIO()
    Image.new("RGB", (256, 256), "red").save(png, "PNG")

    class Response:
        status = 200
        content_type = "image/png"
        headers = {"Cache-Control": "max-age=300"}

        def __init__(self):
            self.content = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def iter_chunked(self, size):
            yield png.getvalue()

    def request(url, **kwargs):
        requests.append((url, kwargs))
        return Response()

    cache = panel_map_tiles.TileCache(SimpleNamespace(get=request))
    monkeypatch.setattr(panel_map_tiles, "cache", lambda hass: cache)
    rows = [
        (
            112,
            "person.a",
            "Test",
            "home",
            State("person.a", "home", {"latitude": 48.1, "longitude": 11.5}),
        )
    ]
    opts = {"zoom": 14}
    data = asyncio.run(panel_map_tiles.visible_tiles(None, opts, rows, {}, 0, (0, 0)))
    manifest = Path(panel_map_tiles.__file__).with_name("manifest.json")
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    for url, kwargs in requests:
        headers = {k.lower(): v for k, v in kwargs["headers"].items()}
        # Exactly the integration and its version, no address or contact.
        assert headers["user-agent"] == f"BTicino-C300X-Panel/{version}"
        assert "referer" not in headers
        assert "cache-control" not in headers and "pragma" not in headers
        assert url.startswith("https://tile.openstreetmap.org/14/")
    # Exactly the tiles that overlap the 988 x 424 picture, each once.
    *_, z, _, cx, cy = panel_map.viewport(opts, rows, {}, 0, (0, 0))
    visible = set()
    for i in range(int(cx // 256) - 2, int((cx + 988) // 256) + 3):
        for j in range(int(cy // 256) - 2, int((cy + 424) // 256) + 3):
            x, y = 256 * i - cx, 256 * j - cy
            if x < 988 and x + 256 > 0 and y < 424 and y + 256 > 0:
                visible.add(f"https://tile.openstreetmap.org/{z}/{i}/{j}.png")
    urls = [url for url, _ in requests]
    assert len(urls) == len(set(urls)) and set(urls) == visible
    assert len(data) == len(visible)


def test_online_map_draws_the_osm_credit(monkeypatch):
    drawn = []
    text = panel_canvas.Canvas.text

    def record(self, x, y, label, *args, **kwargs):
        drawn.append(label)
        return text(self, x, y, label, *args, **kwargs)

    monkeypatch.setattr(panel_canvas.Canvas, "text", record)
    png = io.BytesIO()
    Image.new("RGB", (256, 256), "red").save(png, "PNG")
    rows = [
        (
            112,
            "person.a",
            "Test",
            "home",
            State("person.a", "home", {"latitude": 0, "longitude": 0}),
        )
    ]
    tiles = {(1, i, j): png.getvalue() for i in range(2) for j in range(2)}
    now = datetime.now(UTC)
    credit = "© OpenStreetMap contributors · openstreetmap.org/copyright"
    panel_canvas.render("map", {"zoom": 1}, rows, now, False, {}, None, tiles, 0, (0, 0), 0)
    assert credit in drawn
    drawn.clear()
    panel_canvas.render("map", {"zoom": 1}, rows, now, False, {}, None, {}, 0, (0, 0), 0)
    assert credit not in drawn and "Street map unavailable" in drawn


def test_online_map_stops_when_hidden(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    async def run():
        started = asyncio.Event()

        async def fetch(*args):
            started.set()
            await asyncio.Future()

        monkeypatch.setattr(panel_boards, "visible_tiles", fetch)
        hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        board = panel_boards.Boards(
            hass, {}, asyncio.Event(), False, {7: {"card": "map", "settings": {}}}
        )
        board.select(7, {})
        board.job = asyncio.create_task(board.load([], datetime.now(UTC), None))
        await board.job
        assert not started.is_set()
        board.online_maps = True
        board.job = job = asyncio.create_task(board.load([], datetime.now(UTC), None))
        await asyncio.wait_for(started.wait(), 1)
        board.select(None, {})
        with pytest.raises(asyncio.CancelledError):
            await job

    asyncio.run(run())


NETWORK_MODULES = ("aiohttp", "httpx", "requests", "urllib.request", "socket", "homeassistant.helpers.aiohttp_client")
NETWORK_NAMES = {"async_get_clientsession", "async_create_clientsession"}


def network_imports(source):
    """Name every import of a network client in Python source."""
    import ast

    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
            names = []
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
            names = [alias.name for alias in node.names]
        else:
            continue
        found += [
            module for module in modules
            if any(module == bad or module.startswith(bad + ".") for bad in NETWORK_MODULES)
        ]
        found += [name for name in names if name in NETWORK_NAMES]
    return found


def test_network_import_scan_finds_every_client():
    for source in (
        "import aiohttp",
        "import httpx as client",
        "from requests import get",
        "import urllib.request",
        "from urllib import request",
        "import socket",
        "def fetch():\n    from homeassistant.helpers.aiohttp_client import async_get_clientsession\n",
        "from .helpers import async_get_clientsession",
    ):
        assert network_imports(source), source
    assert network_imports("import math\nfrom urllib.parse import quote\nfrom PIL import Image\n") == []


# Only the optional online tile fetcher may reach a map server. The session
# module needs socket for its own station link, nothing else.
NETWORK_ALLOWED = {"panel_map_tiles.py": None, "panel_session.py": ["socket"]}


def test_only_the_tile_fetcher_downloads_tiles():
    package = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
    names = sorted(p.name for p in package.glob("panel_*.py")) + ["smart_home.py"]
    assert "panel_map.py" in names and "panel_boards.py" in names
    for name in names:
        found = network_imports((package / name).read_text(encoding="utf-8"))
        if name in NETWORK_ALLOWED and NETWORK_ALLOWED[name] is None:
            assert found, name
        else:
            assert found == NETWORK_ALLOWED.get(name, []), name


def test_map_requests_no_tile_while_online_maps_are_off(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from custom_components.bticino_c300x import panel_map_tiles

    requests = []

    def request(url, **kwargs):
        requests.append(url)
        raise OSError(url)

    cache = panel_map_tiles.TileCache(SimpleNamespace(get=request))
    monkeypatch.setattr(panel_map_tiles, "cache", lambda hass: cache)
    rows = [
        (
            112,
            "person.a",
            "Test",
            "home",
            State("person.a", "home", {"latitude": 1, "longitude": 2}),
        )
    ]

    async def run(**kwargs):
        hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        board = panel_boards.Boards(
            hass,
            {},
            asyncio.Event(),
            False,
            {7: {"card": "map", "settings": {"zoom": 12}}},
            **kwargs,
        )
        board.select(7, {})
        board.job = asyncio.create_task(board.load(rows, datetime.now(UTC), None))
        await board.job
        return board

    board = asyncio.run(run())
    assert not board.online_maps and board.packet and requests == []
    assert asyncio.run(run(online_maps=True)).packet
    assert requests and requests[0].startswith("https://tile.openstreetmap.org/12/")


def test_statistic_uses_recorder_extremes_and_counter_endpoints(monkeypatch):
    end = datetime(2026, 1, 1, 12, tzinfo=UTC)
    stamp = end.timestamp()
    key = "sensor.demo"
    rows = [(112, key, "Example", "0", State(key, "0", {"unit_of_measurement": "W"}))]
    data = {
        key: [
            {
                "start": stamp - h * 3600,
                "max": 80 + h,
                "min": 10 - h,
                "mean": 20 + h,
                "sum": 110 - h * 5,
            }
            for h in (3, 2, 1)
        ]
    }
    observed = []
    monkeypatch.setattr(
        panel_canvas,
        "lists",
        lambda c, kind, values, opts, index: observed.append(values[0][3]),
    )
    for agg in ("mean", "max", "min", "change", "change"):
        panel_canvas.statistic(None, rows, {"aggregate": agg, "hours": 2}, data, 0, end)
        if agg == "change":
            data[key] = data[key][1:]
    assert observed == ["21.5 W", "82 W", "8 W", "10 W", "—"]
    for settings in ({"aggregate": "sum"}, {"hours": 25}):
        with pytest.raises(ValueError):
            panel_boards.validate({"card": "statistic", "settings": settings}, [key])
    assert panel_boards.validate(
        {"card": "statistics-graph", "settings": {"aggregate": "sum", "bars": True}},
        [key],
    )


def test_hourly_bars_do_not_bridge_missing_counters():
    end = datetime(2026, 1, 1, 12, tzinfo=UTC)
    stamp = end.timestamp()
    samples = [
        {"start": stamp - h * 3600, "sum": v}
        for h, v in ((5, 10), (4, 16), (2, 30), (1, 24))
    ]
    points = dict(panel_canvas.hourly_points(samples, "change", stamp - 14400, stamp))
    assert points == {stamp - 14400: 6, stamp - 7200: None, stamp - 3600: -6}
    rows = [(112 + i, f"sensor.x{i}", "Meter", "0", None) for i in range(8)]
    frame, targets = panel_canvas.render(
        "statistics-graph",
        {"aggregate": "change", "bars": True},
        rows,
        end,
        False,
        {row[1]: samples for row in rows},
        None,
        None,
        0,
        (0, 0),
        0,
    )
    assert len(targets) == 8
    assert preview("statistics-graph", frame).size == (1024, 600)


def test_clock_formats_time_zone_and_dial(monkeypatch):
    now = datetime(2026, 1, 1, 13, 5, tzinfo=UTC)
    labels = []
    monkeypatch.setattr(
        panel_canvas.Canvas,
        "text",
        lambda self, x, y, label, *args, **kwargs: labels.append(label),
    )

    def draw(opts):
        labels.clear()
        return panel_canvas.render(
            "clock", opts, [], now, False, {}, None, None, 0, (0, 0), 0
        )

    draw({"hide_date": True, "twelve": True})
    assert labels == ["01:05 PM"]
    draw({"seconds": True, "time_zone": "Pacific/Auckland"})
    assert labels == ["02:05:00", "2026-01-02"]
    draw({"analog": True, "face": "roman", "ticks": "quarter", "hide_border": True})
    assert labels == ["XII", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI"]
    for settings in (
        {"time_zone": "../bad"},
        {"face": "dots"},
        {"seconds": 1},
    ):
        with pytest.raises(ValueError):
            panel_boards.validate({"card": "clock", "settings": settings}, [])
    assert "Asia/Tokyo" in panel_boards.clock_zones()


@pytest.mark.parametrize("seconds", [False, True])
def test_clock_with_seconds_redraws_every_second(monkeypatch, seconds):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    now = [datetime(2026, 1, 1, 13, 5, 1, tzinfo=UTC)]
    draw = Mock(return_value=(b"clock", []))
    monkeypatch.setattr(panel_boards.dt, "now", lambda: now[0])
    monkeypatch.setattr(panel_boards, "render", draw)

    async def run():
        hass = SimpleNamespace(states={}, async_add_executor_job=asyncio.to_thread)
        settings = {"seconds": True} if seconds else {}
        feed = panel_boards.Boards(
            hass, {}, asyncio.Event(), False, {7: {"card": "clock", "settings": settings}}
        )
        feed.select(7, {112: "_empty"})
        assert feed.seconds is seconds
        for _ in range(3):
            feed.next_draw = 0
            feed.update()
            if feed.job:
                await feed.job
            now[0] += timedelta(seconds=1)
        await feed.close()

    asyncio.run(run())
    assert draw.call_count == (3 if seconds else 1)


def test_calendar_moves_across_year_and_returns_today(monkeypatch):
    from unittest.mock import Mock

    now = datetime(2026, 1, 15, tzinfo=UTC)
    labels = []
    monkeypatch.setattr(
        panel_canvas.Canvas,
        "text",
        lambda self, x, y, label, *args, **kwargs: labels.append(label),
    )
    board = panel_boards.Boards(Mock(), {}, Mock(), False, {})
    board.room = {"card": "date", "settings": {}}
    board.serial = 1
    board.index = 0
    for x, label in [
        (80, "12 / 2025"),
        (908, "01 / 2026"),
        (908, "02 / 2026"),
        (494, "01 / 2026"),
    ]:
        c = panel_canvas.Canvas(False)
        panel_canvas.calendar(c, now, board.index)
        board.targets = c.targets
        board.touch(1, x, 27)
        labels.clear()
        panel_canvas.calendar(panel_canvas.Canvas(False), now, board.index)
        assert label in labels
        if label == "02 / 2026":
            assert 28 in labels and 29 not in labels
    board.index = 1200
    board.turn(1, 1)
    assert board.index == 1200


def test_markdown_inserts_values_and_raw_states_literally(monkeypatch):
    now = datetime(2026, 1, 1, 13, 5, tzinfo=UTC)
    rows = [
        (112 + i, key, key, f"{i} W", State(key, str(i)))
        for i, key in enumerate(["sensor.a", "sensor.b"])
    ]
    labels = []
    monkeypatch.setattr(
        panel_canvas.Canvas,
        "text",
        lambda self, x, y, label, *args, **kwargs: labels.append(label),
    )
    panel_canvas.render(
        "markdown",
        {
            "content": "{{ states('sensor.a') }} {sensor.b} "
            "{{ states('sensor.foreign') }} {{ 1 + 1 }}"
        },
        rows,
        now,
        False,
        {},
        None,
        None,
        0,
        (0, 0),
        0,
    )
    assert labels == ["0 1 W — {{ 1 + 1 }}"]


def test_mixed_stack_draws_each_entry_as_chosen():
    now = datetime(2026, 1, 1, 13, 5, tzinfo=UTC)
    rows = [
        (112 + i, key, key, str(i), State(key, str(i)))
        for i, key in enumerate(["sensor.a", "sensor.b", "sensor.c"])
    ]
    opts = {
        "clock": True,
        "children": {
            "sensor.a": "heading",
            "sensor.b": "history-graph",
            "sensor.c": "gauge",
        },
    }
    jpeg, targets = panel_canvas.render(
        "vertical-stack", opts, rows, now, False, {}, None, None, 0, (0, 0), 0
    )
    # The clock and a heading take no tap.
    assert [a for _, a in targets] == [113, 114]
    assert preview("vertical-stack", jpeg).size == (1024, 600)
    with pytest.raises(ValueError):
        panel_boards.validate({"card": "grid", "settings": opts}, ["sensor.a"])
    with pytest.raises(ValueError):
        panel_boards.validate(
            {"card": "grid", "settings": {"clock": True}},
            [f"sensor.e{i}" for i in range(16)],
        )
    assert panel_pages.entity_limit({"card": "grid", "settings": {"clock": True}}) == 15
    assert panel_pages.entity_limit({"card": "map"}) == 8


def test_stack_reads_history_only_for_history_entries(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    calls = []

    def history(hass, keys, hours, locations, baseline=False):
        calls.append((list(keys), hours, baseline))
        return {}

    monkeypatch.setattr(panel_boards, "_history", history)
    monkeypatch.setattr(panel_boards, "render", Mock(return_value=(b"stack", [])))
    monkeypatch.setattr(panel_boards.panel_jobs, "PAGE_SETTLE_SECONDS", 0)

    async def run():
        executor = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
        monkeypatch.setattr(panel_boards, "get_instance", lambda hass: executor)
        states = {k: State(k, "1") for k in ("sensor.a", "sensor.b")}
        hass = SimpleNamespace(states=states, async_add_executor_job=asyncio.to_thread)
        settings = {"hours": 12, "children": {"sensor.b": "history-graph"}}
        feed = panel_boards.Boards(
            hass, {}, asyncio.Event(), False,
            {7: {"card": "vertical-stack", "settings": settings}},
        )
        feed.select(7, {112: "sensor.a", 113: "sensor.b"})
        feed.update()
        await feed.job
        await feed.close()

    asyncio.run(run())
    assert calls == [(["sensor.b"], 12, True)]


def test_conditional_navigation_changes_with_state():
    key = "binary_sensor.gate"
    opts = {"entity": key, "state": "on"}
    rooms = {7: {"card": "conditional", "settings": opts}}
    for value, expected in [
        ("off", [0]),
        ("on", [7, 0]),
        ("unknown", [0]),
        ("unavailable", [0]),
    ]:
        assert (
            panel_boards.visible_tabs([7, 0], rooms, {key: State(key, value)})
            == expected
        )
    # Every page hidden: the first stays reachable for editing.
    assert panel_boards.visible_tabs([7], rooms, {}) == [7]
    assert not panel_boards.condition(
        {"state_not": "a"}, State("input_text.pin", "b", {"mode": "password"})
    )


def test_entity_filter_tests_each_row():
    now = datetime(2026, 1, 1, 13, 5, tzinfo=UTC)
    rows = [
        (112 + i, key, key, str(i), State(key, str(i)))
        for i, key in enumerate(["sensor.a", "sensor.b", "sensor.c"])
    ]

    def draw(opts):
        return panel_canvas.render(
            "entity-filter", opts, rows, now, False, {}, None, None, 0, (0, 0), 0
        )[1]

    assert [a for _, a in draw({"state": "1"})] == [113]
    assert [a for _, a in draw({"state_not": "1"})] == [112, 114]
    assert [a for _, a in draw({"above": "0", "below": "2"})] == [113]
    assert [a for _, a in draw({"state": "0", "rules": [
        {"operator": "above", "value": "1"}], "match_any": True})] == [112, 114]
    assert [a for _, a in draw({"state": "1,2", "content_layout": "glance"})] == [113, 114]
    assert not draw({"state": "4"})
    for settings in (
        {"state": "1", "state_not": "2"},
        {"above": "sensor.a"},
        {"state": " , 1"},
        {"state": "1", "content_layout": "map"},
        {"state": "1", "rules": [{"operator": "state", "value": "1"}] * 16},
    ):
        with pytest.raises(ValueError):
            panel_boards.validate(
                {"card": "entity-filter", "settings": settings}, ["sensor.a"]
            )


def test_conditional_page_with_dynamic_limits_and_alternatives():
    key, limit, mode = "sensor.temp", "input_number.limit", "select.mode"
    states = {
        key: State(key, "21"),
        limit: State(limit, "20"),
        mode: State(mode, "eco"),
    }
    settings = {
        "entity": key,
        "above": limit,
        "below": "24",
        "rules": [{"entity": mode, "operator": "state", "value": "auto, eco"}],
    }
    page = panel_boards.validate(
        {"card": "conditional", "settings": settings}, list(states)
    )

    def shown():
        return panel_boards.visible_tabs([7, 0], {7: page}, states) == [7, 0]

    assert shown()
    # A hidden limit entity fails its test like a missing one.
    assert panel_boards.visible_tabs(
        [7, 0],
        {7: page},
        states,
        {limit: {"visibility": "state", "states": ["hidden"]}},
    ) == [0]
    states[limit] = State(limit, "21")
    assert not shown()
    settings["match_any"] = True
    states[key] = State(key, "unavailable")
    assert shown()
    states[mode] = State(mode, "off")
    assert not shown()
    settings["rules"][0]["operator"] = "state_not"
    assert shown()
    states[mode] = State(mode, "unavailable")
    assert not shown()
    for value in ("sensor.unselected", "nan", ""):
        with pytest.raises(ValueError):
            panel_boards.validate(
                {"card": "conditional", "settings": {**settings, "above": value}},
                list(states),
            )


def test_picture_glance_lines_values_along_the_image():
    jpeg, targets = scene("picture-glance")
    image = Image.open(io.BytesIO(jpeg))
    # Three values share the lower edge over the image.
    assert [a for _, a in targets] == [112, 113, 114]
    assert [box[1] for box, _ in targets] == [342, 342, 342]
    assert image.getpixel((494, 100)) != image.getpixel((494, 380))


def test_slow_street_tiles_fill_visible_map_and_retry_only_missing(monkeypatch):
    import asyncio

    from custom_components.bticino_c300x import panel_map_tiles as provider

    async def run():
        store = provider.TileCache(None)
        monkeypatch.setattr(provider, "cache", lambda hass: store)
        rows = [
            (
                112,
                "person.a",
                "Test",
                "home",
                State("person.a", "home", {"latitude": 0, "longitude": 0}),
            )
        ]
        args = (None, {"zoom": 1}, rows, {}, 0, (0, 0))
        ready = asyncio.Event()
        frames = []
        retries = []
        calls = []

        async def fetch(key):
            calls.append(key)
            if len(calls) > 1:
                await ready.wait()
            if len(calls) == 4 and key == calls[-1]:
                return None
            store.entries[key] = provider.Tile(b"tile", {}, float("inf"))
            return b"tile"

        async def preview(data):
            frames.append(data)
            ready.set()

        store.get = fetch
        result = await provider.visible_tiles(*args, preview, retries.append)
        # The first tile is shown while the others load.
        assert len(frames) == 1 and len(frames[0]) == 1
        assert len(result) == 3 and retries == [0]
        # Only the missing tile is fetched again.
        assert len(await provider.visible_tiles(*args, preview, retries.append)) == 4
        assert len(calls) == 5 and calls[3] == calls[4]

    asyncio.run(run())


def test_pan_acknowledges_new_position_even_on_uniform_map(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    async def run():
        feed = panel_boards.Boards(
            SimpleNamespace(async_add_executor_job=asyncio.to_thread),
            {},
            asyncio.Event(),
            False,
            {7: {"card": "map", "settings": {}}},
        )
        feed.select(7, {})
        targets = panel_boards.MapTargets(12)
        targets.append(((0, 0, 10, 10), "+"))
        monkeypatch.setattr(panel_boards, "render", lambda *args: (b"uniform", targets))
        # A new view gets a new serial even when it looks the same; a
        # redraw of the same view keeps it.
        for dx, expected in [(0, 1), (-180, 2), (90, 3), (0, 3)]:
            if dx:
                feed.gesture(feed.serial, 0, 460, 212, dx, 0)
            feed.job = asyncio.create_task(feed.load([], datetime.now(UTC), None))
            await feed.job
            assert feed.serial == expected
        assert feed.pan == (90, 0)

    asyncio.run(run())


def test_tile_pauses_only_grow():
    import asyncio
    from time import monotonic

    from custom_components.bticino_c300x import panel_map_tiles as provider

    class Failing:
        def get(self, *args, **kwargs):
            # Another tile meanwhile got a long pause from the server.
            store.pause_until = monotonic() + 3600
            raise provider.ClientError

    store = provider.TileCache(Failing())

    async def run():
        assert await store.get((1, 0, 0)) is None
        # A network failure never shortens the server's pause.
        assert store.pause_until - monotonic() > 3000

    asyncio.run(run())


def test_panel_rules_without_primary_comparison():
    from custom_components.bticino_c300x import panel_conditions as rules

    key, limit = "sensor.load", "input_number.limit"
    states = {key: State(key, "2"), limit: State(limit, "3")}
    opts = {
        "entity": key,
        "rules": [{"entity": key, "operator": "above", "value": limit}],
    }
    rules.validate(opts, list(states), True)
    assert set(rules.dependencies(opts)) == {key, limit}
    assert not rules.condition(opts, states[key], states)
    states[limit] = State(limit, "1")
    assert rules.condition(opts, states[key], states)
    states[limit] = State(limit, "unavailable")
    assert not rules.condition(opts, states[key], states)
    assert not rules.condition(opts, states[key], {})
    filtered = {"rules": [{"operator": "state", "value": "off"}]}
    rules.validate(filtered, [key], False)
    assert not list(rules.dependencies(filtered))
    assert rules.condition(filtered, State(key, "off"))
    assert not rules.condition(filtered, states[key])
    for invalid in (
        {"state": "on,"},
        {"content_layout": "invalid"},
        {"state": " "},
        {"rules": [{}]},
    ):
        with pytest.raises(ValueError):
            rules.validate(invalid, [key], False)


@pytest.mark.parametrize("op", ["at_most", "at_least"])
def test_attribute_comparisons_use_raw_values_and_exact_thresholds(op):
    from custom_components.bticino_c300x import panel_conditions

    entity = "light.test"
    limit = "number.threshold"
    rule = {"operator": op, "attribute": "brightness", "value": "128"}
    opts = {"rules": [rule]}
    panel_conditions.validate(opts, [entity], False)
    state = State(entity, "off", {"brightness": 128})
    assert panel_conditions.condition(opts, state)
    for invalid in (None, False, "unknown", [], "not numeric"):
        assert not panel_conditions.condition(
            opts, State(entity, "on", {"brightness": invalid})
        )
    rule.update(entity=entity, value=limit)
    opts["entity"] = entity
    room = panel_boards.validate(
        {"card": "conditional", "settings": opts}, [entity, limit]
    )
    states = {entity: state, limit: State(limit, "128")}
    assert panel_boards.visible_tabs([0, 7], {7: room}, states) == [0, 7]
    states[limit] = State(limit, "127" if op == "at_most" else "129")
    assert panel_boards.visible_tabs([0, 7], {7: room}, states) == [0]
    rule["attribute"] = "access_token"
    with pytest.raises(ValueError):
        panel_conditions.validate(opts, [entity, limit], True)
    assert not panel_conditions.condition(opts, state, states)


def test_attribute_filter_rendering_and_hit_targets():
    opts = {
        "rules": [
            {"attribute": "hvac_action", "operator": "state_not", "value": "idle,off"}
        ]
    }
    rows = [
        (
            112 + i,
            f"climate.v{i}",
            "Room",
            "heat",
            State(f"climate.v{i}", "heat", attrs),
        )
        for i, attrs in enumerate(
            ({}, {"hvac_action": "idle"}, {"hvac_action": "heating"})
        )
    ]
    image, hits = panel_canvas.render(
        "entity-filter",
        opts,
        rows,
        datetime.now(UTC),
        False,
        {},
        None,
        None,
        0,
        (0, 0),
        0,
    )
    assert image and [slot for _, slot in hits] == [114]

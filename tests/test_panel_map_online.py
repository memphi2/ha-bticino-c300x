"""Online map tiles: never for local tiles, and only valid, bounded tiles."""

import asyncio
import io
from datetime import UTC, datetime
from types import SimpleNamespace

from homeassistant.core import State
from PIL import Image

from custom_components.bticino_c300x import panel_boards, panel_map_tiles

ROWS = [
    (
        112,
        "person.example_walker",
        "Walker",
        "home",
        State("person.example_walker", "home", {"latitude": 1, "longitude": 2}),
    )
]


def png():
    output = io.BytesIO()
    Image.new("RGB", (256, 256), "red").save(output, "PNG")
    return output.getvalue()


class Response:
    def __init__(self, body, content_type="image/png", status=200, headers=None):
        self.status = status
        self.content_type = content_type
        self.headers = headers or {"Cache-Control": "max-age=300"}
        self.body = body
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def iter_chunked(self, size):
        for start in range(0, len(self.body), size):
            yield self.body[start : start + size]


def tile_server(monkeypatch, answer):
    requests = []

    def get(url, **kwargs):
        requests.append(url)
        return answer()

    store = panel_map_tiles.TileCache(SimpleNamespace(get=get))
    monkeypatch.setattr(panel_map_tiles, "cache", lambda hass: store)
    return store, requests


def test_local_tile_card_never_goes_online(monkeypatch, tmp_path):
    _, requests = tile_server(monkeypatch, lambda: Response(png()))

    async def run(settings):
        hass = SimpleNamespace(
            async_add_executor_job=asyncio.to_thread,
            config=SimpleNamespace(path=lambda *parts: str(tmp_path.joinpath(*parts))),
        )
        board = panel_boards.Boards(
            hass,
            {},
            asyncio.Event(),
            False,
            {7: {"card": "map", "settings": settings}},
            online_maps=True,
        )
        board.select(7, {})
        board.job = asyncio.create_task(board.load(ROWS, datetime.now(UTC), None))
        await board.job
        assert board.packet

    asyncio.run(run({"zoom": 12, "tiles": True, "attribution": "Example tiles"}))
    assert requests == []
    asyncio.run(run({"zoom": 12}))
    assert requests


def fetch_one(monkeypatch, response):
    store, _ = tile_server(monkeypatch, lambda: response)
    return store, asyncio.run(store.get((1, 0, 0)))


def test_tile_served_as_another_type_is_refused(monkeypatch):
    store, tile = fetch_one(monkeypatch, Response(png(), content_type="text/html"))
    assert tile is None and not store.entries


def test_tile_larger_than_one_mebibyte_is_refused(monkeypatch):
    store, tile = fetch_one(monkeypatch, Response(png() + bytes(1048576)))
    assert tile is None and not store.entries
    store, tile = fetch_one(monkeypatch, Response(png() + bytes(1000)))
    assert tile and store.entries


def test_tile_without_png_signature_is_refused(monkeypatch):
    store, tile = fetch_one(monkeypatch, Response(b"<html>" + png()))
    assert tile is None and not store.entries


def test_tile_cache_keeps_the_newest_256(monkeypatch):
    store, _ = tile_server(monkeypatch, lambda: Response(png()))

    async def run():
        for x in range(257):
            await store.get((9, x, 0))

    asyncio.run(run())
    assert len(store.entries) == 256
    assert (9, 0, 0) not in store.entries
    assert (9, 1, 0) in store.entries
    assert (9, 256, 0) in store.entries


def test_refused_or_rate_limited_tiles_pause_further_requests(monkeypatch):
    for status in (403, 429, 503):
        store, requests = tile_server(
            monkeypatch,
            lambda status=status: Response(b"", "text/plain", status, {"Retry-After": "120"}),
        )

        async def run(store=store):
            first = await store.get((3, 1, 1))
            second = await store.get((3, 2, 1))
            return first, second

        assert asyncio.run(run()) == (None, None)
        assert len(requests) == 1
        assert store.pause_until - panel_map_tiles.monotonic() >= 110


def test_tile_cache_stays_within_twelve_mebibytes(monkeypatch):
    big = png() + bytes(1000000)
    store, _ = tile_server(monkeypatch, lambda: Response(big))

    async def run():
        for x in range(14):
            await store.get((9, x, 0))

    asyncio.run(run())
    assert store.size <= 12 * 1024 * 1024
    assert store.size == sum(len(tile.png) for tile in store.entries.values())
    assert (9, 0, 0) not in store.entries
    assert (9, 13, 0) in store.entries

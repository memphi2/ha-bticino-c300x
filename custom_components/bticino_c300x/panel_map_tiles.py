"""Visible OpenStreetMap tiles, shared in memory across panel sessions."""

import asyncio
import json
from collections import OrderedDict
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic, time

from aiohttp import ClientError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.singleton import singleton

from .panel_map import tiles, viewport

# The OSMF tile policy asks for a stable agent naming the application.
_VERSION = json.loads(Path(__file__).with_name("manifest.json").read_bytes())["version"]
_AGENT = f"BTicino-C300X-Panel/{_VERSION}"


@dataclass
class Tile:
    png: bytes
    headers: dict
    until: float


def _seconds(value, fallback):
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        return fallback


def _date(value, fallback):
    try:
        return parsedate_to_datetime(value).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return fallback


def _freshness(headers):
    directives = {}
    for item in headers.get("cache-control", "").lower().split(","):
        key, _, value = item.strip().partition("=")
        directives[key.strip()] = value.strip().strip('"')
    if "no-store" in directives:
        return None
    if "no-cache" in directives:
        return 0
    now = time()
    date = _date(headers.get("date"), now)
    age = max(now - date, _seconds(headers.get("age"), 0))
    lifetime = _seconds(directives.get("max-age"), None)
    if lifetime is None:
        lifetime = _date(headers.get("expires"), date + 7 * 86400) - date
    return max(0, lifetime - age)


class TileCache:
    def __init__(self, session):
        self.session = session
        self.entries = OrderedDict()
        self.size = 0
        self.pause_until = 0
        self.slots = asyncio.Semaphore(2)

    async def get(self, key):
        async with self.slots:
            old = self.entries.get(key)
            if old and old.until > monotonic():
                self.entries.move_to_end(key)
                return old.png
            if monotonic() < self.pause_until:
                return None
            headers = {"User-Agent": _AGENT}
            if old:
                for name, condition in (
                    ("etag", "If-None-Match"),
                    ("last-modified", "If-Modified-Since"),
                ):
                    if name in old.headers:
                        headers[condition] = old.headers[name]
            z, x, y = key
            try:
                async with self.session.get(
                    f"https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                    headers=headers,
                    allow_redirects=False,
                    timeout=4,
                ) as response:
                    meta = {
                        k.lower(): v
                        for k, v in response.headers.items()
                        if k.lower()
                        in (
                            "cache-control",
                            "date",
                            "age",
                            "expires",
                            "etag",
                            "last-modified",
                        )
                    }
                    if response.status == 304 and old:
                        png = old.png
                        meta = {
                            **{
                                k: v
                                for k, v in old.headers.items()
                                if k not in ("age", "date")
                            },
                            **meta,
                        }
                    elif (
                        response.status == 200 and response.content_type == "image/png"
                    ):
                        raw = bytearray()
                        async for part in response.content.iter_chunked(65536):
                            raw.extend(part)
                            if len(raw) > 1048576:
                                return None
                        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                            return None
                        png = bytes(raw)
                    else:
                        if response.status in (403, 429, 503):
                            retry = response.headers.get("Retry-After")
                            delay = max(60, _seconds(retry, _date(retry, 0) - time()))
                            self.pause_until = max(
                                self.pause_until, monotonic() + delay
                            )
                        return None
            except (ClientError, TimeoutError, OSError):
                self.pause_until = max(self.pause_until, monotonic() + 10)
                return None
            previous = self.entries.pop(key, None)
            if previous:
                self.size -= len(previous.png)
            ttl = _freshness(meta)
            if ttl is not None:
                self.entries[key] = Tile(png, meta, monotonic() + ttl)
                self.size += len(png)
                while len(self.entries) > 256 or self.size > 12 * 1024 * 1024:
                    self.size -= len(self.entries.popitem(last=False)[1].png)
            return png


@singleton("bticino_c300x.map_tiles")
def cache(hass):
    return TileCache(async_get_clientsession(hass))


async def visible_tiles(hass, opts, rows, history, zoom, pan, preview=None, retry=None):
    """Fill the visible area from the centre out, with bounded interim frames."""
    view = viewport(opts, rows, history, zoom, pan)
    result = {}
    if not view:
        return result
    _, _, _, _, z, _, cx, cy = view
    priority = {}
    for key, x, y in tiles(z, cx, cy):
        if 0 <= key[2] < 1 << z and -256 < x < 988 and -256 < y < 424:
            distance = (x + 128 - 460) ** 2 + (y + 128 - 212) ** 2
            priority[key] = min(distance, priority.get(key, distance))
    store = cache(hass)
    missing = []
    for key in sorted(priority, key=priority.get):
        old = store.entries.get(key)
        if old and old.until > monotonic():
            result[key] = old.png
            store.entries.move_to_end(key)
        else:
            missing.append(key)
    if not missing:
        return result

    async def fetch(key):
        if png := await store.get(key):
            result[key] = png

    pending = asyncio.gather(*(fetch(key) for key in missing))
    try:
        # Show what has arrived after a short wait, at most twice. A slow
        # tile is never cancelled because another one is ready.
        shown = 0
        if preview:
            for delay in (0.12, 0.45):
                if (await asyncio.wait([pending], timeout=delay))[0]:
                    break
                if len(result) > shown:
                    shown = len(result)
                    await preview(result.copy())
        await asyncio.wait_for(pending, 6)
    except TimeoutError:
        pass
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
    if retry and len(result) < len(priority):
        retry(store.pause_until)
    return result

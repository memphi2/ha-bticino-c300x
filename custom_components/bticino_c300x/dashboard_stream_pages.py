"""HA dashboard pages: a Home Assistant dashboard streamed onto the station display.

A page of your own can show a Home Assistant dashboard instead of tiles. A
renderer outside the station draws the dashboard and offers the same 800x480
picture twice: as an H.264 stream over RTSP and as a still picture over HTTP.
The display shows the still at once and plays the stream through the agent's
live camera view on the whole screen, so such a page needs what that view
needs (capability display.live_camera: C300X on firmware 1.7.19 and 2.0.2).
With a touch address the display sends every touch on the picture there as it
happens: press, movement and release.

Each page takes one of the agent's camera places, under a name made from the
page name. The stream address may hold a password: like the address of a
camera tile it is only sent to the agent, never to the display, the log or the
diagnostics. The display gets the name, the still picture address and the
touch address, which hold no password.
"""

from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Iterable, Mapping
from typing import Any

from .live_cameras import (
    LIVE_URL_MAX_LENGTH,
    entry_live_camera_supported,
    live_camera_url,
)

STREAM_URL_KEY = "stream_url"
STILL_URL_KEY = "still_url"
TOUCH_URL_KEY = "touch_url"
# Each page takes one of the agent's eight camera places; two pages leave six
# for camera tiles.
STREAM_PAGES_MAX = 2
_STILL_SCHEME = "http://"


def still_picture_url(value: Any) -> str:
    """Return a still picture or touch address the display can use, or raise ValueError.

    ``http://a.b.c.d[:port]/path``: no name and password, because the address
    goes to the display, and no host name, as for the stream.
    """

    url = str(value or "").strip()
    if not url.startswith(_STILL_SCHEME) or len(url) > LIVE_URL_MAX_LENGTH:
        raise ValueError("invalid still picture address")
    if any(not "!" <= char <= "~" or char in '"\\' for char in url):
        raise ValueError("invalid still picture address")
    authority, slash, _path = url[len(_STILL_SCHEME):].partition("/")
    host, colon, port = authority.partition(":")
    if not slash or "@" in authority:
        raise ValueError("invalid still picture address")
    if colon and not (port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535):
        raise ValueError("invalid still picture address")
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        raise ValueError("invalid still picture address") from None
    return url


def stream_page_fields(page: Mapping[str, Any], *, strict: bool = False) -> dict[str, str]:
    """Return the addresses of an HA dashboard page, empty for a page of tiles.

    A page needs a stream and a still address, the touch address is optional;
    a page with an address missing or invalid is a page of tiles, or an error
    with ``strict``.
    """

    stream = str(page.get(STREAM_URL_KEY) or "").strip()
    still = str(page.get(STILL_URL_KEY) or "").strip()
    touch = str(page.get(TOUCH_URL_KEY) or "").strip()
    if not stream and not still and not touch:
        return {}
    try:
        fields = {STREAM_URL_KEY: live_camera_url(stream), STILL_URL_KEY: still_picture_url(still)}
        if touch:
            fields[TOUCH_URL_KEY] = still_picture_url(touch)
        return fields
    except ValueError:
        if strict:
            raise ValueError("invalid dashboard stream page") from None
        return {}


def stream_page_camera_id(name: str) -> str:
    """Return the name the agent and the display know the page's stream by."""

    return "ha_dashboard." + hashlib.sha256(name.encode()).hexdigest()[:16]


def stream_pages(pages: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Return name, camera name and addresses of the HA dashboard pages."""

    result: list[dict[str, str]] = []
    for page in pages:
        if fields := stream_page_fields(page):
            name = str(page.get("name") or "")
            result.append({"name": name, "camera": stream_page_camera_id(name), **fields})
    return result[:STREAM_PAGES_MAX]


def configured_stream_pages(entry: Any) -> list[dict[str, str]]:
    """Return the HA dashboard pages the display shows: only where the agent can play them."""

    if not entry_live_camera_supported(entry):
        return []
    from .dashboard_config import configured_dashboard_pages

    return stream_pages(configured_dashboard_pages(entry))


def stream_page_display_data(page: Mapping[str, str]) -> dict[str, str]:
    """Return what the display gets of a page: camera name, still and touch address, no stream address."""

    data = {"camera": page["camera"], "still": page[STILL_URL_KEY]}
    if TOUCH_URL_KEY in page:
        data["touch"] = page[TOUCH_URL_KEY]
    return data

"""The HA dashboard page: a Home Assistant dashboard streamed onto the station display.

The display can show a Home Assistant dashboard as its first page, Page 0,
before the pages of tiles. A renderer outside the station draws the dashboard
and offers the same 800x480 picture twice: as an H.264 stream over RTSP and as
a still picture over HTTP. The display shows the still at once and plays the
stream through the agent's live camera view on the whole screen, so the page
needs what that view needs (capability display.live_camera: C300X on firmware
1.7.19 and 2.0.2). With a touch address the display sends every touch on the
picture there as it happens: press, movement and release. Several dashboards
are switched inside the renderer, so there is one such page.

The page takes one of the agent's camera places, under a fixed name. The
stream address may hold a password: like the address of a camera tile it is
only sent to the agent, never to the display, the log or the diagnostics. The
display gets the name, the still picture address and the touch address, which
hold no password.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Any

from .const import CONF_HA_DASHBOARD_PAGE
from .entry_config import entry_config_value
from .live_camera_address import (
    LIVE_URL_MAX_LENGTH,
    entry_live_camera_supported,
    live_camera_url,
)

ENABLED_KEY = "enabled"
STREAM_URL_KEY = "stream_url"
STILL_URL_KEY = "still_url"
TOUCH_URL_KEY = "touch_url"
ADDRESS_KEYS = (STREAM_URL_KEY, STILL_URL_KEY, TOUCH_URL_KEY)
HA_DASHBOARD_CAMERA = "ha_dashboard"
HA_DASHBOARD_TITLE = "Home Assistant"
_STILL_SCHEME = "http://"


def still_picture_url(value: Any) -> str:
    """Return a still picture or touch address the display can use, or raise ValueError.

    ``http://a.b.c.d[:port]/path``: no name and password, because the address
    goes to the display, and no host name, as for the stream.
    """

    url = str(value or "").strip()
    if url.startswith("https://") and url[8:].partition("/")[2] == "still" and ":" in url[8:].partition("/")[0]:
        if len(url) > LIVE_URL_MAX_LENGTH:
            raise ValueError("invalid still picture address")
        still_picture_url("http://" + url[8:])
        return url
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


def touch_url(value: Any) -> str:
    """Only the HTTPS touch route on a numeric renderer address."""
    url = str(value or "").strip()
    if not url.startswith("https://") or url[8:].partition("/")[2] != "touch":
        raise ValueError("invalid touch address")
    still_picture_url("http://" + url[8:])
    return url


_CHECKS = {STREAM_URL_KEY: live_camera_url, STILL_URL_KEY: still_picture_url, TOUCH_URL_KEY: touch_url}


def valid_address(key: str, value: Any) -> bool:
    """Return whether an address is one the page can use."""

    try:
        _CHECKS[key](value)
    except ValueError:
        return False
    return True


def normalize_ha_dashboard_page(value: Any) -> dict[str, Any]:
    """Return the saved page: switched on or off and the valid addresses it has.

    Off by default. An address that is not valid is left out, and the page
    shows only with a stream and a still address.
    """

    data = value if isinstance(value, Mapping) else {}
    page: dict[str, Any] = {ENABLED_KEY: data.get(ENABLED_KEY) is True}
    for key in ADDRESS_KEYS:
        try:
            page[key] = _CHECKS[key](data.get(key))
        except ValueError:
            continue
    return page


def ha_dashboard_page_active(page: Mapping[str, Any]) -> bool:
    """Return whether a normalized page is switched on and has both addresses it needs."""

    return page.get(ENABLED_KEY) is True and STREAM_URL_KEY in page and STILL_URL_KEY in page


def configured_ha_dashboard_page(entry: Any) -> dict[str, str] | None:
    """Return camera name and addresses of the page the display shows, or None.

    None where the page is off or the agent cannot play its stream.
    """

    page = normalize_ha_dashboard_page(entry_config_value(entry, CONF_HA_DASHBOARD_PAGE, {}))
    if not ha_dashboard_page_active(page) or not entry_live_camera_supported(entry):
        return None
    return {"camera": HA_DASHBOARD_CAMERA, **{key: page[key] for key in ADDRESS_KEYS if key in page}}


def ha_dashboard_stream(entry: Any) -> dict[str, str]:
    """Return camera name -> stream address the agent is to know for the page, if it is on."""

    page = normalize_ha_dashboard_page(entry_config_value(entry, CONF_HA_DASHBOARD_PAGE, {}))
    return {HA_DASHBOARD_CAMERA: page[STREAM_URL_KEY]} if ha_dashboard_page_active(page) else {}


def ha_dashboard_display_page(page: Mapping[str, str]) -> dict[str, Any]:
    """Return the display's page: camera name, still and touch address, no stream address."""

    stream = {"camera": page["camera"], "still": page[STILL_URL_KEY]}
    if stream["still"].startswith("https://"):
        stream["still"] = "http://127.0.0.1:8090/ui/livecam/dashboard-still"
    if TOUCH_URL_KEY in page:
        stream["touch"] = page[TOUCH_URL_KEY]
    return {"title": HA_DASHBOARD_TITLE, "badges": [], "items": [], "weather": None, "stream": stream}

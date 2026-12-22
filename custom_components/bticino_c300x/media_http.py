"""Shared parts of the integration's authenticated media views.

A leaf module: each view answers with these helpers without importing the
module that registers all of them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiohttp import web
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .entry_types import BticinoC300XConfigEntry

if TYPE_CHECKING:
    class HomeAssistantView:
        """Typed subset of Home Assistant's HTTP view base."""

        url: str
        extra_urls: list[str]
        name: str
        requires_auth: bool
else:
    from homeassistant.components.http import HomeAssistantView

__all__ = ["HomeAssistantView", "media_response", "media_window", "runtime_entry"]


def runtime_entry(hass: HomeAssistant, entry_id: str) -> BticinoC300XConfigEntry | None:
    """Return a loaded C300X entry by id."""

    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        return None
    if not hasattr(entry, "runtime_data"):
        return None
    return entry


def media_window(request: web.Request, size: int) -> tuple[int, int] | None:
    """Return the requested byte range of a file of this size, None for all of it."""

    try:
        requested = getattr(request, "http_range", slice(None))
    except ValueError as err:
        raise web.HTTPRequestRangeNotSatisfiable(
            headers={"Content-Range": f"bytes */{size}"}
        ) from err
    if requested.start is None and requested.stop is None:
        return None
    start = requested.start or 0
    if start < 0:
        start = max(0, size + start)
    stop = min(size, requested.stop if requested.stop is not None else size)
    if start >= size or stop <= start:
        raise web.HTTPRequestRangeNotSatisfiable(
            headers={"Content-Range": f"bytes */{size}"}
        )
    return start, stop


def media_response(
    request: web.Request, content: bytes, content_type: str, *, size: int | None = None,
) -> web.Response:
    """Answer with the content; with a size, the content is already the requested range."""

    headers = {"Cache-Control": "no-store", "Accept-Ranges": "bytes"}
    total = len(content) if size is None else size
    window = media_window(request, total)
    if window is None:
        return web.Response(body=content, content_type=content_type, headers=headers)
    start, stop = window
    headers["Content-Range"] = f"bytes {start}-{stop - 1}/{total}"
    return web.Response(
        body=content[start:stop] if size is None else content,
        status=206, content_type=content_type, headers=headers,
    )

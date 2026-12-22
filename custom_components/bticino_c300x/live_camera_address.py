"""The stream address of a live camera, as the agent takes it.

A leaf module: the camera tiles and the HA dashboard page check addresses
with it without importing the camera sync.
"""

from __future__ import annotations

import ipaddress
from typing import Any

# The agent's limits, see "Live camera view" in native_agent/API.md.
LIVE_URL_MAX_LENGTH = 255
_AUTHORITY_MAX_LENGTH = 127
_USER_MAX_LENGTH = 95
_SCHEMES = ("rtsp://", "rtsps://")


def live_camera_url(value: Any) -> str:
    """Return a stream address the agent takes, or raise ValueError.

    The agent accepts RTSP or RTSPS with a numeric IPv4 address, not names,
    and refuses whatever could end a request line or a header.
    """

    url = str(value or "").strip()
    scheme = next((scheme for scheme in _SCHEMES if url.startswith(scheme)), None)
    if scheme is None or len(url) > LIVE_URL_MAX_LENGTH:
        raise ValueError("invalid live camera address")
    if any(not "!" <= char <= "~" or char in '"\\' for char in url):
        raise ValueError("invalid live camera address")
    authority, slash, _path = url[len(scheme):].partition("/")
    if not slash or not authority or len(authority) > _AUTHORITY_MAX_LENGTH:
        raise ValueError("invalid live camera address")
    user, at, host_port = authority.rpartition("@")
    if at and (len(user) > _USER_MAX_LENGTH or ":" not in user):
        raise ValueError("invalid live camera address")
    host, colon, port = host_port.partition(":")
    if colon and not (port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535):
        raise ValueError("invalid live camera address")
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        raise ValueError("invalid live camera address") from None
    return url


def entry_live_camera_supported(entry: Any) -> bool:
    """Return whether the entry's agent can show a camera's live video."""

    capabilities = getattr(getattr(entry, "runtime_data", None), "capabilities", None)
    display = capabilities.get("display") if isinstance(capabilities, dict) else None
    return isinstance(display, dict) and display.get("live_camera") is True

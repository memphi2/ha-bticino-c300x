"""RTSP host and URL helpers for C300X media paths."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..const import (
    CONF_AGENT_HOST,
    DEFAULT_VIDEO_PORT,
)
from ..entry_config import entry_config_value, entry_video_enabled
from ..entry_types import BticinoC300XConfigEntry


def agent_host_for_socket(host: Any) -> str:
    """Return an agent host in a form accepted by socket APIs."""

    text = str(host or "").strip()
    if text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    return text.replace("%25", "%")


def agent_host_for_url(host: Any) -> str:
    """Return an agent host in a form accepted in RTSP URLs."""

    text = agent_host_for_socket(host)
    if ":" in text and not text.startswith("["):
        text = text.replace("%", "%25")
        return f"[{text}]"
    return text


def normalize_rtsp_path(value: Any, *, default_path: str) -> str:
    """Return an RTSP path with a leading slash."""

    path = str(value or "").strip() or default_path
    return path if path.startswith("/") else f"/{path}"


def build_rtsp_url(
    *,
    host: Any,
    port: int,
    path: Any,
    default_path: str,
) -> str:
    """Build a C300X RTSP URL from host, port and path values."""

    normalized_path = normalize_rtsp_path(str(path or "").strip(), default_path=default_path)
    return f"rtsp://{agent_host_for_url(host)}:{port}{normalized_path}"


def station_source_url(entry: BticinoC300XConfigEntry, path: str) -> str | None:
    """Build a native source URL without starting media, including during provider discovery."""
    if (entry.runtime_data.capabilities.get("unit_stream") is not True
            or not entry_video_enabled(entry)):
        return None
    host = agent_host_for_url(entry_config_value(entry, CONF_AGENT_HOST, ""))
    if not host or any(c in host for c in "/?#@"):
        return None
    try:
        authority = urlsplit(f"rtsp://{host}:{DEFAULT_VIDEO_PORT}").netloc
    except ValueError:
        return None
    return urlunsplit(("rtsp", authority, path, "", ""))

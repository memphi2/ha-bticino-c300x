"""The station has one on-demand view: a user's explicit start of another unit takes it over."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
from contextlib import suppress
from typing import Any
from urllib.parse import unquote, urlsplit

from .rtsp_url import agent_host_for_socket

VIEW_TAKEN_OVER = "view_taken_over"
VIEW_OTHER_UNIT = "view_other_unit"
_REFUSAL_HEADER = b"x-c300x-refusal:"
_RESPONSE_LIMIT = 4096
_PROBE_SECONDS = 2.0
_RELEASE_SECONDS = 5.0
_RELEASE_POLL_SECONDS = 0.2


def close_fixed_views(resources: Any, keep: object | None = None) -> None:
    """Tell every open fixed-camera view, except keep's, that it was taken over."""

    for owner, close in tuple(getattr(resources, "fixed_view_closers", {}).items()):
        if owner is not keep:
            close(VIEW_TAKEN_OVER)


def note_activation(runtime: Any, result: object) -> None:
    """An activation that ended another unit's view closes the fixed views that showed it."""

    if isinstance(result, Mapping) and result.get("view_taken_over") is True:
        close_fixed_views(getattr(runtime, "resources", None))


async def async_take_view(runtime: Any, source: str, taker: object) -> None:
    """Before a fixed camera opens source: end a running view of another unit.

    The agent answers that source's DESCRIBE with its refusal while another
    unit's view runs; a view of the same unit is joined and left running.
    """

    try:
        status = await runtime.api.async_doorbell_video_status()
    except Exception:  # noqa: BLE001 - the stream reports an unreachable agent
        return
    bridge = _bridge(status)
    if not (bridge.get("media_active") or bridge.get("media_starting")):
        return
    if await async_rtsp_refusal(source) != VIEW_OTHER_UNIT:
        return
    resources = runtime.resources
    close_fixed_views(resources, keep=taker)
    if (prepare := getattr(resources, "prepare_doorbell_video_stop", None)) is not None:
        await prepare(VIEW_TAKEN_OVER)
    await runtime.api.async_stop_doorbell_video()
    await _async_wait_released(runtime)


async def _async_wait_released(runtime: Any) -> None:
    """Wait, bounded, until the old view's RTSP clients have left the agent."""

    loop = asyncio.get_running_loop()
    deadline = loop.time() + _RELEASE_SECONDS
    while loop.time() < deadline:
        with suppress(Exception):
            clients = _bridge(await runtime.api.async_doorbell_video_status()).get("clients")
            if not isinstance(clients, int) or clients <= 0:
                return
        await asyncio.sleep(_RELEASE_POLL_SECONDS)


def _bridge(status: object) -> Mapping[str, Any]:
    bridge = status.get("bridge") if isinstance(status, Mapping) else None
    return bridge if isinstance(bridge, Mapping) else {}


async def async_rtsp_refusal(rtsp_url: str) -> str | None:
    """DESCRIBE rtsp_url once: the agent's refusal reason, else None."""

    parsed = urlsplit(rtsp_url)
    if parsed.scheme != "rtsp" or not parsed.hostname or not parsed.port:
        return None
    request = [
        f"DESCRIBE {_without_credentials(rtsp_url)} RTSP/1.0",
        "CSeq: 1",
        "Accept: application/sdp",
        "User-Agent: HomeAssistant-BTicino-C300X",
    ]
    if parsed.username is not None:
        token = f"{unquote(parsed.username)}:{unquote(parsed.password or '')}".encode()
        request.append(f"Authorization: Basic {base64.b64encode(token).decode('ascii')}")
    writer: asyncio.StreamWriter | None = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(agent_host_for_socket(parsed.hostname), parsed.port),
            timeout=_PROBE_SECONDS,
        )
        writer.write(("\r\n".join(request) + "\r\n\r\n").encode())
        await asyncio.wait_for(writer.drain(), timeout=_PROBE_SECONDS)
        response = await asyncio.wait_for(_read_head(reader), timeout=_PROBE_SECONDS)
    except (OSError, TimeoutError, UnicodeError):
        return None
    finally:
        if writer is not None:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()
    return _refusal(response)


async def _read_head(reader: asyncio.StreamReader) -> bytes:
    head = b""
    while b"\r\n\r\n" not in head and len(head) < _RESPONSE_LIMIT:
        chunk = await reader.read(_RESPONSE_LIMIT - len(head))
        if not chunk:
            break
        head += chunk
    return head


def _refusal(response: bytes) -> str | None:
    lines = response.split(b"\r\n\r\n", 1)[0].split(b"\r\n")
    if not lines[0].startswith(b"RTSP/1.0 453 "):
        return None
    for line in lines[1:]:
        if line.lower().startswith(_REFUSAL_HEADER):
            return line[len(_REFUSAL_HEADER):].strip().decode("ascii", "replace")
    return None


def _without_credentials(rtsp_url: str) -> str:
    parsed = urlsplit(rtsp_url)
    host = parsed.netloc.rsplit("@", 1)[-1]
    return parsed._replace(netloc=host).geturl()

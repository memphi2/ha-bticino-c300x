"""The Smart Home panel routes: its binary, its switch and its session."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, NamedTuple, cast
from urllib.parse import urlsplit

from aiohttp import ClientError

from ._api_core import _C300XApiCore
from .api_errors import (
    C300XAgentApiAuthError,
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
)

PANEL_BINARY_PATH = "/api/v1/panel/binary"
PANEL_CONFIG_PATH = "/api/v1/panel/config"
PANEL_SESSION_PATH = "/api/v1/panel/session"
PANEL_UPGRADE = "c300x-panel"
# The agent refuses a larger binary with 413.
MAX_PANEL_BINARY = 4 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_REASON = re.compile(r"[a-z0-9_]{1,40}\Z")
# The answer to the upgrade request: one status line and a few headers.
_MAX_UPGRADE_HEADER = 4096
_UPLOAD_TIMEOUT = 60.0
_UPGRADE_TIMEOUT = 10.0


def valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and _SHA256.match(value) is not None


class PanelConfigured(NamedTuple):
    """The agent's answer to the button switch."""

    offline: bool
    # Whether the reply named the program in RAM, and its digest (None: none).
    reported: bool
    held: str | None


class _ApiPanelMixin(_C300XApiCore):
    async def async_panel_binary(self) -> str | None:
        """The sha256 of the panel binary the agent holds in RAM, or None."""
        data = await self._request_json("GET", PANEL_BINARY_PATH, request_timeout=5.0)
        if not isinstance(data, dict) or "sha256" not in data:
            raise C300XAgentApiResponseError("Invalid panel binary response")
        digest = data["sha256"]
        if digest is not None and not valid_sha256(digest):
            raise C300XAgentApiResponseError("Invalid panel binary digest")
        return cast(str | None, digest)

    async def async_upload_panel_binary(self, binary: bytes, digest: str) -> None:
        """Send the binary once; the agent keeps it only if the digest matches."""
        if not valid_sha256(digest) or not 0 < len(binary) <= MAX_PANEL_BINARY:
            raise C300XAgentApiResponseError("Invalid panel binary")
        try:
            async with self._session.request(
                "PUT",
                f"{self._base_url}{PANEL_BINARY_PATH}",
                allow_redirects=False,
                headers=self._auth_headers(
                    {
                        "Content-Type": "application/octet-stream",
                        "X-C300X-SHA256": digest,
                    }
                ),
                data=binary,
                timeout=cast(Any, _UPLOAD_TIMEOUT),
            ) as response:
                text = (await response.content.read(65536)).decode("utf-8", "replace")
                self._raise_for_agent_status(response.status, text, PANEL_BINARY_PATH)
        except TimeoutError as err:
            raise C300XAgentApiConnectionError("panel upload timed out") from err
        except ClientError as err:
            raise C300XAgentApiConnectionError(str(err)) from err

    async def async_configure_panel(self, enabled: bool) -> PanelConfigured:
        """Set the button mode; say whether an offline window awaits HA.

        The reply also names the program the agent holds in RAM.
        """
        data = await self._request_json(
            "POST", PANEL_CONFIG_PATH, json_data={"enabled": enabled}, request_timeout=5.0
        )
        if not isinstance(data, dict):
            return PanelConfigured(False, False, None)
        digest = data.get("sha256")
        reported = "sha256" in data and (digest is None or valid_sha256(digest))
        return PanelConfigured(
            data.get("state") == "offline", reported, digest if reported else None
        )

    async def async_resume_panel_session(
        self, digest: str
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Only reconnect an existing window. Never launch a new one."""
        if not valid_sha256(digest):
            raise C300XAgentApiResponseError("Invalid panel binary digest")
        return await self._panel_upgrade(
            "GET", "/api/v1/panel/resume", PANEL_UPGRADE, {"X-C300X-Panel-SHA256": digest}
        )

    async def async_open_panel_session(
        self, digest: str
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Upgrade one connection to the panel's line protocol.

        After the 101 answer the connection belongs to the panel process on
        the station; the agent writes ``END <rc>`` when that process ended.
        """
        if not valid_sha256(digest):
            raise C300XAgentApiResponseError("Invalid panel binary digest")
        return await self._panel_upgrade(
            "GET", PANEL_SESSION_PATH, PANEL_UPGRADE, {"X-C300X-Panel-SHA256": digest}
        )

    async def async_open_panel_audio(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Stream mono signed 16-bit samples to the active panel's speaker."""
        return await self._panel_upgrade(
            "POST", "/api/v1/panel/audio", "c300x-audio", {"Content-Length": "0"}
        )

    async def _panel_upgrade(
        self, method: str, path: str, protocol: str, extra: dict[str, str]
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        address = urlsplit(self._base_url)
        host, port = address.hostname, address.port
        if not host or not port:
            raise C300XAgentApiConnectionError("No agent address")
        authority = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        headers = self._auth_headers(
            {
                "Host": authority,
                "Connection": "Upgrade",
                "Upgrade": protocol,
                **extra,
            }
        )
        request = (
            f"{method} {path} HTTP/1.1\r\n"
            + "".join(f"{name}: {value}\r\n" for name, value in headers.items())
            + "\r\n"
        ).encode()
        writer = None
        try:
            async with asyncio.timeout(_UPGRADE_TIMEOUT):
                reader, writer = await asyncio.open_connection(
                    host, port, limit=1024 * 1024
                )
                writer.write(request)
                await writer.drain()
                head = await reader.readuntil(b"\r\n\r\n")
        except asyncio.CancelledError:
            if writer is not None:
                writer.close()
            raise
        except (TimeoutError, OSError, asyncio.IncompleteReadError) as err:
            if writer is not None:
                writer.close()
            raise C300XAgentApiConnectionError("panel session not opened") from err
        except asyncio.LimitOverrunError as err:
            if writer is not None:
                writer.close()
            raise C300XAgentApiResponseError("Invalid panel session answer") from err
        if len(head) > _MAX_UPGRADE_HEADER:
            writer.close()
            raise C300XAgentApiResponseError("Invalid panel session answer")
        try:
            status, headers = _upgrade_answer(head)
            if status == 101 and headers.get("upgrade", "").lower() == protocol:
                return reader, writer
            reason = await _refusal(reader, headers)
        except BaseException:
            writer.close()
            raise
        writer.close()
        if status == 401:
            raise C300XAgentApiAuthError()
        raise C300XAgentApiConnectionError(
            f"panel session refused: HTTP {status}",
            http_status=status,
            agent_state=reason,
        )


async def _refusal(reader: asyncio.StreamReader, headers: dict[str, str]) -> str | None:
    """The ``error`` field of a refusal, such as panel_busy, if it came in time."""
    length = headers.get("content-length", "")
    if not length.isdecimal() or not 0 < int(length) <= _MAX_UPGRADE_HEADER:
        return None
    try:
        async with asyncio.timeout(2):
            body = await reader.readexactly(int(length))
        data = json.loads(body)
    except (TimeoutError, OSError, asyncio.IncompleteReadError, ValueError):
        return None
    error = data.get("error") if isinstance(data, dict) else None
    return error if isinstance(error, str) and _REASON.match(error) else None


def _upgrade_answer(head: bytes) -> tuple[int, dict[str, str]]:
    text = head.decode("latin-1")
    status_line, *lines = text.split("\r\n")
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/1.") or not parts[1].isdecimal():
        raise C300XAgentApiResponseError("Invalid panel session answer")
    headers = {}
    for line in lines:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    return int(parts[1]), headers

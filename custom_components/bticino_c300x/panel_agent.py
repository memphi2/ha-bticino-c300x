"""The Smart Home panel on the station, through the device agent only.

Home Assistant ships the panel binary in its package. The agent keeps it in
the station's RAM, runs it for one upgraded HTTP connection at a time and
says when the station's Home Assistant button asks for it.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path
from stat import S_ISREG
from typing import TYPE_CHECKING, Any

from ._api_panel import MAX_PANEL_BINARY, valid_sha256
from .capabilities import capability_is_supported
from .const import PANEL_CAPABILITY

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

BINARY = Path(__file__).with_name("device_agent") / "c300x-panel"
# Before the agent was first asked what it holds.
_UNASKED: Any = object()


def panel_supported(capabilities: Mapping[str, Any] | None) -> bool:
    """The one place that decides whether this station runs the panel."""
    return capability_is_supported(capabilities or {}, PANEL_CAPABILITY)


def binary_present(path: Path = BINARY) -> bool:
    """Whether the package carries the panel. Runs in the executor."""
    try:
        info = path.stat()
    except OSError:
        return False
    return S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_PANEL_BINARY


def panel_status(agent_info: Mapping[str, Any] | None, smart_home: Any) -> dict[str, Any]:
    """The panel the agent build allows, for the status sensor and diagnostics.

    The panel has no version of its own: it is the agent's. Its digest is
    shortened to 12 hex digits. `panel_loaded` says whether the agent last
    reported that panel in its RAM; it is left out before Home Assistant asked.
    """
    agent = (agent_info or {}).get("agent")
    digest = agent.get("panel_sha256") if isinstance(agent, Mapping) else None
    if not isinstance(digest, str) or not valid_sha256(digest):
        return {}
    status: dict[str, Any] = {"panel_version": (agent_info or {}).get("version"), "panel_sha256": digest[:12]}
    held = getattr(getattr(smart_home, "binary", None), "held", _UNASKED)
    if held is not _UNASKED:
        status["panel_loaded"] = held == digest
    return status


_Stamp = tuple[int, int, int, int, int]


def _stamp(path: Path) -> _Stamp:
    info = path.stat()
    if not S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_PANEL_BINARY:
        raise ValueError("Invalid panel binary")
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def _prepare(
    path: Path, previous: tuple[_Stamp, str] | None, held: str | None,
) -> tuple[_Stamp, str, bytes | None]:
    stamp = _stamp(path)
    if previous and stamp == previous[0] and held == previous[1]:
        return stamp, previous[1], None
    data = path.read_bytes()
    if len(data) != stamp[-1]:
        raise ValueError("Panel binary changed while read")
    digest = hashlib.sha256(data).hexdigest()
    return stamp, digest, data if digest != held else None


class PanelBinary:
    """Upload the packaged binary once per agent start, never twice at a time."""

    def __init__(
        self, hass: HomeAssistant, path: Path = BINARY, changed: Callable[[], None] | None = None,
    ) -> None:
        self.hass = hass
        self.path = path
        self._lock = asyncio.Lock()
        self._verified: tuple[_Stamp, str] | None = None
        # The digest the agent last reported in its RAM (None: no program).
        self.held: str | None = _UNASKED
        self._changed = changed

    def note_held(self, digest: str | None) -> None:
        """Remember what the agent reported holding; tell the listener of a change."""
        if digest != self.held:
            self.held = digest
            if self._changed is not None:
                self._changed()

    async def async_verified_digest(self) -> str | None:
        """Reuse only an unchanged local digest; the upgrade checks the agent copy."""
        verified = self._verified
        if verified and await self.hass.async_add_executor_job(_stamp, self.path) == verified[0]:
            return verified[1]
        return None

    async def async_ensure(self, api: Any) -> str:
        """Return the digest the agent holds, after an upload if it differs."""
        async with self._lock:
            held = await api.async_panel_binary()
            self.note_held(held)
            stamp, digest, data = await self.hass.async_add_executor_job(
                _prepare, self.path, self._verified, held,
            )
            if data is not None:
                await api.async_upload_panel_binary(data, digest)
                held = await api.async_panel_binary()
                self.note_held(held)
                if held != digest:
                    raise ValueError("Panel binary not kept by the agent")
            self._verified = stamp, digest
            return digest

"""What Home Assistant takes over from the agent's setup answer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .capabilities import gate_capabilities
from .device_profile import remember_station_model
from .display_support import remember_display_support
from .entry_config import entry_video_enabled


def adopt_agent_setup(hass: Any, entry: Any, setup_data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the capabilities the entry uses and keep the facts the agent named.

    The same at the start of an entry and after a Repair talked to a new
    agent: its display support and its model are kept for starts at which
    the agent does not answer.
    """

    capabilities = setup_data.get("capabilities", {})
    gated = gate_capabilities(
        capabilities if isinstance(capabilities, dict) else {},
        doorbell_video_enabled=entry_video_enabled(entry),
    )
    remember_display_support(hass, entry, setup_data)
    remember_station_model(hass, entry, setup_data)
    return gated

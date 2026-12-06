"""Station labels used by Home Assistant; a label alone does not establish ownership."""

from __future__ import annotations

import re

from .const import DOMAIN
from .discovery import discovery_matches_entry

WRONG_STATION = "wrong_device"
STATION_UNREADABLE = "station_identity_unreadable"
_FALLBACK = "c300x-agent"
_MAC_LABEL = re.compile(r"c300x(?:-?([0-9a-f]{12})|-((?:[0-9a-f]{2}:){5}[0-9a-f]{2}))", re.ASCII | re.I)


def agent_station_id(entry_unique_id: str | None) -> str | None:
    """Canonical agent label for a MAC-shaped station ID or its HA unique ID."""

    match = _MAC_LABEL.fullmatch(entry_unique_id) if isinstance(entry_unique_id, str) else None
    if not match:
        return None
    return "c300x-" + (match[1] or match[2]).replace(":", "").lower()


def names_a_station(entry_unique_id: str | None) -> bool:
    """An entry has a station label, rather than a manual address or the shared fallback."""

    expected = str(entry_unique_id or "")
    return bool(expected) and not (
        expected == DOMAIN or expected.startswith(f"{DOMAIN}:") or discovery_matches_entry(_FALLBACK, expected)
    )

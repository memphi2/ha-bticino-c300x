"""Which station an installer's SSH session reached, read without the agent.

An entry is named after its station: the agent derives that name from the
MAC address of wlan0 (native_agent/src/station_id.c); an entry may also carry
a name an earlier agent took from another interface or the host name. The
installer reads those facts over SSH, so a reinstall for an entry finds out
before any write whether the address now leads to another station, also when
the agent there is missing or broken.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .const import DOMAIN
from .discovery import discovery_matches_entry

# The installer's refusal of a station that is not the entry's.
WRONG_STATION = "wrong_device"
# The installer's refusal when the entry's station must be proven and its
# facts could not be read or name no station.
STATION_UNREADABLE = "station_identity_unreadable"
_PREFIX = "c300x-"
# The agent's name when the station gives it neither a MAC address nor a host name.
_FALLBACK = "c300x-agent"
_MAC_NAME = re.compile(r"^c300x[0-9a-f]{12}$")
# Each interface but the loopback one, then the host name, one line each.
_READ = (
    'for f in /sys/class/net/*/address; do n="${f%/address}"; n="${n##*/}"; '
    '[ "$n" = lo ] && continue; echo "mac $(cat "$f" 2>/dev/null)"; done; '
    'echo "host $(cat /proc/sys/kernel/hostname 2>/dev/null)"'
)


@dataclass(frozen=True, slots=True)
class StationNames:
    """The names the agent can give this station."""

    macs: frozenset[str]
    host: str | None


def _mac_name(raw: str) -> str | None:
    digits = "".join(ch for ch in raw if ch in "0123456789abcdefABCDEF")[:12].lower()
    if len(digits) != 12 or set(digits) == {"0"}:
        return None
    return _PREFIX + digits


def _host_name(raw: str) -> str | None:
    # The agent reads at most 63 bytes and keeps 47 of them.
    clean = "".join("-" if ch == "." or not 32 <= ord(ch) < 127 else ch for ch in raw[:63])[:47]
    return _PREFIX + clean if clean else None


def read_station_names(run: Callable[[str], str]) -> StationNames:
    """The station's own facts, read over SSH; nothing is written."""

    macs: set[str] = set()
    host: str | None = None
    for line in run(_READ).splitlines():
        kind, _, value = line.partition(" ")
        if kind == "mac" and (name := _mac_name(value.strip())):
            macs.add(name)
        elif kind == "host":
            host = _host_name(value.strip())
    return StationNames(frozenset(macs), host)


def agent_station_id(entry_unique_id: str | None) -> str | None:
    """The id the agent of an entry named after a MAC address stores, else None."""

    name = str(entry_unique_id or "").replace(":", "").replace("-", "").lower()
    return _PREFIX + name[-12:] if _MAC_NAME.match(name) else None


def names_a_station(entry_unique_id: str | None) -> bool:
    """Whether an entry's unique id is a station name the station's facts can prove.

    Not an entry without one, one set up by address (the name is the
    address), nor one under the agent's fallback name, which every station
    without a MAC address or host name gets.
    """

    expected = str(entry_unique_id or "")
    return bool(expected) and not (
        expected == DOMAIN or expected.startswith(f"{DOMAIN}:") or discovery_matches_entry(_FALLBACK, expected)
    )


def station_matches(entry_unique_id: str | None, names: StationNames) -> bool | None:
    """True when the station is proven to be the entry's, False when proven another.

    None when it cannot be told: an entry without a station name, or
    station facts that could not be read.
    """

    expected = str(entry_unique_id or "")
    candidates = set(names.macs) | ({names.host} if names.host else set())
    if names_a_station(expected) and any(discovery_matches_entry(name, expected) for name in candidates):
        return True
    return False if station_is_another(expected, names) else None


def station_is_another(entry_unique_id: str | None, names: StationNames) -> bool:
    """True only when the station is proven not to be the entry's.

    An entry without a station name (one set up by address, or under the
    agent's fallback name) proves nothing, nor does a station whose facts
    could not be read: the reinstall then goes ahead.
    """

    expected = str(entry_unique_id or "")
    if not names_a_station(expected):
        return False
    candidates = set(names.macs) | ({names.host} if names.host else set())
    if any(discovery_matches_entry(name, expected) for name in candidates):
        return False
    if _MAC_NAME.match(expected.replace(":", "").replace("-", "").lower()):
        # Named after a MAC address: proven only by the station's own ones.
        return bool(names.macs)
    return names.host is not None

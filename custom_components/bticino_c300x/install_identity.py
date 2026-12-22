"""Decide station ownership from one installer's SSH session, before writing."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from hmac import compare_digest
from typing import Any

from .const import CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN, CONF_STATION_ID
from .entry_config import entry_config_value
from .station_identity import STATION_UNREADABLE, WRONG_STATION, agent_station_id

CONF_STATION_WLAN_ID = "station_wlan_id"
UNCERTAIN = "reinstall_identity_unavailable"
_MAC = re.compile(r"(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}")
_ID = re.compile(r"c300x-[a-f0-9]{12}")


class InstallIdentityError(Exception):
    """No mutation is authorized by the observed evidence."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def read_wlan_id(run: Callable[[str], str]) -> str | None:
    """Read only the hardware address used by the bundled agent's station_id.c."""
    raw = run("cat /sys/class/net/wlan0/address 2>/dev/null || :").strip()
    if not _MAC.fullmatch(raw):
        return None
    digits = raw.replace(":", "").lower()
    if int(digits[:2], 16) & 3 or int(digits, 16) == 0:
        return None
    return f"c300x-{digits}"


@dataclass(frozen=True, slots=True)
class InstallOwner:
    entry_id: str
    unique_id: str
    api_token: str = field(repr=False)
    maintenance_token: str = field(repr=False)
    wlan_id: str | None = None
    saved_id: str | None = None
    disabled: bool = False

    @property
    def station_id(self) -> str | None:
        return agent_station_id(self.unique_id) or self.saved_id


@dataclass(frozen=True, slots=True)
class InstallIntent:
    owners: tuple[InstallOwner, ...] = ()
    expected_entry_id: str | None = None


@dataclass(frozen=True, slots=True)
class InstallBinding:
    entry_id: str | None
    station_id: str
    reuse_existing: bool = False
    wlan_id: str | None = None


def install_intent(entries: Iterable[Any], expected_entry_id: str | None = None) -> InstallIntent:
    """Take an immutable snapshot. Ignored announcements have never owned a station."""
    return InstallIntent(tuple(
        InstallOwner(
            entry.entry_id, str(entry.unique_id or ""),
            entry_config_value(entry, CONF_AGENT_TOKEN, "") or "",
            entry_config_value(entry, CONF_MAINTENANCE_TOKEN, "") or "",
            _canonical(entry.data.get(CONF_STATION_WLAN_ID)), _canonical(entry.data.get(CONF_STATION_ID)),
            bool(getattr(entry, "disabled_by", None)),
        )
        for entry in entries if getattr(entry, "source", None) != "ignore"
    ), expected_entry_id)


def _canonical(value: object) -> str | None:
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def _secret(value: object) -> bytes:
    return value.encode() if isinstance(value, str) and len(value) >= 32 else b""


def _key_match(saved: str, actual: object) -> bool:
    key = _secret(saved)
    return bool(key) and compare_digest(key, _secret(actual))


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = config.get(name, {})
    if not isinstance(value, Mapping):
        raise InstallIdentityError(UNCERTAIN)
    return value


def decide_install(intent: InstallIntent, existing: dict[str, Any] | None, wlan_id: str | None) -> InstallBinding:
    """Return one owner or a fresh hardware ID. IP, host name and USB are never evidence.

    Finding an existing installation through Add (rather than an entry's own
    repair) can recover its endpoint, but cannot rotate its keys or rewrite it.
    """
    config = existing if existing is not None else {}
    pin = _section(config, "device").get("stationId", "")
    if pin != "" and _canonical(pin) is None:
        raise InstallIdentityError(UNCERTAIN)
    pinned = _canonical(pin)
    api, maintenance = _section(config, "api").get("token"), _section(config, "maintenance").get("adminToken")
    matches: list[tuple[InstallOwner, bool]] = []
    uncertain = False
    for owner in intent.owners:
        access = _key_match(owner.api_token, api)
        admin = _key_match(owner.maintenance_token, maintenance)
        hardware = owner.wlan_id or owner.station_id
        physical = wlan_id is not None and hardware == wlan_id
        if access or admin or physical:
            if (
                owner.disabled or (owner.wlan_id and wlan_id and owner.wlan_id != wlan_id)
                or (owner.saved_id and owner.station_id != owner.saved_id)
                or (pinned and owner.station_id and owner.station_id != pinned)
            ):
                raise InstallIdentityError(UNCERTAIN)
            matches.append((owner, access and admin))
        elif existing is not None and not (owner.wlan_id and wlan_id and owner.wlan_id != wlan_id):
            # A pin is a label, not evidence that these are two separate monitors.
            if owner.station_id and (
                pinned is None or pinned == owner.station_id or not (_secret(owner.api_token) and _secret(api))
            ):
                uncertain = True
    if len(matches) > 1:
        raise InstallIdentityError(UNCERTAIN)
    if matches:
        owner, both_keys = matches[0]
        if intent.expected_entry_id is not None and owner.entry_id != intent.expected_entry_id:
            raise InstallIdentityError(WRONG_STATION)
        station_id = owner.station_id or pinned or wlan_id
        if station_id is None or any(
            o is not owner and station_id in (o.station_id, o.saved_id, o.wlan_id) for o in intent.owners
        ):
            raise InstallIdentityError(UNCERTAIN)
        reuse = intent.expected_entry_id is None
        if reuse and (not both_keys or pinned != station_id):
            raise InstallIdentityError(UNCERTAIN)
        return InstallBinding(owner.entry_id, station_id, reuse, wlan_id)
    if intent.expected_entry_id is not None:
        expected = next((o for o in intent.owners if o.entry_id == intent.expected_entry_id), None)
        if expected and expected.wlan_id and wlan_id and expected.wlan_id != wlan_id:
            raise InstallIdentityError(WRONG_STATION)
        raise InstallIdentityError(STATION_UNREADABLE)
    if uncertain or wlan_id is None or any(wlan_id in (o.station_id, o.saved_id) for o in intent.owners):
        raise InstallIdentityError(UNCERTAIN)
    return InstallBinding(None, wlan_id, wlan_id=wlan_id)

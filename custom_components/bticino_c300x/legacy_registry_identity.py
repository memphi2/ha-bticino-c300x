"""Verify the entry behind the old shared USB name without sending its keys."""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field
from typing import Any

from aiohttp import ClientError, ClientTimeout
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import aiohttp_client

from . import discovery_move
from ._api_normalize import build_agent_base_url
from .agent_update import UPDATE_STATE_UP_TO_DATE, AgentUpdateState
from .config_flow_identity import (
    entry_connection_matches_discovery,
    entry_identity_connection,
)
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_STATION_ID,
    DOMAIN,
)
from .discovery import discovery_matches_entry
from .http_body import read_capped_body
from .station_identity import agent_station_id

# A selector for the legacy registry format, never evidence of ownership.
USB_ID = "c300x-000350810210"


def uses_usb_id(entry: Any) -> bool:
    return discovery_matches_entry(USB_ID, getattr(entry, "unique_id", None))


def bundle_matches(state: AgentUpdateState | None) -> bool:
    """The normal agent Repair comparison, with no missing identity fields."""
    return bool(
        state and state.state == UPDATE_STATE_UP_TO_DATE
        and state.installed_version and state.installed_version == state.available_version
        and state.installed_api_version and state.installed_api_version == state.available_api_version
        and state.installed_bundle_hash and state.installed_bundle_hash == state.available_bundle_hash
    )


@dataclass(frozen=True, slots=True)
class _SavedOwner:
    entry: Any = field(repr=False)
    unique_id: str
    endpoint: tuple[str, int]
    saved: dict[str, Any] = field(repr=False)

    def is_current(self, hass: Any) -> bool:
        return (
            hass.config_entries.async_get_entry(self.entry.entry_id) is self.entry
            and self.entry.unique_id == self.unique_id
            and entry_identity_connection(self.entry) == self.saved
        )


@dataclass(frozen=True, slots=True)
class LegacyRegistryProof:
    owner: _SavedOwner
    reported: str
    previous: str | None

    def is_current(self, hass: Any) -> bool:
        owner = self.owner
        if (not owner.is_current(hass) or owner.entry.disabled_by is not None
                or owner.entry.data.get(CONF_STATION_ID) != self.previous
                or self.previous not in (None, USB_ID, self.reported)):
            return False
        for other in hass.config_entries.async_entries(DOMAIN):
            if other is owner.entry:
                continue
            if (
                uses_usb_id(other) or discovery_matches_entry(self.reported, other.unique_id)
                or discovery_matches_entry(self.reported, other.data.get(CONF_STATION_ID))
                or entry_identity_connection(other)[CONF_AGENT_TOKEN] == owner.saved[CONF_AGENT_TOKEN]
                or entry_connection_matches_discovery(other, owner.saved)
                or entry_connection_matches_discovery(other, {
                    CONF_AGENT_HOST: owner.endpoint[0], CONF_AGENT_PORT: owner.endpoint[1],
                })
            ):
                return False
        return True


async def _public_version(hass: Any, host: str, port: int) -> str | None:
    """Public version hint, not an ownership or bundle check."""
    url = f"{build_agent_base_url(host, port)}/api/v1/health"
    try:
        async with aiohttp_client.async_get_clientsession(hass).request(
            "GET", url, allow_redirects=False, timeout=ClientTimeout(total=3),
        ) as response:
            if response.status != 200:
                return None
            raw = await read_capped_body(response.content, response.content_length, 4096)
            body = json.loads(raw) if raw else None
    except (TimeoutError, ClientError, ValueError):
        return None
    version = body.get("version") if isinstance(body, dict) and body.get("ok") is True else None
    return version if isinstance(version, str) else None


async def async_prove_registry_owner(hass: Any, entry: Any, version: str | None) -> LegacyRegistryProof | None:
    """Collect proof *before* normal authenticated setup. Never use discovery as an endpoint."""
    saved = entry_identity_connection(entry)
    token = saved[CONF_AGENT_TOKEN]
    if not version:
        return None
    previous, old_uid = entry.data.get(CONF_STATION_ID), entry.unique_id
    addresses = await discovery_move.async_ipv4_addresses(saved[CONF_AGENT_HOST])
    if len(addresses) != 1:
        return None
    host, port = addresses[0], int(saved[CONF_AGENT_PORT])
    owner = _SavedOwner(entry, old_uid, (host, port), saved)
    if await _public_version(hass, host, port) != version:
        return None  # No owner lookup on an old agent. Its ordinary Repair stays in charge.
    # 3.0 has no station_id to ask the verifier about. Obtain only an untrusted
    # name on the same nonce-only route, then verify it with a fresh challenge.
    status, reply = await discovery_move._async_request_proof(hass, host, port, secrets.token_hex(32))
    name = reply.get("id") if status == 200 and isinstance(reply, dict) else None
    if name == USB_ID:
        return None
    if (not isinstance(name, str) or agent_station_id(name) != name or name == "c300x-000000000000"
            or not isinstance(token, str) or len(token) < 32):
        raise ConfigEntryNotReady("Cannot verify ownership of the station's changed identity")
    proof = LegacyRegistryProof(owner, name, previous)
    if (not proof.is_current(hass)
            or await discovery_move.async_identity_proven(hass, host, port, name, token) is not True
            or not proof.is_current(hass)):
        raise ConfigEntryNotReady("Cannot verify ownership of the station's changed identity")
    return proof

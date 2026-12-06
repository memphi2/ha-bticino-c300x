"""Hand setup credentials to the entry identified by the SSH installer."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from typing import Any, cast

from homeassistant.config_entries import SOURCE_IGNORE, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow

from .capabilities import entry_device_ui_configured
from .config_flow_entry_update import async_ensure_entry_reload
from .config_flow_identity import (
    entry_identity_connection,
    entry_uses_manual_setup_unique_id,
    stable_unique_id_from_setup_data,
)
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_MAINTENANCE_TOKEN,
    DEFAULT_AGENT_PORT,
    DOMAIN,
)
from .device_installer import C300XDeviceInstallError, C300XDeviceInstallResult
from .device_profile import QT4_ONDISK, QT5_ONDISK, QT5_RCC, entry_known_model
from .device_ssh_login import SSH_UNREACHABLE
from .discovery import discovery_matches_entry
from .discovery_move import async_identity_proven, async_ipv4_addresses
from .entry_config import entry_config_value
from .factory_login import login_model
from .install_identity import (
    CONF_STATION_WLAN_ID,
    InstallBinding,
    InstallIntent,
    InstallOwner,
    install_intent,
)
from .reinstall_dashboard_touch import async_restore_touch
from .station_identity import STATION_UNREADABLE, WRONG_STATION

KEYS = (CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN)
ENTRY_UPDATED = "reinstall_entry_updated"
# The same for a Classe 100X, whose display pages come back only by the user's activation.
ENTRY_UPDATED_C100X = "reinstall_entry_updated_c100x"
# A setup with keys that work reached the station of an older entry.
KEYS_ENTRY_UPDATED = "station_entry_updated"
# The entry the setup installs the agent for was removed while it ran.
REINSTALL_ENTRY_REMOVED = "reinstall_entry_removed"
# How an install for the entry at the setup's address ended before it wrote
# anything: another station there, no SSH, or a station it cannot identify.
REINSTALL_REFUSALS = {
    WRONG_STATION: "address_of_another_station",
    SSH_UNREACHABLE: "reinstall_ssh_unreachable",
    STATION_UNREADABLE: "reinstall_station_unreadable",
}


async def async_station_entry(
    hass: Any,
    entries: Iterable[Any],
    unique_id: str | None,
    connection: dict[str, Any],
) -> Any | None:
    """Find a legacy entry for authenticated, manually supplied credentials only."""

    if unique_id is None:
        return None
    port = int(connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT))
    token = connection[CONF_AGENT_TOKEN]
    setup_proven: bool | None = None
    for entry in entries:
        host = str(entry_config_value(entry, CONF_AGENT_HOST, "") or "").strip()
        if not host or not entry_uses_manual_setup_unique_id(entry) or getattr(entry, "disabled_by", None):
            continue
        addresses = await async_ipv4_addresses(host)
        if addresses and setup_proven is None:
            setup_proven = await _async_proven_at(
                hass, await async_ipv4_addresses(str(connection[CONF_AGENT_HOST])), port, unique_id, token,
            )
        if addresses and not setup_proven:
            return None
        if await _async_proven_at(hass, addresses, port, unique_id, token):
            return entry
    return None


async def _async_proven_at(hass: Any, addresses: list[str], port: int, unique_id: str, token: str) -> bool:
    """Whether one of the IPv4 addresses proves the station's identity."""

    for address in addresses:
        if await async_identity_proven(hass, address, port, unique_id, token):
            return True
    return False


async def _async_identity_free_for(hass: Any, entry: Any, unique_id: str) -> bool:
    """Whether ``entry`` can take the station's identity.

    An ignored entry holding it (a dismissed announcement of the station) is
    removed, as HA removes it when a flow creates the entry it ignored. Any
    other entry holding it keeps it.
    """

    holder = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
    if holder is None or holder is entry:
        return True
    if getattr(holder, "source", None) != SOURCE_IGNORE:
        return False
    await hass.config_entries.async_remove(holder.entry_id)
    holder = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
    return holder is None or holder is entry


@dataclass(frozen=True, slots=True)
class _Owner:
    entry: Any = field(repr=False)
    identity: InstallOwner
    host: str
    port: int

    @classmethod
    def capture(cls, entry: Any, identity: InstallOwner) -> _Owner:
        connection = entry_identity_connection(entry)
        return cls(entry, identity, connection[CONF_AGENT_HOST], connection[CONF_AGENT_PORT])

    def require_current(self, hass: Any) -> None:
        entry = hass.config_entries.async_get_entry(self.identity.entry_id)
        if (entry is not self.entry or install_intent([entry]).owners != (self.identity,)
                or _Owner.capture(entry, self.identity) != self):
            raise AbortFlow(REINSTALL_ENTRY_REMOVED)


@dataclass(frozen=True, slots=True)
class _Handoff:
    """What SSH established; result is absent only for a partially written install."""

    binding: InstallBinding
    endpoint: tuple[str, int]
    keys: tuple[str, str] = field(repr=False)
    owner: _Owner | None
    result: C300XDeviceInstallResult | None

    def require_current(self, hass: Any) -> None:
        if self.owner is not None:
            self.owner.require_current(hass)


def _update_entry(hass: Any, entry: Any, data: dict[str, Any], *, unique_id: str | None = None) -> None:
    updates: dict[str, Any] = {
        "data": {**entry.data, **data},
        "options": {key: value for key, value in entry.options.items() if key not in data},
    }
    if unique_id is not None:
        updates["unique_id"] = unique_id
    had_listeners = bool(entry.update_listeners)
    changed = hass.config_entries.async_update_entry(entry, **updates)
    async_ensure_entry_reload(hass, entry, changed=bool(changed), had_listeners=had_listeners, force=True)


async def async_hand_keys_to_entry(
    hass: Any,
    entry: Any,
    connection: dict[str, Any],
    *,
    unique_id: str | None,
    display_pending: bool,
    pages_owed: bool = False,
    owner: _Owner | None = None,
    wlan_id: str | None = None,
) -> bool:
    """Save the keys on the station and the address that reached it in the entry.

    A key the setup did not get (an empty maintenance key typed) leaves the
    entry's own. An older entry takes the station's identity; when another
    entry that is not ignored holds it, nothing changes (False). With
    ``pages_owed`` the entry records the whole display follow-up, pages
    included, for the core Repair.
    """

    takes_identity = unique_id is not None and entry_uses_manual_setup_unique_id(entry)
    if takes_identity and not await _async_identity_free_for(hass, entry, cast(str, unique_id)):
        return False
    if owner is not None:
        owner.require_current(hass)
    data = {key: connection[key] for key in KEYS if connection.get(key)}
    if wlan_id is not None:
        data[CONF_STATION_WLAN_ID] = wlan_id
    data[CONF_AGENT_HOST] = connection[CONF_AGENT_HOST]
    data[CONF_AGENT_PORT] = int(connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT))
    if display_pending or pages_owed:
        # As a reauth reinstall: the core Repair runs the display step it owes.
        data[CONF_DISPLAY_FOLLOWUP_PENDING] = pages_owed or entry.data.get(CONF_DISPLAY_FOLLOWUP_PENDING, False)
    _update_entry(hass, entry, data, unique_id=unique_id if takes_identity else None)
    return True


class StationEntrySteps:
    """Setup steps that keep one entry per station across an agent install."""

    _setup_expected: _Owner | None = None
    _setup_handoff: _Handoff | None = None
    _setup_install_task: asyncio.Task[None] | None = None

    @property
    def _setup_reinstall_entry(self) -> str | None:
        return self._setup_expected.identity.entry_id if self._setup_expected else None

    def _setup_expect_entry(self: Any, entry: Any) -> None:
        self._setup_expected = _Owner.capture(entry, install_intent([entry]).owners[0])

    def _setup_reinstall_target(self: Any) -> Any | None:
        if self._setup_expected is not None:
            self._setup_expected.require_current(self.hass)
            return self._setup_expected.entry
        return None

    def _setup_login_model(self: Any) -> str:
        if model := login_model(self._setup_agent_info):
            return model
        entry = self._setup_reinstall_target()
        return (entry_known_model(entry) or "") if entry is not None else ""

    def _setup_owners(self: Any) -> tuple[InstallIntent, dict[str, _Owner]]:
        entries = {entry.entry_id: entry for entry in self._async_current_entries()}
        intent = install_intent(entries.values(), self._setup_reinstall_entry)
        return intent, {o.entry_id: _Owner.capture(entries[o.entry_id], o) for o in intent.owners}

    def _setup_reinstall_refused(self: Any, err: Exception) -> ConfigFlowResult | None:
        entry = self._setup_reinstall_target()
        reason = REINSTALL_REFUSALS.get(getattr(err, "reason", ""))
        if entry is None or reason is None:
            return None
        return cast(ConfigFlowResult, self.async_abort(
            reason=reason, description_placeholders={"name": str(getattr(entry, "title", "") or "")},
        ))

    def _setup_install_keys(self: Any) -> tuple[str, str]:
        prior: _Handoff | None = self._setup_handoff
        if prior is not None:
            prior.require_current(self.hass)
            return prior.keys
        return secrets.token_urlsafe(32), secrets.token_urlsafe(32)

    async def _async_record_install(
        self: Any, binding: InstallBinding, result: C300XDeviceInstallResult | None, owners: dict[str, _Owner],
        endpoint: tuple[str, int], keys: tuple[str, str],
    ) -> None:
        owner = owners.get(binding.entry_id) if binding.entry_id is not None else None
        expected = self._setup_reinstall_entry
        if ((binding.entry_id is not None and owner is None)
                or (expected is not None and (expected != binding.entry_id or binding.reuse_existing))
                or (binding.reuse_existing and (owner is None or result is None))):
            raise AbortFlow(REINSTALL_ENTRY_REMOVED)
        if owner is not None:
            owner.require_current(self.hass)
            if binding.reuse_existing:
                keys = (owner.identity.api_token, owner.identity.maintenance_token)
            else:
                kind = result.display_kind if result is not None else ""
                connection = {CONF_AGENT_HOST: endpoint[0], CONF_AGENT_PORT: endpoint[1],
                              CONF_AGENT_TOKEN: keys[0], CONF_MAINTENANCE_TOKEN: keys[1]}
                if not await async_hand_keys_to_entry(
                    self.hass, owner.entry, connection, owner=owner, wlan_id=binding.wlan_id,
                    unique_id=stable_unique_id_from_setup_data({"device_id": binding.station_id}),
                    display_pending=result is not None and result.display_pending,
                    pages_owed=kind in (QT4_ONDISK, QT5_RCC) and entry_device_ui_configured(owner.entry) is True,
                ):
                    raise AbortFlow(REINSTALL_ENTRY_REMOVED)
                # Subsequent checks must compare against our committed changes.
                self._setup_expect_entry(owner.entry)
                owner = self._setup_expected
        self._setup_handoff = _Handoff(binding, endpoint, keys, owner, result)
        if result is None and owner is not None:
            await async_restore_touch(self.hass, owner.entry, keys[1], install_verified=False)

    async def _async_install_and_record(
        self: Any, install: Callable[[], Coroutine[Any, Any, C300XDeviceInstallResult]],
        owners: dict[str, _Owner], endpoint: tuple[str, int], keys: tuple[str, str],
    ) -> None:
        try:
            result = await install()
        except C300XDeviceInstallError as err:
            if err.keys_written:
                if err.binding is None:
                    raise AbortFlow(REINSTALL_ENTRY_REMOVED) from err
                await self._async_record_install(err.binding, None, owners, endpoint, keys)
            raise
        await self._async_record_install(result.binding, result, owners, endpoint, keys)

    async def _async_wait_for_install(self: Any, work: Coroutine[Any, Any, None] | None = None) -> None:
        """Only SSH and its local handoff outlive a disconnected flow submission."""
        task = self._setup_install_task
        if work is not None:
            create = getattr(self.hass, "async_create_task", None)
            task = self._setup_install_task = create(work, f"{DOMAIN} setup install") if create else asyncio.create_task(work)
            # A disconnected submit may never return for an exception from its worker.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        assert task is not None
        try:
            await asyncio.shield(task)
        finally:
            if task.done():
                self._setup_install_task = None

    async def _async_finish_reattach(self: Any, done: _Handoff) -> ConfigFlowResult:
        """Prove the HTTP endpoint without disclosing either key. SSH wrote nothing."""
        owner = done.owner
        assert owner is not None
        owner.require_current(self.hass)
        host, port = done.endpoint
        if not await async_identity_proven(self.hass, host, port, done.binding.station_id, done.keys[0]):
            return cast(ConfigFlowResult, self._show_bootstrap_verify_error("reinstall_identity_unavailable"))
        owner.require_current(self.hass)
        endpoint: dict[str, Any] = {CONF_AGENT_HOST: host, CONF_AGENT_PORT: port}
        if done.binding.wlan_id is not None:
            endpoint[CONF_STATION_WLAN_ID] = done.binding.wlan_id
        _update_entry(self.hass, owner.entry, endpoint)
        return cast(ConfigFlowResult, self.async_abort(
            reason=KEYS_ENTRY_UPDATED, description_placeholders={"name": owner.entry.title},
        ))

    async def _async_finish_written_owner(self: Any, done: _Handoff) -> ConfigFlowResult:
        owner = done.owner
        assert owner is not None and done.result is not None
        owner.require_current(self.hass)
        await async_restore_touch(self.hass, owner.entry, done.keys[1], install_verified=True)
        owner.require_current(self.hass)
        return cast(ConfigFlowResult, self.async_abort(
            reason=ENTRY_UPDATED_C100X if done.result.display_kind == QT5_ONDISK else ENTRY_UPDATED,
            description_placeholders={"name": owner.entry.title},
        ))

    async def _async_hand_keys_to_station_entry(self: Any) -> ConfigFlowResult | None:
        """Only manually supplied and authenticated keys may adopt a legacy entry."""
        unique_id = self._setup_unique_id
        if unique_id is None or self._setup_handoff is not None:
            return None
        entries = list(self._async_current_entries())
        if any(discovery_matches_entry(unique_id, getattr(e, "unique_id", None)) for e in entries):
            return None
        _, owners = self._setup_owners()
        entry = await async_station_entry(self.hass, entries, unique_id, self._setup_connection)
        if entry is None or not await async_hand_keys_to_entry(
            self.hass, entry, self._setup_connection, unique_id=unique_id, display_pending=False,
            owner=owners[entry.entry_id],
        ):
            return None
        return cast(ConfigFlowResult, self.async_abort(
            reason=KEYS_ENTRY_UPDATED, description_placeholders={"name": str(getattr(entry, "title", "") or "")},
        ))

    @callback
    def _async_abort_duplicate_setup_flows(self: Any, unique_id: str) -> None:
        """Abort parallel discovery flows that target the same just-installed agent."""

        flow_manager = getattr(getattr(self.hass, "config_entries", None), "flow", None)
        if flow_manager is None:
            return
        for progress in self._async_in_progress(
            include_uninitialized=True,
            match_context={"unique_id": unique_id},
        ):
            flow_manager.async_abort(progress["flow_id"])

"""A setup whose agent install serves a station that already has an entry.

The keys of an installed agent exist only in the entry that installed it. A
setup that installs the agent again writes new keys, and which station it
reached is known only after the install: the duplicate check before it can
only compare addresses. When the station belongs to an existing entry, for
example one saved under an older address or a host name, that entry gets the
new keys and the address the setup used and is reloaded. No second entry is
created and no keys are lost.

A station set up as new gets a new station id from its agent. Whether the
station has an entry is therefore asked before the install too: a station
that proves an entry's identity with that entry's key keeps its id.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from typing import Any, cast

from homeassistant.config_entries import SOURCE_IGNORE, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow

from . import config_flow_agent
from .api_errors import C300XAgentApiError
from .capabilities import entry_device_ui_configured
from .config_flow_entry_update import async_ensure_entry_reload
from .config_flow_identity import (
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
from .device_profile import QT4_ONDISK, QT5_ONDISK, QT5_RCC, entry_known_model
from .device_ssh_login import SSH_UNREACHABLE
from .discovery import discovery_matches_entry
from .discovery_move import (
    EntryProofUnavailable,
    StationEntryProof,
    async_entry_proven_at,
    async_identity_proven,
    async_ipv4_addresses,
)
from .entry_config import entry_config_value
from .factory_login import login_model
from .reinstall_dashboard_touch import async_restore_touch
from .station_identity import STATION_UNREADABLE, WRONG_STATION, agent_station_id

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
    """Return the existing entry of the station that holds the keys of ``connection``.

    An entry under the station's identity is it. An entry under an address
    based identity (an older release) is it when its own address, resolved
    to IPv4, proves that identity with the keys just written, and so does the
    address of this setup, which the entry gets with what it keeps (a
    maintenance key the setup did not get). The proof request carries no
    key: an address that now belongs to another machine never gets one. A
    disabled older entry is left alone: the user switched it off, and the
    setup creates a working entry of its own.
    """

    if unique_id is None:
        return None
    entries = list(entries)
    for entry in entries:
        if discovery_matches_entry(unique_id, getattr(entry, "unique_id", None)):
            return entry
    # The new agent listens on the port of this setup.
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
    return True


async def async_hand_keys_to_entry(
    hass: Any,
    entry: Any,
    connection: dict[str, Any],
    *,
    unique_id: str | None,
    display_pending: bool,
    pages_owed: bool = False,
    install_verified: bool | None = None,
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
    data = {key: connection[key] for key in KEYS if connection.get(key)}
    data[CONF_AGENT_HOST] = connection[CONF_AGENT_HOST]
    data[CONF_AGENT_PORT] = int(connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT))
    if display_pending or pages_owed:
        # As a reauth reinstall: the core Repair runs the display step it owes.
        data[CONF_DISPLAY_FOLLOWUP_PENDING] = pages_owed or entry.data.get(CONF_DISPLAY_FOLLOWUP_PENDING, False)
    updates: dict[str, Any] = {
        "data": {**entry.data, **data},
        # An option of the same name would hide the new value.
        "options": {key: value for key, value in entry.options.items() if key not in data},
    }
    if takes_identity:
        updates["unique_id"] = unique_id
    had_listeners = bool(entry.update_listeners)
    changed = hass.config_entries.async_update_entry(entry, **updates)
    async_ensure_entry_reload(hass, entry, changed=bool(changed), had_listeners=had_listeners, force=True)
    if install_verified is not None:
        await async_restore_touch(hass, entry, connection[CONF_MAINTENANCE_TOKEN], install_verified=install_verified)
    return True


class StationEntrySteps:
    """Setup steps that keep one entry per station across an agent install."""

    # The station, port and keys of an install that failed after it wrote them.
    _setup_written_keys: tuple[str, int, str, str] | None = None
    # The existing entry that got those keys (and the setup's address) then.
    # It is the station this setup installs, not a duplicate: the retry runs.
    _setup_keys_entry: str | None = None
    # The entry at this setup's address whose station answers no agent (a
    # reflash removed it). The install is for that entry: it proves over SSH,
    # before any write, that the station is the entry's.
    _setup_reinstall_entry: str | None = None

    # The station at the setup's address proved, before the install, that an
    # entry saved under another address is its own.
    _setup_entry_proof: StationEntryProof | None = None
    _setup_require_missing_config: bool = False

    def _setup_reinstall_target(self: Any) -> Any | None:
        """The entry this setup installs the agent for, None for a new setup.

        When that entry was removed while the setup ran, the setup ends: it
        does not go on as a new setup, which would have to ask what the
        entry's setup once confirmed.
        """

        entry_id = self._setup_reinstall_entry
        if entry_id is None:
            return None
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            raise AbortFlow(REINSTALL_ENTRY_REMOVED)
        return entry

    def _setup_login_model(self: Any) -> str:
        """The model whose factory login an install tries: the agent's answer, else the reinstalled entry's.

        Empty when neither is known: the installer then tries both.
        """

        if model := login_model(self._setup_agent_info):
            return model
        entry_id = self._setup_reinstall_entry
        entry = None if entry_id is None else self.hass.config_entries.async_get_entry(entry_id)
        return (entry_known_model(entry) or "") if entry is not None else ""

    def _setup_install_scope(self: Any) -> dict[str, Any]:
        """The station an install must reach: the reinstalled entry's, else any.

        The entry's station was accepted at the entry's setup, a Classe 100X
        with its experimental support confirmed: an install proven to reach
        that station needs no second confirmation. A new setup confirms it
        itself, and its station gets a new station id unless it proved to be
        an entry's (_async_find_entry_of_setup_station).
        """

        entry = self._setup_reinstall_target()
        if entry is not None:
            return {"station_id": str(entry.unique_id or ""), "require_station": True, "c100x_confirmed": True}
        proof = self._setup_entry_proof
        scope: dict[str, Any] = {
            "c100x_confirmed": self._c100x_confirmed,
            "new_station_id": proof is None,
            "require_missing_config": self._setup_require_missing_config,
        }
        if proof is not None:
            self._setup_proven_target()
            scope.update(station_id=proof.unique_id, proven_api_token=proof.saved[CONF_AGENT_TOKEN])
        return scope

    def _setup_proven_target(self: Any) -> Any | None:
        """Do not install for, or hand the new keys to, a replacement entry."""

        proof = self._setup_entry_proof
        if proof is not None and (not proof.is_current(self.hass) or proof.endpoint != self._setup_install_endpoint()):
            raise AbortFlow(REINSTALL_ENTRY_REMOVED)
        return proof.entry if proof is not None else None

    async def _async_find_entry_of_setup_station(self: Any) -> None:
        """Note, before an install, whether the station at the setup's address has an entry.

        An entry saved under another address is the station's when the
        station proves that entry's identity with the entry's own access key
        (discovery_move). The install then keeps the station id that entry is
        named after, and the entry gets the new keys once the agent runs.
        A complete reply signed by a different key is not a match. If no
        usable reply arrives, only a station without an existing agent
        configuration may be installed.
        """

        self._setup_entry_proof = None
        self._setup_require_missing_config = False
        if self._setup_reinstall_entry is not None:
            # The install is for the entry at this address already.
            return
        host, port = self._setup_install_endpoint()
        entries = self._async_current_entries()
        if not entries:
            return
        addresses = await async_ipv4_addresses(host)
        self._setup_require_missing_config = not addresses
        for address in addresses:
            try:
                match = await async_entry_proven_at(self.hass, entries, address, port)
            except EntryProofUnavailable:
                self._setup_require_missing_config = True
                continue
            if match is not None:
                # The agent can only persist a canonical MAC-based station ID.
                if agent_station_id(match.unique_id) is None:
                    self._setup_require_missing_config = True
                    continue
                # The proof names this address, not every host behind a DNS name.
                self._setup_connection[CONF_AGENT_HOST] = address
                self._setup_entry_proof = match
                self._setup_require_missing_config = False
                return

    def _setup_reinstall_refused(self: Any, err: Exception) -> ConfigFlowResult | None:
        """End the setup when the install for the entry stopped before any write."""

        entry = self._setup_reinstall_target()
        reason = REINSTALL_REFUSALS.get(getattr(err, "reason", ""))
        if entry is None or reason is None:
            return None
        return cast(ConfigFlowResult, self.async_abort(
            reason=reason, description_placeholders={"name": str(getattr(entry, "title", "") or "")},
        ))

    async def _async_hand_keys_to_reinstalled_entry(
        self: Any, api_token: str, maintenance_token: str, *, display_pending: bool, display_kind: str = "",
        install_verified: bool = True,
    ) -> ConfigFlowResult | None:
        """Give the entry the keys its station now holds and end the setup.

        The install proved the station is the entry's before it wrote, so no
        read of the new agent decides this.

        The install ran the core display step only. A reflash took the
        Classe 300X display pages with the agent, and pages still there are
        those of the earlier agent: with the entry's Display patch on, the
        entry records the display follow-up, and the core Repair brings the
        pages of this agent back. The Classe 100X activates its pages
        separately: its end of the setup tells the user how.
        """

        entry = self._setup_reinstall_target()
        if entry is None:
            entry = self._setup_proven_target()
            # A successful install at a proven new address still verifies the
            # restarted agent. On a partial write we already know whose keys they are.
            if entry is None or install_verified:
                return None
        connection = {**self._setup_connection, CONF_AGENT_TOKEN: api_token, CONF_MAINTENANCE_TOKEN: maintenance_token}
        await async_hand_keys_to_entry(
            self.hass, entry, connection, unique_id=None, display_pending=display_pending,
            pages_owed=display_kind in (QT4_ONDISK, QT5_RCC) and entry_device_ui_configured(entry) is True,
            install_verified=install_verified,
        )
        self._setup_keys_entry = entry.entry_id
        return cast(ConfigFlowResult, self.async_abort(
            reason=ENTRY_UPDATED_C100X if display_kind == QT5_ONDISK else ENTRY_UPDATED,
            description_placeholders={"name": str(getattr(entry, "title", "") or "")},
        ))

    def _setup_install_endpoint(self: Any) -> tuple[str, int]:
        connection = self._setup_connection
        return str(connection[CONF_AGENT_HOST]), int(connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT))

    def _setup_install_keys(self: Any) -> tuple[str, str]:
        """The keys an install writes: those a failed install left on this station, else new ones.

        A retry then replaces no keys, and nothing the station holds is lost.
        """

        kept = self._setup_written_keys
        if kept is not None and kept[:2] == self._setup_install_endpoint():
            return kept[2], kept[3]
        return secrets.token_urlsafe(32), secrets.token_urlsafe(32)

    async def _async_keep_written_keys(self: Any, err: Exception, api_token: str, maintenance_token: str) -> None:
        """Keep the keys a failed install left on the station; the failure is still shown.

        The setup uses them again on its retry. An existing entry of the
        station gets them at once.
        """

        if not getattr(err, "keys_written", False):
            return
        self._setup_written_keys = (*self._setup_install_endpoint(), api_token, maintenance_token)
        if self._setup_entry_proof is not None or self._setup_reinstall_target() is not None:
            # Written after the station was proven to be the entry's.
            await self._async_hand_keys_to_reinstalled_entry(
                api_token, maintenance_token, display_pending=False, install_verified=False,
            )
            return
        connection = {**self._setup_connection, CONF_AGENT_TOKEN: api_token, CONF_MAINTENANCE_TOKEN: maintenance_token}
        try:
            setup = await config_flow_agent.async_agent_setup_data(self.hass, connection, api_token=api_token)
        except C300XAgentApiError:
            return
        unique_id = stable_unique_id_from_setup_data(setup)
        if unique_id is None:
            return
        entry = await async_station_entry(self.hass, self._async_current_entries(), unique_id, connection)
        if entry is not None and await async_hand_keys_to_entry(
            self.hass, entry, connection, unique_id=unique_id, display_pending=False, install_verified=False,
        ):
            self._setup_keys_entry = entry.entry_id

    async def _async_hand_keys_to_station_entry(
        self: Any, install_result: object | None = None,
    ) -> ConfigFlowResult | None:
        """End the setup at the existing entry of this station, which gets the keys.

        After an install every entry of the station counts. With keys typed
        in, only an older entry under an address does: the setup creates no
        second entry for its station. An entry under the station's identity
        ends such a setup as already configured, unchanged.
        """

        typed = install_result is None
        unique_id = self._setup_unique_id
        if unique_id is None:
            return None
        entry = None if typed else self._setup_proven_target()
        if entry is None:
            entries = self._async_current_entries()
            if typed and any(discovery_matches_entry(unique_id, getattr(e, "unique_id", None)) for e in entries):
                return None
            entry = await async_station_entry(self.hass, entries, unique_id, self._setup_connection)
        if entry is None or not await async_hand_keys_to_entry(
            self.hass, entry, self._setup_connection, unique_id=unique_id,
            display_pending=bool(getattr(install_result, "display_pending", False)),
            install_verified=None if typed else True,
        ):
            return None
        return cast(ConfigFlowResult, self.async_abort(
            reason=KEYS_ENTRY_UPDATED if typed else ENTRY_UPDATED,
            description_placeholders={"name": str(getattr(entry, "title", "") or "")},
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

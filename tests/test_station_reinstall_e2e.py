"""The station keeps its agent; Home Assistant or the integration is set up again.

End to end on every station profile (C300X 1.7.19 and 2.0.2 with the Qt 4
display, 3.0.6 with the Qt 5 overlay, C100X 1.5.8 with its confirmation): the
real flows, the real installer and HA's own duplicate checks, against a
station reached over stand-in HTTP and SSH transports (station_e2e).

Each case checks the entries HA ends with, what the station received and
that no key went to an address that did not prove it is the station.
"""

from __future__ import annotations

import asyncio
import secrets
import socket
from typing import Any

import pytest
import station_e2e
import station_flow_harness
from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.data_entry_flow import AbortFlow, section
from homeassistant.helpers import translation
from station_e2e import (
    AGENT_DIR,
    FIRMWARES,
    PAGES,
    PATCHED_PAGES,
    Account,
    Network,
    Station,
)

from custom_components.bticino_c300x import config_flow
from custom_components.bticino_c300x.config_flow import BticinoC300XConfigFlow
from custom_components.bticino_c300x.config_flow_c100x import CONF_C100X_EXPERIMENTAL
from custom_components.bticino_c300x.config_flow_station_entry import (
    async_hand_keys_to_entry,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_BOOTSTRAP_INSTALL_AGENT,
    CONF_BOOTSTRAP_SSH_KEY,
    CONF_BOOTSTRAP_SSH_PASSWORD,
    CONF_BOOTSTRAP_SSH_USERNAME,
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_MAINTENANCE_TOKEN,
    CONF_REINSTALL_AGENT,
    DOMAIN,
)
from custom_components.bticino_c300x.factory_login import factory_ssh_login

IP = "192.0.2.10"
# Forwards to the station; the station proves its own address, not this one.
RELAY = "192.0.2.50"
PORT = 8091
DEVICE = "c300x-0003504a1b2c"
UNIQUE_ID = "c300x0003504a1b2c"
KEYS = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))
SSH_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----"
LOGINS = ["factory", "typed_password", "typed_key", "not_root"]


@pytest.fixture
def network(monkeypatch, tmp_path) -> Network:
    async def translations(hass, language, category, integrations):
        assert (language, category, integrations) == ("en", "selector", {DOMAIN})
        return {}

    monkeypatch.setattr(translation, "async_get_translations", translations)
    return Network(monkeypatch, station_e2e.bundle(tmp_path / "package"))


def _station(network: Network, tmp_path, firmware: str, *names: str, login: str = "factory",
             ip: str = IP, device_id: str = DEVICE, keys: tuple[str, str] = KEYS, wifi: str = "",
             legacy_identity: bool = False) -> Station:
    """A station with a running agent whose keys HA may or may not have."""

    station = network.add(
        Station.with_agent(tmp_path, firmware, ip=ip, device_id=device_id, keys=keys, wifi=wifi,
                           legacy_identity=legacy_identity), *names,
    )
    if login != "factory":
        # Rooted with a login of its own: the factory login is refused.
        station.accounts = {"root": Account("rooted-pw", keys=(SSH_KEY.strip(),))}
        station.accounts["bticino2"] = Account("second-pw", uid=1000)
    return station


def _typed_login(login: str) -> dict[str, Any]:
    return {
        "typed_password": {CONF_BOOTSTRAP_SSH_USERNAME: "root", CONF_BOOTSTRAP_SSH_PASSWORD: "rooted-pw"},
        "typed_key": {CONF_BOOTSTRAP_SSH_USERNAME: "root", CONF_BOOTSTRAP_SSH_KEY: SSH_KEY},
        "not_root": {CONF_BOOTSTRAP_SSH_USERNAME: "bticino2", CONF_BOOTSTRAP_SSH_PASSWORD: "second-pw"},
    }[login]


class HA:
    """Home Assistant's entries and flow manager, as far as the flows reach them."""

    def __init__(self, entries: list[Any] | None = None) -> None:
        self.hass = station_flow_harness.hass(entries)
        self.registry = self.hass.config_entries
        # What the station's files were when a step asked before any write.
        self.before_confirmation: list[dict[str, Any]] = []
        # How often the setup asked for the Classe 100X confirmation.
        self.c100x_asked = 0
        self.station: Station | None = None

    @property
    def entries(self) -> list[Any]:
        return self.registry.entries

    def flow(self, *, source: str = "user", entry_id: str | None = None) -> BticinoC300XConfigFlow:
        return station_flow_harness.attach(BticinoC300XConfigFlow(), self.hass, source=source, entry_id=entry_id)

    async def step(self, flow: Any, step_id: str, user_input: dict[str, Any] | None = None) -> dict[str, Any]:
        """One step, as the flow manager runs it: an AbortFlow ends the flow."""

        try:
            result = await getattr(flow, f"async_step_{step_id}")(user_input)
        except AbortFlow as err:
            return {"type": "abort", "reason": err.reason}
        if result["type"] == "create_entry":
            self._create(flow, result)
        return result

    def _create(self, flow: Any, result: dict[str, Any]) -> None:
        unique_id = flow.context.get("unique_id")
        holder = self.registry.async_entry_for_domain_unique_id(DOMAIN, unique_id)
        # HA keeps one entry per unique id: an ignored one is replaced, for any
        # other the flow must have aborted before.
        assert holder is None or holder.source == SOURCE_IGNORE
        if holder is not None:
            self.entries.remove(holder)
        self.entries.append(station_flow_harness.entry(
            f"entry-{len(self.entries) + 1}", unique_id, result["data"],
            title=result["title"], options=result["options"],
        ))

    async def wizard(self, flow: Any, result: dict[str, Any]) -> dict[str, Any]:
        """Answer the setup's feature steps with their defaults and confirm a Classe 100X."""

        while result["type"] == "form":
            step_id = result["step_id"]
            if step_id == "c100x_experimental":
                self.c100x_asked += 1
                if self.station is not None:
                    self.before_confirmation.append(self.station.files())
                user_input: dict[str, Any] = {CONF_C100X_EXPERIMENTAL: True}
            elif step_id.startswith("user_"):
                # As the frontend: each section is sent, with its own defaults.
                schema = result["data_schema"]
                user_input = schema({
                    str(key): {} for key, value in schema.schema.items() if isinstance(value, section)
                })
            else:
                return result
            result = await self.step(flow, step_id, user_input)
        return result

    async def setup(self, host: str = IP, *, keys: tuple[str, str] | None = None) -> tuple[Any, dict[str, Any]]:
        """Add the integration; with ``keys`` typed in, else with the reinstall ticked."""

        flow = self.flow()
        result = await self.step(flow, "user", {"name": "Door", CONF_AGENT_HOST: host, CONF_AGENT_PORT: PORT})
        if result["type"] != "form":
            return flow, result
        assert result["step_id"] == "agent_auth"
        # The agent asks for a key: the reinstall is offered.
        assert CONF_REINSTALL_AGENT in result["data_schema"].schema
        answer = {CONF_REINSTALL_AGENT: True} if keys is None else {
            CONF_AGENT_TOKEN: keys[0], CONF_MAINTENANCE_TOKEN: keys[1],
        }
        return flow, await self.wizard(flow, await self.step(flow, "agent_auth", answer))

    async def reauth(self, entry: Any) -> tuple[Any, dict[str, Any]]:
        flow = self.flow(source="reauth", entry_id=entry.entry_id)
        result = await self.step(flow, "reauth", dict(entry.data))
        assert result["step_id"] == "reauth_confirm"
        return flow, await self.step(flow, "reauth_confirm", {CONF_REINSTALL_AGENT: True})


def _saved_entry(unique_id: str, host: str, *, title: str = "Door") -> Any:
    """An entry whose keys no longer match the station's (they were lost)."""

    return station_flow_harness.entry(f"entry-{host}", unique_id, {
        CONF_AGENT_HOST: host, CONF_AGENT_PORT: PORT, CONF_AGENT_TOKEN: "lost-" + "a" * 40,
        CONF_MAINTENANCE_TOKEN: "lost-" + "m" * 40, "shared_secret": "kept",
    }, title=title, options={CONF_AGENT_TOKEN: "lost-shadow"})


def _assert_entry_holds_the_station_keys(entry: Any, station: Station, host: str = IP) -> None:
    keys = station.held_keys()
    assert entry.unique_id == UNIQUE_ID
    assert (entry.data[CONF_AGENT_HOST], entry.data[CONF_AGENT_PORT]) == (host, PORT)
    assert (entry.data[CONF_AGENT_TOKEN], entry.data[CONF_MAINTENANCE_TOKEN]) == keys
    # No option hides the stored keys.
    assert CONF_AGENT_TOKEN not in entry.options and CONF_MAINTENANCE_TOKEN not in entry.options
    # The running agent signs in with exactly these keys.
    loaded = station.loaded()
    assert loaded is not None
    assert (loaded["api"]["token"], loaded["maintenance"]["adminToken"]) == keys


def _assert_keys_only_to(network: Network, *hosts: str) -> None:
    """Every request that carried a key went to one of ``hosts``."""

    assert {item.host for item in network.requests if item.token or item.maintenance} <= set(hosts)
    # A proof request carries the nonce only.
    assert all(not (item.token or item.maintenance) for item in network.requests
               if item.path == "/api/v1/identity/proof")


def _assert_reinstalled(station: Station, *, old_keys: tuple[str, str] = KEYS) -> None:
    """New keys written by the stopped agent's replacement; the display pages kept."""

    assert station.held_keys() != old_keys and old_keys[0] not in station.held_keys()
    init = station.log("init")
    # The old agent was stopped by the bundled init script before its keys
    # were replaced, and the new one started.
    assert init[init.index("stop"):] == ["stop", "restart", "status"]
    # What the station set up itself stays.
    assert station.config()["mqtt"] == {"enabled": True, "host": "broker.lan"}
    _assert_display_kept(station)


def _assert_display_kept(station: Station) -> None:
    # No display re-patch: only the core step runs, on a C300X; the C100X has none.
    expected = [] if station.profile["kind"] == "qt5_ondisk" else ["core-apply"]
    assert set(station.log("display")) <= set(expected)
    assert station.path(PAGES).read_bytes() == PATCHED_PAGES


def _nothing_written(station: Station, files: dict[str, Any], *, keys: tuple[str, str] = KEYS) -> None:
    assert station.files() == files
    assert station.held_keys() == keys and station.loaded() is not None
    assert station.log("init") == ["start"] and station.log("display") == []


def _check_confirmation(ha: HA, station: Station, files: dict[str, Any]) -> None:
    """A Classe 100X is confirmed before anything is written; a Classe 300X is not asked."""

    if station.profile["model"] == "C100X":
        assert ha.before_confirmation and all(seen == files for seen in ha.before_confirmation)
    else:
        assert ha.before_confirmation == []


# 1. Fresh HA, the user has the keys: no SSH at all.


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_fresh_ha_with_the_keys_creates_the_entry_without_ssh(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware)
    files = station.files()
    ha = HA()
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS))
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 1
    _assert_entry_holds_the_station_keys(ha.entries[0], station)
    assert network.ssh_hosts == [] and station.commands == [] and station.logins == []
    _nothing_written(station, files)
    _check_confirmation(ha, station, files)
    _assert_keys_only_to(network, IP)


# 2. Fresh HA, the keys are lost: the reinstall writes new ones.


async def _setup_with_reinstall(ha: HA, login: str) -> dict[str, Any]:
    flow, result = await ha.setup()
    if login != "factory":
        assert result["step_id"] == "bootstrap_install"
        assert result["errors"] == {"base": "ssh_login_refused"}
        result = await ha.wizard(flow, await ha.step(flow, "bootstrap_install", _typed_login(login)))
    return result


@pytest.mark.parametrize("login", LOGINS)
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_fresh_ha_without_the_keys_reinstalls_and_creates_the_entry(network, tmp_path, firmware, login):
    station = _station(network, tmp_path, firmware, login=login)
    files = station.files()
    ha = HA()
    ha.station = station
    result = asyncio.run(_setup_with_reinstall(ha, login))
    if login == "not_root":
        assert result["step_id"] == "bootstrap_install"
        assert result["errors"] == {"base": "ssh_user_not_root"}
        assert ha.entries == []
        _nothing_written(station, files)
        # The login read its user id and nothing else.
        assert [command for command in station.commands if command != "id -u"] == []
        _assert_keys_only_to(network, IP)
        return
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 1
    entry = ha.entries[0]
    _assert_entry_holds_the_station_keys(entry, station)
    _assert_reinstalled(station)
    # The install ran its steps; no display step is owed.
    assert CONF_DISPLAY_FOLLOWUP_PENDING not in entry.data
    _check_confirmation(ha, station, files)
    _assert_keys_only_to(network, IP)
    method = {"typed_key": "key"}.get(login, "password")
    assert station.logins[-1] == ({"factory": factory_ssh_login(station.profile["model"])[0]}.get(login, "root"),
                                  method, True)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_fresh_ha_without_the_keys_reinstalls_a_station_added_by_its_name(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware, "door.local")
    ha = HA()
    ha.station = station
    _flow, result = asyncio.run(ha.setup("door.local"))
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 1
    _assert_entry_holds_the_station_keys(ha.entries[0], station, "door.local")
    _assert_reinstalled(station)
    assert set(network.ssh_hosts) == {"door.local"}
    _assert_keys_only_to(network, "door.local")


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_adding_a_station_whose_entry_has_its_address_stops_before_any_install(network, tmp_path, firmware):
    """The entry is there: its keys come back through its reauth, not a second setup."""

    station = _station(network, tmp_path, firmware)
    files = station.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    before = (dict(entry.data), dict(entry.options))
    ha = HA([entry])
    _flow, result = asyncio.run(ha.setup())
    assert (result["type"], result["reason"]) == ("abort", "already_configured")
    assert ha.entries == [entry] and (entry.data, entry.options) == before
    # Only the agent probe, without a key, asked whether the agent answers.
    assert network.ssh_hosts == [] and len(network.requests) == 1
    _assert_keys_only_to(network)
    _nothing_written(station, files)


# What a reflash leaves: no agent, no configuration, no startup script, and
# the stock firewall hook, which drops every port the vendor does not open.
STOCK_FIREWALL_HOOK = "#!/bin/sh\n# Firmware rules\niptables -P INPUT DROP\n"


def _reflash(station: Station) -> None:
    station.run_init("stop")
    for name in (f"{AGENT_DIR}/config.json", "/etc/rc5.d/S40c300x-native-agent", "/etc/init.d/c300x-native-agent"):
        station.path(name).unlink()
    station.write("/etc/network/if-pre-up.d/iptables", STOCK_FIREWALL_HOOK, mode=0o755)


@pytest.fixture
def installs(monkeypatch) -> list[Any]:
    """The requests the setup hands the real installer."""

    requests: list[Any] = []
    install = config_flow.async_install_device_agent

    async def recorded(request: Any, **kwargs: Any) -> Any:
        requests.append(request)
        return await install(request, **kwargs)

    monkeypatch.setattr(config_flow, "async_install_device_agent", recorded)
    return requests


async def _readd_with_install(ha: HA, *, before_install: Any = None) -> tuple[Any, dict[str, Any]]:
    flow = ha.flow()
    result = await ha.step(flow, "user", {"name": "Door", CONF_AGENT_HOST: IP, CONF_AGENT_PORT: PORT})
    assert result["step_id"] == "agent_missing_entry"
    if before_install is not None:
        await before_install()
    return flow, await ha.wizard(flow, await ha.step(flow, "agent_missing_entry", {CONF_BOOTSTRAP_INSTALL_AGENT: True}))


def _assert_installed_for_the_entry(ha: HA, flow: Any, installs: list[Any]) -> None:
    """The install was scoped to the entry's station; no Classe 100X question on this path.

    The entry's setup confirmed its station: the confirmation reaches the
    installer through the install scope alone, never as the flow's own answer.
    """

    assert ha.c100x_asked == 0
    assert flow._c100x_confirmed is False
    assert installs and all(
        (request.station_id, request.require_station, request.c100x_confirmed, request.new_station_id)
        == (UNIQUE_ID, True, True, False)
        for request in installs
    )


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reflashed_station_at_the_address_of_its_entry_gets_the_agent_for_that_entry(
    network, tmp_path, firmware, installs,
):
    """A reflash removed the agent: adding the integration again installs it, the entry takes over.

    This is the way back the Repairs issue for a call routing another tool
    replaced names. The agent port times out behind the stock firewall; the
    install proves over SSH that the station is the entry's before it writes.
    """

    station = _station(network, tmp_path, firmware)
    _reflash(station)
    entry = _saved_entry(UNIQUE_ID, IP)
    # The Display patch is on: the reflash took the C300X pages.
    entry.options[CONF_DEVICE_UI_ENABLED] = True
    ha = HA([entry])
    ha.station = station

    flow, result = asyncio.run(_readd_with_install(ha))
    c100x = station.profile["kind"] == "qt5_ondisk"
    # The C100X end of the setup says how its pages come back (Activate display pages).
    reason = "reinstall_entry_updated_c100x" if c100x else "reinstall_entry_updated"
    assert (result["type"], result["reason"]) == ("abort", reason)
    _assert_installed_for_the_entry(ha, flow, installs)
    assert ha.entries == [entry]
    # The install ran the core step only; the core Repair owes the pages on a
    # C300X. The C100X activates its pages separately.
    owed = None if c100x else True
    assert entry.data.get(CONF_DISPLAY_FOLLOWUP_PENDING) is owed
    assert entry.options[CONF_DEVICE_UI_ENABLED] is True
    _assert_entry_holds_the_station_keys(entry, station)
    assert entry.data["shared_secret"] == "kept"
    assert ha.registry.reloaded == [entry.entry_id]
    _assert_keys_only_to(network, IP)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_another_reflashed_station_at_the_address_of_an_entry_gets_nothing(network, tmp_path, firmware, installs):
    station = _station(network, tmp_path, firmware, device_id="c300x-0003504affff")
    _reflash(station)
    files = station.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    ha = HA([entry])

    flow, result = asyncio.run(_readd_with_install(ha))
    assert (result["type"], result["reason"]) == ("abort", "address_of_another_station")
    _assert_installed_for_the_entry(ha, flow, installs)
    assert ha.entries == [entry] and (entry.data, entry.options, entry.unique_id) == before
    assert station.files() == files and station.loaded() is None
    _assert_keys_only_to(network)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reflashed_station_without_ssh_ends_with_the_reason(network, tmp_path, firmware, installs):
    station = _station(network, tmp_path, firmware)
    _reflash(station)
    station.ssh_down = True
    files = station.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    ha = HA([entry])

    flow, result = asyncio.run(_readd_with_install(ha))
    assert (result["type"], result["reason"]) == ("abort", "reinstall_ssh_unreachable")
    _assert_installed_for_the_entry(ha, flow, installs)
    assert ha.entries == [entry] and (entry.data, entry.options, entry.unique_id) == before
    assert station.files() == files


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reflashed_station_that_cannot_be_identified_gets_nothing(network, tmp_path, firmware, installs):
    """No MAC address can be read: the station is not proven to be the entry's, so nothing is written.

    A new setup would go ahead here (nothing proves another station); the
    install for the entry requires the proof.
    """

    station = _station(network, tmp_path, firmware)
    _reflash(station)
    for interface in ("eth0", "wlan0"):
        station.path(f"/sys/class/net/{interface}/address").unlink()
    files = station.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    ha = HA([entry])
    ha.station = station

    flow, result = asyncio.run(_readd_with_install(ha))
    assert (result["type"], result["reason"]) == ("abort", "reinstall_station_unreadable")
    _assert_installed_for_the_entry(ha, flow, installs)
    assert ha.entries == [entry] and (entry.data, entry.options, entry.unique_id) == before
    assert station.files() == files and station.loaded() is None
    assert station.log("init") == ["start", "stop"] and station.log("display") == []
    _assert_keys_only_to(network)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reinstall_whose_entry_was_removed_meanwhile_installs_nothing(network, tmp_path, firmware, installs):
    """The entry went away while its install form was open: no new setup, no confirmation taken over."""

    station = _station(network, tmp_path, firmware)
    _reflash(station)
    files = station.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    ha = HA([entry])
    ha.station = station

    async def remove_the_entry() -> None:
        await ha.registry.async_remove(entry.entry_id)

    flow, result = asyncio.run(_readd_with_install(ha, before_install=remove_the_entry))
    assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_removed")
    assert installs == [] and ha.c100x_asked == 0 and flow._c100x_confirmed is False
    assert ha.entries == [] and network.ssh_hosts == [] and station.logins == []
    assert station.files() == files and station.loaded() is None


# 3. HA still has the entry, the keys are lost: reauth reinstalls them.


@pytest.mark.parametrize("login", LOGINS)
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_reauth_reinstall_gives_the_same_entry_the_new_keys(network, tmp_path, firmware, login):
    station = _station(network, tmp_path, firmware, login=login)
    files = station.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    ha = HA([entry])

    async def run() -> dict[str, Any]:
        flow, result = await ha.reauth(entry)
        if login != "factory":
            assert result["step_id"] == "reauth_reinstall"
            assert result["errors"] == {"base": "ssh_login_refused"}
            result = await ha.step(flow, "reauth_reinstall", _typed_login(login))
        return result

    result = asyncio.run(run())
    assert ha.entries == [entry]
    if login == "not_root":
        assert result["errors"] == {"base": "ssh_user_not_root"}
        assert entry.data[CONF_AGENT_TOKEN].startswith("lost-") and ha.registry.reloaded == []
        _nothing_written(station, files)
        return
    assert (result["type"], result["reason"]) == ("abort", "reauth_successful")
    _assert_entry_holds_the_station_keys(entry, station)
    assert entry.data["shared_secret"] == "kept"
    assert ha.registry.reloaded == [entry.entry_id]
    _assert_reinstalled(station)
    assert CONF_DISPLAY_FOLLOWUP_PENDING not in entry.data
    _assert_keys_only_to(network, IP)


# 4. The integration is added again while an entry of an older release
#    (an address-based unique id) still points at the station.


@pytest.mark.parametrize("keys_known", [False, True])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_legacy_entry_of_the_station_is_proven_and_gets_the_keys(network, tmp_path, firmware, keys_known):
    station = _station(network, tmp_path, firmware, "door.local")
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    ha = HA([legacy])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS if keys_known else None))
    reason = "station_entry_updated" if keys_known else "reinstall_entry_updated"
    assert (result["type"], result["reason"]) == ("abort", reason)
    assert result["description_placeholders"]["name"] == "Door"
    assert ha.entries == [legacy]
    _assert_entry_holds_the_station_keys(legacy, station)
    assert legacy.data["shared_secret"] == "kept"
    assert ha.registry.reloaded == [legacy.entry_id]
    if keys_known:
        # The typed keys work: nothing on the station changes.
        assert station.held_keys() == KEYS and network.ssh_hosts == []
        _nothing_written(station, files)
    else:
        _assert_reinstalled(station)
    # The saved name was resolved to the station's IPv4 address, which proved
    # the identity; no request ever went to the name, none with a key to it.
    # The setup's address proved it first.
    proofs = [item for item in network.requests if item.path == "/api/v1/identity/proof"]
    assert [(item.host, item.port) for item in proofs] == [(IP, PORT), (IP, PORT)]
    assert [item for item in network.requests if item.host == "door.local"] == []
    _assert_keys_only_to(network, IP)
    # A Classe 100X was confirmed before anything was written; a Classe 300X was not asked.
    _check_confirmation(ha, station, files)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_legacy_entry_proven_with_the_access_key_alone_keeps_its_maintenance_key(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware, "door.local")
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    kept = legacy.data[CONF_MAINTENANCE_TOKEN]
    ha = HA([legacy])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=(KEYS[0], "")))
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert ha.entries == [legacy] and legacy.unique_id == UNIQUE_ID
    assert (legacy.data[CONF_AGENT_HOST], legacy.data[CONF_AGENT_TOKEN]) == (IP, KEYS[0])
    assert legacy.data[CONF_MAINTENANCE_TOKEN] == kept
    assert network.ssh_hosts == [] and station.held_keys() == KEYS
    _assert_keys_only_to(network, IP)


@pytest.mark.parametrize("keys_known", [False, True])
@pytest.mark.parametrize("other", ["nothing", "another_station", "ipv6", "unknown_name"])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_an_unproven_legacy_entry_is_left_alone_and_a_new_entry_created(network, tmp_path, firmware, other,
                                                                        keys_known):
    station = _station(network, tmp_path, firmware)
    host = {"ipv6": "fd00::5", "unknown_name": "gone.local"}.get(other, "door-old.local")
    network.names["door-old.local"] = "192.0.2.99"
    if other == "another_station":
        _station(network, tmp_path, "2.0.2", ip="192.0.2.99", device_id="c300x-0003504affff")
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:{host}:{PORT}", host, title="Other")
    before = (dict(legacy.data), dict(legacy.options), legacy.unique_id)
    ha = HA([legacy])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS if keys_known else None))
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 2 and ha.entries[0] is legacy
    assert (legacy.data, legacy.options, legacy.unique_id) == before
    _assert_entry_holds_the_station_keys(ha.entries[1], station)
    if keys_known:
        assert station.held_keys() == KEYS and network.ssh_hosts == []
    else:
        _assert_reinstalled(station)
    assert ha.registry.reloaded == []
    # Only the nonce went to the other address.
    _assert_keys_only_to(network, IP)
    proofs = [(item.host, item.port) for item in network.requests if item.path == "/api/v1/identity/proof"]
    # The setup's address proved the station first; an address without IPv4 asks nothing.
    assert proofs == ([(IP, PORT), ("192.0.2.99", PORT)] if host == "door-old.local" else [])
    # A Classe 100X was confirmed before anything was written; a Classe 300X was not asked.
    _check_confirmation(ha, station, files)


@pytest.mark.parametrize("how", ["keys_known", "reinstall", "reinstall_restart_fails"])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_an_ignored_discovery_of_the_station_gives_way_to_its_legacy_entry(network, tmp_path, firmware, how):
    """The dismissed announcement holds the station's identity; the proven entry takes it over."""

    station = _station(network, tmp_path, firmware, "door.local")
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    ignored = station_flow_harness.entry("entry-ignored", UNIQUE_ID, {}, title="Ignored", source=SOURCE_IGNORE)
    ha = HA([legacy, ignored])
    ha.station = station
    if how == "reinstall_restart_fails":
        station.fail_next("restart")

    async def run() -> dict[str, Any]:
        flow, result = await ha.setup(keys=KEYS if how == "keys_known" else None)
        if how == "reinstall_restart_fails":
            assert result["errors"] == {"base": "device_install_failed"}
            # The entry got the keys the station holds at once, and the identity.
            assert ha.entries == [legacy] and legacy.unique_id == UNIQUE_ID
            result = await ha.wizard(flow, await ha.step(flow, "bootstrap_install", {}))
        return result

    result = asyncio.run(run())
    reason = "station_entry_updated" if how == "keys_known" else "reinstall_entry_updated"
    assert (result["type"], result["reason"]) == ("abort", reason)
    assert ha.entries == [legacy] and ha.registry.removed == ["entry-ignored"]
    _assert_entry_holds_the_station_keys(legacy, station)
    _assert_keys_only_to(network, IP)
    # A Classe 100X was confirmed before anything was written; a Classe 300X was not asked.
    _check_confirmation(ha, station, files)


def test_an_entry_holding_the_station_identity_keeps_it_and_the_older_entry_stays():
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    holder = _saved_entry(UNIQUE_ID, "192.0.2.77", title="Holder")
    ha = HA([legacy, holder])
    before = [(dict(item.data), dict(item.options), item.unique_id) for item in ha.entries]
    connection = {CONF_AGENT_HOST: IP, CONF_AGENT_PORT: PORT, CONF_AGENT_TOKEN: KEYS[0], CONF_MAINTENANCE_TOKEN: KEYS[1]}
    handed = asyncio.run(async_hand_keys_to_entry(
        ha.hass, legacy, connection, unique_id=UNIQUE_ID, display_pending=False,
    ))
    assert handed is False
    assert [(dict(item.data), dict(item.options), item.unique_id) for item in ha.entries] == before
    assert ha.registry.removed == [] and ha.registry.reloaded == []


@pytest.mark.parametrize("keys_known", [False, True])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_disabled_legacy_entry_of_the_station_is_left_alone(network, tmp_path, firmware, keys_known):
    """The user switched it off: the setup creates a working entry of its own, as before."""

    station = _station(network, tmp_path, firmware, "door.local")
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    legacy.disabled_by = "user"
    before = (dict(legacy.data), dict(legacy.options), legacy.unique_id)
    ha = HA([legacy])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS if keys_known else None))
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 2 and ha.entries[0] is legacy
    assert (legacy.data, legacy.options, legacy.unique_id) == before
    _assert_entry_holds_the_station_keys(ha.entries[1], station)
    assert ha.registry.reloaded == []
    # The switched-off entry was not even asked about.
    assert [item for item in network.requests if item.path == "/api/v1/identity/proof"] == []
    _assert_keys_only_to(network, IP)
    # A Classe 100X was confirmed before anything was written; a Classe 300X was not asked.
    _check_confirmation(ha, station, files)


@pytest.mark.parametrize("keys", ["both", "access_only", "lost"])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_legacy_entry_is_not_handed_to_a_setup_address_that_does_not_prove_the_station(
    network, tmp_path, firmware, keys,
):
    """A relay in front of the station: the older entry's keys never move to its address."""

    station = _station(network, tmp_path, firmware, "door.local")
    network.relay(RELAY, station)
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    before = (dict(legacy.data), dict(legacy.options), legacy.unique_id)
    ha = HA([legacy])
    ha.station = station
    typed = {"both": KEYS, "access_only": (KEYS[0], ""), "lost": None}[keys]
    _flow, result = asyncio.run(ha.setup(RELAY, keys=typed))
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 2 and ha.entries[0] is legacy
    assert (legacy.data, legacy.options, legacy.unique_id) == before
    assert ha.registry.reloaded == []
    # The relay's address was asked first and gave no proof: the older entry was not asked.
    proofs = [(item.host, item.port) for item in network.requests if item.path == "/api/v1/identity/proof"]
    assert proofs == [(RELAY, PORT)]
    assert [item for item in network.requests if item.host == "door.local"] == []
    _assert_keys_only_to(network, RELAY)
    # A Classe 100X was confirmed before anything was written; a Classe 300X was not asked.
    _check_confirmation(ha, station, files)


# 5. A failure after the new keys were written: HA keeps them, the agent
#    runs again, the retry ends on the same entry.


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_setup_whose_restart_failed_keeps_the_keys_and_its_retry_ends_cleanly(network, tmp_path, firmware,
                                                                              existing):
    station = _station(network, tmp_path, firmware, "door.local")
    entries = [_saved_entry(UNIQUE_ID, "door.local")] if existing else []
    if existing:
        # A usable but retired key permits a definite mismatch before the simulated restart failure.
        entries[0].options[CONF_AGENT_TOKEN] = SECOND_KEYS[0]
    ha = HA(entries)
    ha.station = station
    station.fail_next("restart")

    async def run() -> None:
        flow, result = await ha.setup()
        assert result["step_id"] == "bootstrap_install"
        assert result["errors"] == {"base": "device_install_failed"}
        written = station.held_keys()
        assert written != KEYS
        # The agent runs again, with the keys of this install.
        assert station.log("init")[-1] == "start"
        assert station.loaded()["api"]["token"] == written[0]
        if existing:
            # The station's entry has them at once.
            _assert_entry_holds_the_station_keys(entries[0], station, IP)
            assert ha.registry.reloaded == [entries[0].entry_id]
        result = await ha.wizard(flow, await ha.step(flow, "bootstrap_install", {}))
        # The retry wrote no other keys.
        assert station.held_keys() == written
        if existing:
            assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_updated")
        else:
            assert result["type"] == "create_entry"

    asyncio.run(run())
    assert len(ha.entries) == 1
    _assert_entry_holds_the_station_keys(ha.entries[0], station)
    # Stopped once, for the first install; the retry replaced no keys.
    assert station.log("init") == ["start", "stop", "restart", "start", "restart", "status"]
    _assert_display_kept(station)
    _assert_keys_only_to(network, IP)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reauth_whose_restart_failed_keeps_the_keys_and_its_retry_ends_cleanly(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware)
    entry = _saved_entry(UNIQUE_ID, IP)
    ha = HA([entry])
    station.fail_next("restart")

    async def run() -> None:
        flow, result = await ha.reauth(entry)
        assert result["step_id"] == "reauth_reinstall"
        assert result["errors"] == {"base": "device_install_failed"}
        # The entry has the keys the station holds now, and the agent runs with them.
        _assert_entry_holds_the_station_keys(entry, station)
        assert station.log("init")[-1] == "start"
        assert ha.registry.reloaded == [entry.entry_id]
        result = await ha.step(flow, "reauth_reinstall", {})
        assert (result["type"], result["reason"]) == ("abort", "reauth_successful")

    asyncio.run(run())
    assert ha.entries == [entry]
    _assert_entry_holds_the_station_keys(entry, station)
    assert station.log("init")[-2:] == ["restart", "status"]
    _assert_display_kept(station)
    _assert_keys_only_to(network, IP)


# The display step of the install fails: on the Qt 5 overlay of 3.0.6 it is
# owed and recorded for the core Repair, on the Qt 4 display it fails the
# install (its retry runs it again), the C100X has none.


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_failed_display_step_is_recorded_per_display_kind(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware)
    station.fail_next("display")
    kind = station.profile["kind"]
    ha = HA()
    ha.station = station

    async def run() -> dict[str, Any]:
        flow, result = await ha.setup()
        if kind == "qt4_ondisk":
            assert result["errors"] == {"base": "device_install_verify_failed"}
            result = await ha.wizard(flow, await ha.step(flow, "bootstrap_install", {}))
        return result

    result = asyncio.run(run())
    assert result["type"] == "create_entry"
    entry = ha.entries[0]
    _assert_entry_holds_the_station_keys(entry, station)
    if kind == "qt5_rcc":
        assert entry.data[CONF_DISPLAY_FOLLOWUP_PENDING] is False
    else:
        assert CONF_DISPLAY_FOLLOWUP_PENDING not in entry.data
    _assert_display_kept(station)
    _assert_keys_only_to(network, IP)


# 9. The station id. Agents before 3.2.4 named every station after the same
#    address (SHARED). A station set up as new gets the id of its own Wi-Fi
#    address; a station that has an entry keeps the id the entry is named after.

SHARED = "c300x-000350810210"
SHARED_UNIQUE_ID = "c300x000350810210"
SECOND_IP = "192.0.2.20"
SECOND_WIFI = "00:03:50:9d:00:02"
SECOND = "c300x-0003509d0002"
SECOND_KEYS = (secrets.token_urlsafe(32), secrets.token_urlsafe(32))


def _entry_with_the_keys(host: str, keys: tuple[str, str] = KEYS) -> Any:
    """The entry of a station set up under the shared id; its keys are the station's."""

    return station_flow_harness.entry("entry-first", SHARED_UNIQUE_ID, {
        CONF_AGENT_HOST: host, CONF_AGENT_PORT: PORT, CONF_AGENT_TOKEN: keys[0],
        CONF_MAINTENANCE_TOKEN: keys[1], "shared_secret": "kept",
    }, title="First door")


@pytest.mark.parametrize("reply", [(503, {}), (200, {"ok": True}), None], ids=["unavailable", "incomplete", "offline"])
def test_moved_monitor_waits_for_identity_before_reinstall(network, tmp_path, monkeypatch, reply):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    entry = _entry_with_the_keys(IP)
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    files = station.files()
    ha = HA([entry])
    answer = station.answer

    def unavailable(method, path, *args):
        return reply if path == "/api/v1/identity/proof" else answer(method, path, *args)

    async def run():
        with monkeypatch.context() as patch:
            patch.setattr(station, "answer", unavailable)
            flow, stopped = await ha.setup(SECOND_IP)
        assert stopped["type"] == "form" and stopped["step_id"] == "bootstrap_install"
        assert stopped["errors"] == {"base": "reinstall_identity_unavailable"}
        assert ha.entries == [entry] and (entry.data, entry.options, entry.unique_id) == before
        assert ha.registry.reloaded == []
        _nothing_written(station, files)
        network.ssh_hosts.clear()
        result = await ha.step(flow, "bootstrap_install", {})
        assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_updated")

    asyncio.run(run())
    assert network.ssh_hosts and set(network.ssh_hosts) == {SECOND_IP}
    _assert_keys_only_to(network, SECOND_IP)
    assert ha.entries == [entry] and (entry.unique_id, station.config()["device"]["stationId"]) == (
        SHARED_UNIQUE_ID, SHARED,
    )
    assert (entry.data[CONF_AGENT_HOST], entry.data[CONF_AGENT_TOKEN]) == (SECOND_IP, station.held_keys()[0])


@pytest.mark.parametrize("legacy_identity", [False, True], ids=["stored", "derived-v3.0.0"])
def test_install_uses_the_proven_address_of_a_multihomed_name(network, tmp_path, monkeypatch, legacy_identity):
    other_ip, name = "192.0.2.77", "hall.local"
    other = _station(network, tmp_path, "1.7.19", name, ip=other_ip, device_id=SHARED, keys=SECOND_KEYS)
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI,
                      legacy_identity=legacy_identity)
    if legacy_identity:
        assert "stationId" not in target.config()["device"] and "stationId" not in target.loaded()["device"]
    files = other.files()
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])
    resolve = socket.getaddrinfo

    def addresses(host, *args, **kwargs):
        if host == name:
            return resolve(other_ip, *args, **kwargs) + resolve(SECOND_IP, *args, **kwargs)
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", addresses)
    _flow, result = asyncio.run(ha.setup(name))
    assert target.config()["device"]["stationId"] == SHARED
    assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_updated")
    assert network.ssh_hosts and set(network.ssh_hosts) == {SECOND_IP}
    _assert_keys_only_to(network, SECOND_IP)
    _nothing_written(other, files, keys=SECOND_KEYS)
    assert ha.entries == [entry] and (entry.unique_id, entry.data[CONF_AGENT_HOST]) == (SHARED_UNIQUE_ID, SECOND_IP)
    assert (entry.data[CONF_AGENT_TOKEN], entry.data[CONF_MAINTENANCE_TOKEN]) == target.held_keys()
    _assert_reinstalled(target)


@pytest.mark.parametrize("change", ["remove", "replace", "rotate"])
def test_a_stale_entry_proof_cannot_authorize_install(network, tmp_path, monkeypatch, change):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    files = target.files()
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])
    answer = target.answer

    def reply(method, path, *args):
        response = answer(method, path, *args)
        if path == "/api/v1/identity/proof":
            if change == "rotate":
                entry.options[CONF_AGENT_TOKEN] = SECOND_KEYS[0]
            else:
                ha.entries[:] = [] if change == "remove" else [_entry_with_the_keys(IP, SECOND_KEYS)]
        return response

    monkeypatch.setattr(target, "answer", reply)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(target, files)
    assert ha.registry.reloaded == []
    assert len(ha.entries) == (0 if change == "remove" else 1)
    assert result["type"] == "form" and result["errors"] == {"base": "reinstall_identity_unavailable"}


def test_entry_removed_while_install_dependencies_load_is_not_installed(network, tmp_path, monkeypatch):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED)
    files = target.files()
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])

    async def remove_entry(hass):
        await hass.config_entries.async_remove(entry.entry_id)

    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", remove_entry)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert network.ssh_hosts == [] and ha.entries == []
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_removed"
    _nothing_written(target, files)


@pytest.mark.parametrize("changed", ["key", "stored_id"])
def test_another_monitor_at_the_proven_ip_gets_no_install(network, tmp_path, monkeypatch, changed):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    keys, device_id = (SECOND_KEYS, SHARED) if changed == "key" else (KEYS, SECOND)
    other = Station.with_agent(tmp_path / "replacement", "1.7.19", ip=SECOND_IP, device_id=device_id, keys=keys)
    before = target.files(), other.files()
    install = config_flow.async_install_device_agent

    async def replaced(request, **kwargs):
        network.add(other)
        return await install(request, **kwargs)

    monkeypatch.setattr(config_flow, "async_install_device_agent", replaced)
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(target, before[0])
    _nothing_written(other, before[1], keys=keys)
    assert result["type"] == "form" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert ha.entries == [entry] and ha.registry.reloaded == []
    assert (entry.data[CONF_AGENT_TOKEN], entry.data[CONF_MAINTENANCE_TOKEN]) == KEYS


@pytest.mark.parametrize("restart_fails", [False, True])
def test_install_does_not_hand_proven_keys_to_replacement_entry(network, tmp_path, monkeypatch, restart_fails):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, legacy_identity=True)
    if restart_fails:
        target.fail_next("restart")
    entry, replacement = _entry_with_the_keys(IP), _entry_with_the_keys(IP, SECOND_KEYS)
    ha = HA([entry])
    install = config_flow.async_install_device_agent

    async def replaced(request, **kwargs):
        try:
            return await install(request, **kwargs)
        finally:
            ha.entries[:] = [replacement]

    monkeypatch.setattr(config_flow, "async_install_device_agent", replaced)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert (replacement.data[CONF_AGENT_TOKEN], replacement.data[CONF_MAINTENANCE_TOKEN]) == SECOND_KEYS
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_removed"
    assert ha.entries == [replacement] and ha.registry.reloaded == []
    assert target.config()["device"]["stationId"] == SHARED and target.held_keys() != KEYS


def test_moved_entry_requires_the_restarted_agent_to_report_the_same_identity(network, tmp_path, monkeypatch):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED)
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])
    answer = target.answer

    def reply(method, path, *args):
        response = answer(method, path, *args)
        if path == "/api/v1/capabilities" and response[0] == 200 and "restart" in target.log("init"):
            response[1]["device"]["id"] = SECOND
        return response

    monkeypatch.setattr(target, "answer", reply)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert result["type"] == "abort" and result["reason"] == "unique_id_mismatch"
    assert ha.entries == [entry] and ha.registry.reloaded == []
    assert (entry.data[CONF_AGENT_HOST], entry.data[CONF_AGENT_TOKEN]) == (IP, KEYS[0])


@pytest.mark.parametrize("weak_key", ["short", None], ids=["short-override", "missing"])
@pytest.mark.parametrize(("mixed", "first_interface"), [(False, "usb0"), (True, "usb0"), (True, "wlan0")],
                         ids=["only-owner", "mixed-saved-id", "mixed-different-id"])
def test_uncheckable_station_owner_blocks_reinstall(network, tmp_path, weak_key, mixed, first_interface):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI,
                       legacy_identity=True)
    station.legacy_first_interface = first_interface
    response = station.answer("POST", "/api/v1/identity/proof", {}, {"nonce": "0" * 64}, (SECOND_IP, PORT))
    assert response[1]["id"] == (SECOND if first_interface == "wlan0" else SHARED)
    owner = _entry_with_the_keys(IP)
    if weak_key is None:
        del owner.data[CONF_AGENT_TOKEN]
    else:
        owner.options[CONF_AGENT_TOKEN] = weak_key
    other = _saved_entry(UNIQUE_ID, "192.0.2.77")
    other.options.clear()  # A different station with a proof-length key.
    entries = [other, owner] if mixed else [owner]
    ha = HA(entries)
    files = station.files()
    before = [(item.unique_id, dict(item.data), dict(item.options)) for item in entries]

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(station, files)
    assert "stationId" not in station.config()["device"]
    assert result["type"] == "form" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert ha.entries == entries and [(e.unique_id, e.data, e.options) for e in ha.entries] == before
    assert ha.registry.reloaded == []
    assert sum(r.path == "/api/v1/identity/proof" for r in network.requests) == int(mixed)
    _assert_keys_only_to(network)


def test_unrelated_uncheckable_entry_does_not_block_a_proven_owner(network, tmp_path):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI,
                      legacy_identity=True)
    weak = _saved_entry(UNIQUE_ID, "192.0.2.77")
    weak.options[CONF_AGENT_TOKEN] = "short"
    before = dict(weak.data), dict(weak.options)
    owner = _entry_with_the_keys(IP)
    ha = HA([weak, owner])

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert (weak.data, weak.options) == before
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_updated"
    assert ha.entries == [weak, owner] and target.config()["device"]["stationId"] == SHARED
    assert owner.data[CONF_AGENT_HOST] == SECOND_IP
    assert (owner.data[CONF_AGENT_TOKEN], owner.data[CONF_MAINTENANCE_TOKEN]) == target.held_keys()


def test_retired_key_cleared_during_lookup_cannot_rule_out_its_entry(network, tmp_path, monkeypatch):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    owner = _entry_with_the_keys(IP, SECOND_KEYS)
    ha = HA([owner])
    files = station.files()
    answer = station.answer

    def reply(method, path, *args):
        response = answer(method, path, *args)
        if path == "/api/v1/identity/proof":
            del owner.data[CONF_AGENT_TOKEN]
        return response

    monkeypatch.setattr(station, "answer", reply)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(station, files)
    assert result["type"] == "form" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert ha.entries == [owner] and CONF_AGENT_TOKEN not in owner.data and ha.registry.reloaded == []


@pytest.mark.parametrize(("saved_token", "mixed"), [(KEYS[0], False), ("short", False), ("", False), ("short", True)],
                         ids=["checkable", "short", "missing", "mixed"])
def test_factory_monitor_with_no_saved_config_can_still_be_added(network, tmp_path, saved_token, mixed):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SECOND, wifi=SECOND_WIFI)
    _reflash(station)
    entry = _entry_with_the_keys(IP)
    entry.data[CONF_AGENT_TOKEN] = saved_token
    entries = [entry]
    if mixed:
        other = _saved_entry(UNIQUE_ID, "192.0.2.77")
        other.options.clear()
        entries.append(other)
    before = [(item.unique_id, dict(item.data), dict(item.options)) for item in entries]
    ha = HA(entries)

    async def run():
        flow = ha.flow()
        form = await ha.step(flow, "user", {CONF_AGENT_HOST: SECOND_IP, CONF_AGENT_PORT: PORT, "name": "Hall"})
        assert form["step_id"] == "agent_missing"
        return await ha.wizard(flow, await ha.step(flow, "agent_missing", {CONF_BOOTSTRAP_INSTALL_AGENT: True}))

    assert asyncio.run(run())["type"] == "create_entry"
    assert [(item.unique_id, item.data, item.options) for item in ha.entries[:-1]] == before and ha.registry.reloaded == []
    assert len(ha.entries) == len(entries) + 1 and ha.entries[-1].unique_id == SECOND.replace("-", "")
    assert station.config()["device"]["stationId"] == SECOND
    assert (ha.entries[-1].data[CONF_AGENT_TOKEN], ha.entries[-1].data[CONF_MAINTENANCE_TOKEN]) == station.held_keys()


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_second_station_under_the_shared_id_is_set_up_under_its_own(network, tmp_path, firmware, installs):
    """The first station's entry carries the shared id; the second station is neither refused nor given that entry."""

    first = _station(network, tmp_path, "1.7.19", device_id=SHARED, wifi="00:03:50:9d:00:01")
    second = _station(network, tmp_path, firmware, ip=SECOND_IP, device_id=SHARED, keys=SECOND_KEYS,
                      wifi=SECOND_WIFI)
    first_files = first.files()
    entry = _entry_with_the_keys(IP)
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    ha = HA([entry])
    ha.station = second

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert result["type"] == "create_entry"
    assert [request.new_station_id for request in installs] == [True] * len(installs)
    assert len(ha.entries) == 2 and (entry.data, entry.options, entry.unique_id) == before
    created = ha.entries[1]
    assert (created.unique_id, created.data["station_id"]) == (SECOND.replace("-", ""), SECOND)
    assert (created.data[CONF_AGENT_HOST], created.data[CONF_AGENT_TOKEN]) == (SECOND_IP, second.held_keys()[0])
    # The agent made the id from its Wi-Fi address and stored it.
    assert second.config()["device"]["stationId"] == SECOND
    _assert_reinstalled(second, old_keys=SECOND_KEYS)
    assert first.files() == first_files and first.config()["device"]["stationId"] == SHARED
    assert ha.registry.reloaded == []
    # Only the station being set up was asked whether it is an entry's.
    assert {item.host for item in network.requests if item.path == "/api/v1/identity/proof"} == {SECOND_IP}
    _assert_keys_only_to(network, SECOND_IP)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_station_that_proves_to_be_an_entry_s_keeps_its_id_when_added_at_a_new_address(
    network, tmp_path, firmware, installs,
):
    """The entry still has the address the station left: the reinstall is for that entry, not a new station."""

    station = _station(network, tmp_path, firmware, ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])
    ha.station = station

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_updated")
    assert [request.new_station_id for request in installs] == [False] * len(installs)
    assert ha.entries == [entry] and entry.unique_id == SHARED_UNIQUE_ID
    assert station.config()["device"]["stationId"] == SHARED
    assert (entry.data[CONF_AGENT_HOST], entry.data[CONF_AGENT_TOKEN]) == (SECOND_IP, station.held_keys()[0])
    _assert_reinstalled(station)
    # The proof request carried no key; the old address got none either.
    _assert_keys_only_to(network, SECOND_IP)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reflashed_station_gets_back_the_id_its_entry_is_named_after(network, tmp_path, firmware, installs):
    """The reflash took the stored id: the agent would make another one, and the entry would no longer name it."""

    station = _station(network, tmp_path, firmware, device_id=SHARED, wifi=SECOND_WIFI)
    _reflash(station)
    entry = _saved_entry(SHARED_UNIQUE_ID, IP)
    ha = HA([entry])
    ha.station = station

    _flow, result = asyncio.run(_readd_with_install(ha))
    assert result["type"] == "abort" and result["reason"].startswith("reinstall_entry_updated")
    assert ha.entries == [entry] and entry.unique_id == SHARED_UNIQUE_ID
    loaded = station.loaded()
    assert loaded is not None and loaded["device"]["stationId"] == SHARED
    assert station.config()["device"]["stationId"] == SHARED


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reauth_reinstall_keeps_the_station_id_of_the_entry(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware, device_id=SHARED, wifi=SECOND_WIFI)
    entry = _saved_entry(SHARED_UNIQUE_ID, IP)
    ha = HA([entry])

    _flow, result = asyncio.run(ha.reauth(entry))
    assert (result["type"], result["reason"]) == ("abort", "reauth_successful")
    assert entry.unique_id == SHARED_UNIQUE_ID and station.config()["device"]["stationId"] == SHARED
    _assert_reinstalled(station)

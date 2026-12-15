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
import json
import secrets
import socket
from pathlib import Path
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
WLAN_ID = "station_wlan_id"
PROOF = "/api/v1/identity/proof"


@pytest.fixture
def network(monkeypatch, tmp_path) -> Network:
    async def translations(hass, language, category, integrations):
        assert (language, category, integrations) == ("en", "selector", {DOMAIN})
        return {}

    monkeypatch.setattr(translation, "async_get_translations", translations)
    return Network(monkeypatch, station_e2e.bundle(tmp_path / "package"))


def _station(network: Network, tmp_path, firmware: str, *names: str, login: str = "factory",
             ip: str = IP, device_id: str = DEVICE, keys: tuple[str, str] = KEYS, wifi: str = "",
             legacy_identity: bool = False, current_bundle: Path | None = None) -> Station:
    """A station with a running agent whose keys HA may or may not have."""

    station = network.add(
        Station.with_agent(tmp_path, firmware, ip=ip, device_id=device_id, keys=keys, wifi=wifi,
                           legacy_identity=legacy_identity, current_bundle=current_bundle), *names,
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
            elif step_id.startswith("user_") or step_id == "stair_light_settings":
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
               if item.path == PROOF)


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
    assert station.log("init") == ["start"] and station.log("display") == [] and station.log("firewall") == []


def _check_confirmation(ha: HA, station: Station, files: dict[str, Any]) -> None:
    """A Classe 100X is confirmed before anything is written; a Classe 300X is not asked."""

    if station.profile["model"] == "C100X":
        assert ha.before_confirmation and all(seen == files for seen in ha.before_confirmation)
    else:
        assert ha.before_confirmation == []


# 1. Fresh HA, the user has the keys: no SSH at all.


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_fresh_ha_with_the_keys_creates_the_entry_without_ssh(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware, current_bundle=network.component)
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
    _assert_entry_holds_the_station_keys(ha.entries[0], station, IP)
    assert ha.entries[0].data[WLAN_ID] == DEVICE
    _assert_reinstalled(station)
    assert set(network.ssh_hosts) == {IP}
    _assert_keys_only_to(network, IP)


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
    """Observe SSH submissions without replacing the real installer."""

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
    assert len(ha.entries) == 1
    assert installs and all(
        request.c100x_confirmed and request.host == IP and request.identity.expected_entry_id == ha.entries[0].entry_id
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
    entry.data[WLAN_ID] = DEVICE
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
    """The agent is gone and the physical WLAN cannot be read. An IP is not owner evidence."""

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
    station = _station(network, tmp_path, firmware, "door.local", current_bundle=network.component if keys_known else None)
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    if not keys_known:
        # Add may rediscover this entry by its two effective keys and the SSH pin.
        legacy.options[CONF_AGENT_TOKEN], legacy.data[CONF_MAINTENANCE_TOKEN] = KEYS
    before = (legacy.unique_id, dict(legacy.data), dict(legacy.options))
    ha = HA([legacy])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS if keys_known else None))
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert result["description_placeholders"]["name"] == "Door"
    assert ha.entries == [legacy]
    assert ha.registry.reloaded == [legacy.entry_id]
    proofs = [(item.host, item.port) for item in network.requests if item.path == PROOF]
    if keys_known:
        _assert_entry_holds_the_station_keys(legacy, station)
        assert legacy.data["shared_secret"] == "kept" and WLAN_ID not in legacy.data
        assert network.ssh_hosts == [] and proofs == [(IP, PORT), (IP, PORT)]
        _assert_keys_only_to(network, IP)
        _check_confirmation(ha, station, files)
    else:
        assert (legacy.unique_id, legacy.data, legacy.options) == (
            before[0], {**before[1], CONF_AGENT_HOST: IP, WLAN_ID: DEVICE}, before[2],
        )
        assert set(network.ssh_hosts) == {IP} and proofs == [(IP, PORT)]
        _assert_keys_only_to(network)
    _nothing_written(station, files)
    assert [item for item in network.requests if item.host == "door.local"] == []


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_legacy_entry_proven_with_the_access_key_alone_keeps_its_maintenance_key(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware, "door.local", current_bundle=network.component)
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
    station = _station(network, tmp_path, firmware, current_bundle=network.component if keys_known else None)
    host = {"ipv6": "fd00::5", "unknown_name": "gone.local"}.get(other, "door-old.local")
    network.names["door-old.local"] = "192.0.2.99"
    if other == "another_station":
        _station(network, tmp_path, "2.0.2", ip="192.0.2.99", device_id="c300x-0003504affff")
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:{host}:{PORT}", host, title="Other")
    legacy.data[WLAN_ID] = "c300x-0003504affff"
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
    proofs = [(item.host, item.port) for item in network.requests if item.path == PROOF]
    if keys_known:
        assert proofs == ([(IP, PORT), ("192.0.2.99", PORT)] if host == "door-old.local" else [])
    else:
        # SSH Add must not look for an owner on any stored entry's endpoint.
        assert {item.host for item in network.requests} == {IP}
    # A Classe 100X was confirmed before anything was written; a Classe 300X was not asked.
    _check_confirmation(ha, station, files)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_typed_keys_can_reclaim_an_ignored_discovery_for_its_proven_legacy_entry(network, tmp_path, firmware):
    """Only the authenticated manual flow migrates the address-based identity."""

    station = _station(network, tmp_path, firmware, "door.local", current_bundle=network.component)
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    ignored = station_flow_harness.entry("entry-ignored", UNIQUE_ID, {}, title="Ignored", source=SOURCE_IGNORE)
    ha = HA([legacy, ignored])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS))
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert ha.entries == [legacy] and ha.registry.removed == ["entry-ignored"]
    _assert_entry_holds_the_station_keys(legacy, station)
    assert network.ssh_hosts == []
    _nothing_written(station, files)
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
    """A disabled legacy entry is not adopted by typing keys or reinstalled through Add."""

    station = _station(network, tmp_path, firmware, "door.local", current_bundle=network.component if keys_known else None)
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    legacy.disabled_by = "user"
    legacy.options[CONF_AGENT_TOKEN], legacy.data[CONF_MAINTENANCE_TOKEN] = KEYS
    before = (dict(legacy.data), dict(legacy.options), legacy.unique_id)
    ha = HA([legacy])
    ha.station = station
    _flow, result = asyncio.run(ha.setup(keys=KEYS if keys_known else None))
    if keys_known:
        assert result["type"] == "create_entry"
        assert len(ha.entries) == 2 and ha.entries[0] is legacy
        _assert_entry_holds_the_station_keys(ha.entries[1], station)
        assert network.ssh_hosts == []
        _assert_keys_only_to(network, IP)
        _check_confirmation(ha, station, files)
    else:
        assert result["step_id"] == "bootstrap_install" and result["errors"] == {"base": "reinstall_identity_unavailable"}
        assert ha.entries == [legacy] and set(network.ssh_hosts) == {IP}
        _assert_keys_only_to(network)
    assert (legacy.data, legacy.options, legacy.unique_id) == before
    assert ha.registry.reloaded == []
    assert not any(item.path == PROOF for item in network.requests)
    _nothing_written(station, files)


@pytest.mark.parametrize("keys", ["both", "access_only", "lost"])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_legacy_entry_is_not_handed_to_a_setup_address_that_does_not_prove_the_station(
    network, tmp_path, firmware, keys,
):
    """A relay in front of the station: the older entry's keys never move to its address."""

    station = _station(network, tmp_path, firmware, "door.local", current_bundle=network.component if keys != "lost" else None)
    network.relay(RELAY, station)
    files = station.files()
    legacy = _saved_entry(f"{DOMAIN}:door.local:{PORT}", "door.local")
    if keys == "lost":
        legacy.options[CONF_AGENT_TOKEN], legacy.data[CONF_MAINTENANCE_TOKEN] = KEYS
    before = (dict(legacy.data), dict(legacy.options), legacy.unique_id)
    ha = HA([legacy])
    ha.station = station
    typed = {"both": KEYS, "access_only": (KEYS[0], ""), "lost": None}[keys]
    _flow, result = asyncio.run(ha.setup(RELAY, keys=typed))
    if typed is None:
        assert result["step_id"] == "bootstrap_verify" and result["errors"] == {"base": "reinstall_identity_unavailable"}
        assert ha.entries == [legacy] and set(network.ssh_hosts) == {RELAY}
        _assert_keys_only_to(network)
    else:
        assert result["type"] == "create_entry"
        assert len(ha.entries) == 2 and ha.entries[0] is legacy
        assert network.ssh_hosts == []
        _assert_keys_only_to(network, RELAY)
        _check_confirmation(ha, station, files)
    assert (legacy.data, legacy.options, legacy.unique_id) == before
    assert ha.registry.reloaded == []
    # The relay's address was asked first and gave no proof: the older entry was not asked.
    proofs = [(item.host, item.port) for item in network.requests if item.path == PROOF]
    assert proofs == [(RELAY, PORT)]
    assert [item for item in network.requests if item.host == "door.local"] == []
    _nothing_written(station, files)


# 5. A failure after the new keys were written: HA keeps them, the agent
#    runs again, the retry ends on the same entry.


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_setup_whose_restart_failed_keeps_the_keys_and_its_retry_ends_cleanly(network, tmp_path, firmware,
                                                                              existing):
    station = _station(network, tmp_path, firmware)
    entries = [_saved_entry(UNIQUE_ID, IP)] if existing else []
    if existing:
        # Confirm recovery of this specific entry. Add at another address is read-only.
        _reflash(station)
    ha = HA(entries)
    ha.station = station
    station.fail_next("restart")

    async def run() -> None:
        flow, result = await (_readd_with_install(ha) if existing else ha.setup())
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
            reason = "reinstall_entry_updated_c100x" if station.profile["model"] == "C100X" else "reinstall_entry_updated"
            assert (result["type"], result["reason"]) == ("abort", reason)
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
FIRST_WIFI = "00:03:50:9d:00:01"
FIRST = "c300x-0003509d0001"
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
def test_moved_monitor_waits_for_its_read_only_endpoint_verification(network, tmp_path, monkeypatch, reply):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    entry = _entry_with_the_keys(IP)
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    files = station.files()
    ha = HA([entry])
    answer = station.answer

    def unavailable(method, path, *args):
        if path == PROOF:
            assert network.ssh_hosts == [SECOND_IP]
            return reply
        return answer(method, path, *args)

    async def run():
        with monkeypatch.context() as patch:
            patch.setattr(station, "answer", unavailable)
            flow, stopped = await ha.setup(SECOND_IP)
        assert stopped["type"] == "form" and stopped["step_id"] == "bootstrap_verify"
        assert stopped["errors"] == {"base": "reinstall_identity_unavailable"}
        assert ha.entries == [entry] and (entry.data, entry.options, entry.unique_id) == before
        assert ha.registry.reloaded == []
        _nothing_written(station, files)
        result = await ha.step(flow, "bootstrap_verify", {})
        assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")

    asyncio.run(run())
    assert network.ssh_hosts == [SECOND_IP]
    assert [(r.host, r.port) for r in network.requests if r.path == PROOF] == [(SECOND_IP, PORT)] * 2
    _assert_keys_only_to(network)
    _nothing_written(station, files)
    assert ha.entries == [entry] and ha.registry.reloaded == [entry.entry_id]
    assert (entry.data, entry.options, entry.unique_id) == (
        {**before[0], CONF_AGENT_HOST: SECOND_IP, WLAN_ID: SECOND}, before[1], before[2],
    )


def test_multihomed_name_must_be_replaced_by_a_literal_even_if_one_station_could_prove_ownership(
    network, tmp_path, monkeypatch,
):
    other_ip, name = "192.0.2.77", "hall.local"
    other = _station(network, tmp_path, "1.7.19", name, ip=other_ip, device_id=SHARED, keys=SECOND_KEYS)
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    files, target_files = other.files(), target.files()
    entry = _entry_with_the_keys(IP)
    before = dict(entry.data), dict(entry.options), entry.unique_id
    ha = HA([entry])
    resolve = socket.getaddrinfo

    def addresses(host, *args, **kwargs):
        if host == name:
            return resolve(other_ip, *args, **kwargs) + resolve(SECOND_IP, *args, **kwargs)
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", addresses)
    _flow, result = asyncio.run(ha.setup(name))
    assert result["step_id"] == "bootstrap_install" and result["errors"] == {"base": "invalid_device_host"}
    assert network.ssh_hosts == [] and not any(r.path == PROOF for r in network.requests)
    assert other.logins == target.logins == [] and ha.registry.reloaded == []
    assert ha.entries == [entry] and (entry.data, entry.options, entry.unique_id) == before
    _assert_keys_only_to(network)
    _nothing_written(other, files, keys=SECOND_KEYS)
    _nothing_written(target, target_files)

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert entry.data == {**before[0], CONF_AGENT_HOST: SECOND_IP, WLAN_ID: SECOND}
    assert ha.registry.reloaded == [entry.entry_id]
    assert set(network.ssh_hosts) == {SECOND_IP} and ha.entries == [entry]
    _assert_keys_only_to(network)
    _nothing_written(other, files, keys=SECOND_KEYS)
    _nothing_written(target, target_files)


@pytest.mark.parametrize("boundary", ["ssh", "nonce"])
@pytest.mark.parametrize("change", ["remove", "replace", "rotate"])
def test_reattach_does_not_update_an_owner_changed_during_verification(network, tmp_path, monkeypatch, change, boundary):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    files = target.files()
    entry = _entry_with_the_keys(IP)
    replacement = _entry_with_the_keys(IP, SECOND_KEYS)
    ha = HA([entry])

    def change_owner():
        if change == "rotate":
            entry.options[CONF_AGENT_TOKEN] = SECOND_KEYS[0]
        else:
            ha.entries[:] = [] if change == "remove" else [replacement]

    if boundary == "ssh":
        install = config_flow.async_install_device_agent

        async def after_ssh(request, **keys):
            result = await install(request, **keys)
            change_owner()
            return result

        monkeypatch.setattr(config_flow, "async_install_device_agent", after_ssh)
    else:
        answer = target.answer

        def after_nonce(method, path, *args):
            response = answer(method, path, *args)
            if path == PROOF:
                change_owner()
            return response

        monkeypatch.setattr(target, "answer", after_nonce)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(target, files)
    assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_removed")
    assert ha.registry.reloaded == [] and set(network.ssh_hosts) == {SECOND_IP}
    assert ha.entries == {"remove": [], "replace": [replacement], "rotate": [entry]}[change]
    assert all(e.data[CONF_AGENT_HOST] == IP and WLAN_ID not in e.data for e in (entry, replacement))
    assert (replacement.data[CONF_AGENT_TOKEN], replacement.data[CONF_MAINTENANCE_TOKEN]) == SECOND_KEYS
    if change == "rotate":
        assert entry.options[CONF_AGENT_TOKEN] == SECOND_KEYS[0]
    _assert_keys_only_to(network)


def test_entry_removed_while_install_dependencies_load_is_not_installed(network, tmp_path, monkeypatch):
    target = _station(network, tmp_path, "1.7.19")
    _reflash(target)
    files = target.files()
    entry = _saved_entry(UNIQUE_ID, IP)
    ha = HA([entry])

    async def remove_entry(hass):
        await hass.config_entries.async_remove(entry.entry_id)

    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", remove_entry)
    _flow, result = asyncio.run(_readd_with_install(ha))
    assert network.ssh_hosts == [] and ha.entries == []
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_removed"
    assert target.files() == files and target.loaded() is None
    assert target.log("init") == ["start", "stop"] and not target.logins
    _assert_keys_only_to(network)


@pytest.mark.parametrize("changed", ["key", "stored_id"])
def test_ssh_reads_the_actual_monitor_even_if_the_initial_http_probe_reached_another(
    network, tmp_path, monkeypatch, changed,
):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI,
                      current_bundle=network.component)
    keys, device_id = (SECOND_KEYS, SHARED) if changed == "key" else (KEYS, SECOND)
    other = Station.with_agent(tmp_path / "replacement", "1.7.19", ip=SECOND_IP, device_id=device_id, keys=keys,
                               wifi=FIRST_WIFI, current_bundle=network.component)
    before = target.files(), other.files()
    install = config_flow.async_install_device_agent

    async def replaced(request, **kwargs):
        assert not any(item.path == PROOF for item in network.requests)
        network.add(other)
        return await install(request, **kwargs)

    monkeypatch.setattr(config_flow, "async_install_device_agent", replaced)
    entry = _entry_with_the_keys(IP)
    ha = HA([entry])
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(target, before[0])
    _nothing_written(other, before[1], keys=keys)
    assert result["type"] == "form" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert set(network.ssh_hosts) == {SECOND_IP} and not target.logins and any(ok for _, _, ok in other.logins)
    assert ha.entries == [entry] and ha.registry.reloaded == []
    assert (entry.data[CONF_AGENT_TOKEN], entry.data[CONF_MAINTENANCE_TOKEN]) == KEYS
    _assert_keys_only_to(network)


@pytest.mark.parametrize("restart_fails", [False, True])
def test_install_does_not_hand_proven_keys_to_replacement_entry(network, tmp_path, monkeypatch, restart_fails):
    target = _station(network, tmp_path, "1.7.19", device_id=SHARED, wifi=SECOND_WIFI)
    _reflash(target)
    if restart_fails:
        target.fail_next("restart")
    entry, replacement = _entry_with_the_keys(IP), _entry_with_the_keys(IP, SECOND_KEYS)
    entry.data[WLAN_ID] = SECOND
    replacement.data[WLAN_ID] = FIRST
    before = dict(replacement.data), dict(replacement.options), replacement.unique_id
    ha = HA([entry])
    install = config_flow.async_install_device_agent

    async def replaced(request, **kwargs):
        try:
            return await install(request, **kwargs)
        finally:
            ha.entries[:] = [replacement]

    monkeypatch.setattr(config_flow, "async_install_device_agent", replaced)
    _flow, result = asyncio.run(_readd_with_install(ha))
    assert (replacement.data, replacement.options, replacement.unique_id) == before
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_removed"
    assert ha.entries == [replacement] and ha.registry.reloaded == []
    assert target.config()["device"]["stationId"] == SHARED and target.held_keys() not in (KEYS, SECOND_KEYS)
    assert target.log("init") == ["start", "stop", "restart", "start" if restart_fails else "status"]
    _assert_keys_only_to(network)


def test_moved_entry_keeps_its_endpoint_when_a_different_current_agent_answers_after_ssh(network, tmp_path, monkeypatch):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI,
                      current_bundle=network.component)
    other = Station.with_agent(tmp_path / "replacement", "1.7.19", ip=SECOND_IP, device_id=SECOND,
                               keys=KEYS, current_bundle=network.component)
    files = target.files(), other.files()
    entry = _entry_with_the_keys(IP)
    before = dict(entry.data), dict(entry.options), entry.unique_id
    ha = HA([entry])
    install = config_flow.async_install_device_agent

    async def replaced(request, **kwargs):
        result = await install(request, **kwargs)
        network.add(other)
        return result

    monkeypatch.setattr(config_flow, "async_install_device_agent", replaced)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert result["step_id"] == "bootstrap_verify" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert ha.entries == [entry] and ha.registry.reloaded == []
    assert (entry.data, entry.options, entry.unique_id) == before
    assert [r.host for r in network.requests if r.path == PROOF] == [SECOND_IP]
    assert target.logins and other.logins == []
    _nothing_written(target, files[0])
    _nothing_written(other, files[1])
    _assert_keys_only_to(network)


@pytest.mark.parametrize("weak_key", ["short", None], ids=["short-override", "missing"])
@pytest.mark.parametrize("missing", [CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN])
@pytest.mark.parametrize("mixed", [False, True])
def test_add_requires_both_effective_owner_keys_even_with_a_pinned_id(network, tmp_path, weak_key, mixed, missing):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    owner = _entry_with_the_keys(IP)
    if weak_key is None:
        del owner.data[missing]
    else:
        owner.options[missing] = weak_key
    other = _saved_entry(UNIQUE_ID, "192.0.2.77")
    other.options.clear()  # A different station with a proof-length key.
    entries = [other, owner] if mixed else [owner]
    ha = HA(entries)
    files = station.files()
    before = [(item.unique_id, dict(item.data), dict(item.options)) for item in entries]

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(station, files)
    assert result["type"] == "form" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert ha.entries == entries and [(e.unique_id, e.data, e.options) for e in ha.entries] == before
    assert ha.registry.reloaded == []
    assert not any(r.path == PROOF for r in network.requests) and set(network.ssh_hosts) == {SECOND_IP}
    _assert_keys_only_to(network)


def test_unrelated_uncheckable_entry_does_not_block_a_proven_owner(network, tmp_path):
    target = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    files = target.files()
    weak = _saved_entry(UNIQUE_ID, "192.0.2.77")
    weak.options[CONF_AGENT_TOKEN] = "short"
    before = dict(weak.data), dict(weak.options)
    owner = _entry_with_the_keys(IP)
    ha = HA([weak, owner])

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert (weak.data, weak.options) == before
    assert result["type"] == "abort" and result["reason"] == "station_entry_updated"
    assert ha.entries == [weak, owner] and target.config()["device"]["stationId"] == SHARED
    assert (owner.data[CONF_AGENT_HOST], owner.data[WLAN_ID]) == (SECOND_IP, SECOND)
    assert (owner.data[CONF_AGENT_TOKEN], owner.data[CONF_MAINTENANCE_TOKEN]) == target.held_keys()
    assert ha.registry.reloaded == [owner.entry_id]
    _nothing_written(target, files)
    _assert_keys_only_to(network)


def test_add_cannot_reattach_with_both_keys_but_no_pin_in_the_ssh_configuration(network, tmp_path):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI,
                       current_bundle=network.component)
    config = station.config()
    del config["device"]["stationId"]
    station.write(f"{AGENT_DIR}/config.json", json.dumps(config), mode=0o600)
    assert station.loaded()["device"]["stationId"] == SHARED
    files = station.files()
    owner = _entry_with_the_keys(IP)
    before = dict(owner.data), dict(owner.options), owner.unique_id
    ha = HA([owner])

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert result["step_id"] == "bootstrap_install" and result["errors"] == {"base": "reinstall_identity_unavailable"}
    assert ha.entries == [owner] and (owner.data, owner.options, owner.unique_id) == before
    assert ha.registry.reloaded == [] and set(network.ssh_hosts) == {SECOND_IP}
    assert not any(r.path == PROOF for r in network.requests)
    _nothing_written(station, files)
    _assert_keys_only_to(network)


def test_owner_key_cleared_during_dependency_loading_cannot_authorize_ssh(network, tmp_path, monkeypatch):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    owner = _entry_with_the_keys(IP)
    ha = HA([owner])
    files = station.files()
    async def loading(hass):
        assert hass is ha.hass
        del owner.data[CONF_AGENT_TOKEN]

    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", loading)
    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    _nothing_written(station, files)
    assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_removed")
    assert ha.entries == [owner] and CONF_AGENT_TOKEN not in owner.data and ha.registry.reloaded == []
    assert not network.ssh_hosts and not any(r.path == PROOF for r in network.requests)
    _assert_keys_only_to(network)


@pytest.mark.parametrize(("saved_token", "mixed"), [(KEYS[0], False), ("short", False), ("", False), ("short", True)],
                         ids=["checkable", "short", "missing", "mixed"])
def test_factory_monitor_with_no_saved_config_can_still_be_added(network, tmp_path, saved_token, mixed):
    station = _station(network, tmp_path, "1.7.19", ip=SECOND_IP, device_id=SECOND, wifi=SECOND_WIFI)
    _reflash(station)
    entry = _entry_with_the_keys(IP)
    entry.data[WLAN_ID] = FIRST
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


@pytest.mark.parametrize("original_wlan_known", [True, False], ids=["known-distinct", "uncertain"])
@pytest.mark.parametrize("firmware", FIRMWARES)
def test_two_stations_with_the_same_legacy_pin_need_independent_hardware_evidence(
    network, tmp_path, firmware, installs, original_wlan_known,
):
    """Rotated keys and a common USB label do not distinguish two monitors."""

    first = _station(network, tmp_path, "1.7.19", device_id=SHARED, wifi=FIRST_WIFI)
    second = _station(network, tmp_path, firmware, ip=SECOND_IP, device_id=SHARED, keys=SECOND_KEYS,
                      wifi=SECOND_WIFI)
    first_files, second_files = first.files(), second.files()
    entry = _entry_with_the_keys(IP)
    if original_wlan_known:
        entry.data[WLAN_ID] = FIRST
    before = (dict(entry.data), dict(entry.options), entry.unique_id)
    ha = HA([entry])
    ha.station = second

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert installs and set(network.ssh_hosts) == {SECOND_IP}
    assert {item.host for item in network.requests} == {SECOND_IP}
    assert (entry.data, entry.options, entry.unique_id) == before and not ha.registry.reloaded
    _nothing_written(first, first_files)
    if not original_wlan_known:
        assert result["step_id"] == "bootstrap_install" and result["errors"] == {"base": "reinstall_identity_unavailable"}
        assert ha.entries == [entry] and not any(r.path == PROOF for r in network.requests)
        _nothing_written(second, second_files, keys=SECOND_KEYS)
        _assert_keys_only_to(network)
        return
    assert result["type"] == "create_entry"
    assert len(ha.entries) == 2 and ha.entries[0] is entry
    created = ha.entries[1]
    assert (created.unique_id, created.data["station_id"], created.data[WLAN_ID]) == (SECOND.replace("-", ""), SECOND, SECOND)
    assert (created.data[CONF_AGENT_HOST], created.data[CONF_AGENT_PORT]) == (SECOND_IP, PORT)
    assert (created.data[CONF_AGENT_TOKEN], created.data[CONF_MAINTENANCE_TOKEN]) == second.held_keys()
    assert second.config()["device"]["stationId"] == SECOND
    _assert_reinstalled(second, old_keys=SECOND_KEYS)
    _check_confirmation(ha, second, second_files)
    _assert_keys_only_to(network, SECOND_IP)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_adding_an_owned_station_at_a_new_address_reattaches_without_installing(
    network, tmp_path, firmware, installs,
):
    """SSH finds both saved keys and the pin; only the endpoint and WLAN are handed back."""

    station = _station(network, tmp_path, firmware, ip=SECOND_IP, device_id=SHARED, wifi=SECOND_WIFI)
    files = station.files()
    entry = _entry_with_the_keys(IP)
    before = dict(entry.data), dict(entry.options), entry.unique_id
    ha = HA([entry])
    ha.station = station

    _flow, result = asyncio.run(ha.setup(SECOND_IP))
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert installs and set(network.ssh_hosts) == {SECOND_IP}
    assert ha.entries == [entry] and ha.registry.reloaded == [entry.entry_id]
    assert (entry.data, entry.options, entry.unique_id) == (
        {**before[0], CONF_AGENT_HOST: SECOND_IP, WLAN_ID: SECOND}, before[1], before[2],
    )
    assert [(r.host, r.path) for r in network.requests] == [(SECOND_IP, "/api/v1/capabilities"), (SECOND_IP, PROOF)]
    _nothing_written(station, files)
    _assert_keys_only_to(network)


@pytest.mark.parametrize("firmware", FIRMWARES)
@pytest.mark.parametrize("wlan_recorded", [False, True], ids=["shared-usb-only", "recorded-wlan"])
def test_recovering_a_reset_legacy_station_requires_its_previously_recorded_wlan(
    network, tmp_path, firmware, installs, wlan_recorded,
):
    """The same USB identity survives a reset on multiple monitors. It is not owner evidence."""

    station = _station(network, tmp_path, firmware, device_id=SHARED, wifi=SECOND_WIFI)
    _reflash(station)
    station.write("/sys/class/net/usb0/address", "00:03:50:81:02:10\n")
    files = station.files()
    entry = _saved_entry(SHARED_UNIQUE_ID, IP)
    if wlan_recorded:
        entry.data[WLAN_ID] = SECOND
    before = dict(entry.data), dict(entry.options), entry.unique_id
    ha = HA([entry])
    ha.station = station

    flow, result = asyncio.run(_readd_with_install(ha))
    assert ha.entries == [entry] and entry.unique_id == SHARED_UNIQUE_ID
    assert set(network.ssh_hosts) == {IP}
    if not wlan_recorded:
        assert (result["type"], result["reason"]) == ("abort", "reinstall_station_unreadable")
        _assert_installed_for_the_entry(ha, flow, installs)
        assert (entry.data, entry.options, entry.unique_id) == before and ha.registry.reloaded == []
        assert station.files() == files and station.loaded() is None
        assert station.log("init") == ["start", "stop"] and not station.log("firewall") and not station.log("display")
        _assert_keys_only_to(network)
        return
    reason = "reinstall_entry_updated_c100x" if station.profile["model"] == "C100X" else "reinstall_entry_updated"
    assert (result["type"], result["reason"]) == ("abort", reason)
    _assert_installed_for_the_entry(ha, flow, installs)
    loaded = station.loaded()
    assert loaded is not None and loaded["device"]["stationId"] == SHARED
    assert station.config()["device"]["stationId"] == SHARED
    assert entry.data[WLAN_ID] == SECOND and ha.registry.reloaded == [entry.entry_id]
    assert (entry.data[CONF_AGENT_TOKEN], entry.data[CONF_MAINTENANCE_TOKEN]) == station.held_keys()
    _assert_keys_only_to(network, IP)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_a_reauth_reinstall_keeps_the_station_id_of_the_entry(network, tmp_path, firmware):
    station = _station(network, tmp_path, firmware, device_id=SHARED, wifi=SECOND_WIFI)
    entry = _saved_entry(SHARED_UNIQUE_ID, IP)
    entry.data[WLAN_ID] = SECOND
    ha = HA([entry])

    _flow, result = asyncio.run(ha.reauth(entry))
    assert (result["type"], result["reason"]) == ("abort", "reauth_successful")
    assert entry.unique_id == SHARED_UNIQUE_ID and station.config()["device"]["stationId"] == SHARED
    _assert_reinstalled(station)

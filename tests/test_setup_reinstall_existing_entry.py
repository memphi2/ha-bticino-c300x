"""A setup that reinstalls the agent of a station HA already has keeps one entry.

Which station a setup reached is known only after the install. When it is the
station of an existing entry, that entry gets the new keys; nothing is lost.
"""

import asyncio
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import station_flow_harness
from homeassistant.data_entry_flow import AbortFlow

from custom_components.bticino_c300x import (
    config_flow,
    config_flow_agent,
    discovery_move,
    repair_issues,
    station_identity,
)
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiAuthError,
    C300XAgentApiError,
)
from custom_components.bticino_c300x.config_flow import BticinoC300XConfigFlow
from custom_components.bticino_c300x.config_flow_identity import (
    stable_unique_id_from_setup_data,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_MAINTENANCE_TOKEN,
    CONF_REINSTALL_AGENT,
)
from custom_components.bticino_c300x.device_installer import C300XDeviceInstallError
from custom_components.bticino_c300x.device_profile import STATION_MODEL
from custom_components.bticino_c300x.device_ssh_login import SSH_UNREACHABLE
from custom_components.bticino_c300x.discovery_move import identity_proof
from custom_components.bticino_c300x.station_identity import (
    STATION_UNREADABLE,
    WRONG_STATION,
)

DEVICE = "c300x-0003504a1b2c"
# The unique id an entry gets from an agent that names its station by its fallback.
_AGENT_FALLBACK_NAME = stable_unique_id_from_setup_data({"device_id": station_identity._FALLBACK})
STATION = stable_unique_id_from_setup_data({"device_id": DEVICE})
_INSTALLED = SimpleNamespace(display_pending=False, display_kind="qt4_ondisk")


def _entry(unique_id: str, host: str, title: str = "Door") -> SimpleNamespace:
    return SimpleNamespace(
        entry_id=f"entry-{host}", title=title, unique_id=unique_id, update_listeners=[],
        data={CONF_AGENT_HOST: host, CONF_AGENT_PORT: 8080, CONF_AGENT_TOKEN: "old",
              CONF_MAINTENANCE_TOKEN: "old-too", "shared_secret": "keep"},
        options={CONF_AGENT_TOKEN: "shadow", CONF_AGENT_PORT: 8080, CONF_DEVICE_ACTIVATION_MODE: "manual"},
    )


def _setup(monkeypatch, entries, read_setup, installer=None):
    flow = BticinoC300XConfigFlow()
    # HA's own duplicate and unique id checks run against these entries.
    hass = station_flow_harness.hass(entries)
    registry = hass.config_entries
    registry.async_update_entry = Mock(side_effect=registry.async_update_entry)
    registry.async_schedule_reload = Mock(side_effect=registry.async_schedule_reload)
    station_flow_harness.attach(flow, hass)
    flow._setup_connection = {"name": "Door", CONF_AGENT_HOST: "station.example", CONF_AGENT_PORT: 8091}
    flow._setup_agent_needs_token = True

    async def adopt(*, api_token: str = "") -> None:
        flow._setup_unique_id = STATION

    flow._async_adopt_agent_unique_id = adopt
    installer = installer or AsyncMock(return_value=_INSTALLED)
    migrate = AsyncMock()
    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(config_flow, "async_install_device_agent", installer)
    monkeypatch.setattr(config_flow, "_async_probe_agent", AsyncMock(return_value="reachable"))
    monkeypatch.setattr(config_flow, "async_migrate_legacy_mqtt_for_connection", migrate)
    monkeypatch.setattr(config_flow_agent, "async_agent_setup_data", read_setup)
    result = asyncio.run(flow.async_step_agent_auth({CONF_AGENT_TOKEN: "", CONF_REINSTALL_AGENT: True}))
    return flow, result, installer.await_args.kwargs, migrate


def _assert_entry_has_the_new_keys(flow, entry, keys) -> None:
    assert entry.data == {
        CONF_AGENT_HOST: "station.example", CONF_AGENT_PORT: 8091,
        CONF_AGENT_TOKEN: keys["api_token"], CONF_MAINTENANCE_TOKEN: keys["maintenance_token"],
        "shared_secret": "keep",
    }
    # No option hides the new values; other options stay.
    assert entry.options == {CONF_DEVICE_ACTIVATION_MODE: "manual"}
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)


def test_a_reinstall_of_a_station_with_an_entry_gives_that_entry_the_new_keys(monkeypatch):
    existing = _entry(STATION, "door-old.local")
    flow, result, keys, migrate = _setup(monkeypatch, [existing], AsyncMock())
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_updated"
    assert result["description_placeholders"]["name"] == "Door"
    _assert_entry_has_the_new_keys(flow, existing, keys)
    assert existing.unique_id == STATION
    migrate.assert_not_called()


class _Network:
    """Names, addresses and the agents answering identity proofs on them.

    A proof request carries a nonce only; the station answers with the HMAC
    keyed by the keys it holds, over the address it was reached on.
    """

    def __init__(self, monkeypatch, names, agents):
        self.names, self.agents, self.proofs = names, agents, []

        def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
            if host not in self.names:
                raise socket.gaierror(socket.EAI_NONAME, "unknown")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (self.names[host], 0))]

        async def request_proof(_hass, host, port, nonce):
            self.proofs.append((host, port))
            agent = self.agents.get((host, port))
            if agent is None:
                return 0, None
            device, token = agent()
            return 200, {"ok": True, "id": device, "proof": identity_proof(token, device, host, port, nonce)}

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr(discovery_move, "_async_request_proof", request_proof)


def _station_holding(keys):
    """The station after the install: it holds the access key it was given."""
    return lambda: (DEVICE, keys["api_token"])


@pytest.mark.parametrize("host", ["door.local", "192.0.2.10"])
def test_an_entry_under_its_address_counts_when_that_address_proves_the_station(monkeypatch, host):
    existing = _entry(f"bticino_c300x:{host}:8080", host)
    keys: dict = {}
    network = _Network(monkeypatch, {"door.local": "192.0.2.10", "station.example": "192.0.2.10"},
                       {("192.0.2.10", 8091): lambda: _station_holding(keys)()})
    read_setup = AsyncMock(return_value={"device_id": DEVICE})

    def install(*_args, **kwargs):
        keys.update(kwargs)
        return _INSTALLED

    flow, result, written, _ = _setup(monkeypatch, [existing], read_setup, AsyncMock(side_effect=install))
    assert result["reason"] == "reinstall_entry_updated"
    # The names resolved to the IPv4 the agent sees, the port it now listens
    # on: the setup's address proved the station, then the saved one.
    assert network.proofs == [("192.0.2.10", 8091), ("192.0.2.10", 8091)]
    # No key went to the saved address: the only keyed request was the setup's own.
    assert {call.args[1][CONF_AGENT_HOST] for call in read_setup.await_args_list} <= {"station.example"}
    _assert_entry_has_the_new_keys(flow, existing, written)
    assert existing.unique_id == STATION


@pytest.mark.parametrize(("host", "agent"), [
    # Another machine at the saved address: no proof, or a wrong one.
    ("door.local", None),
    ("door.local", lambda: (DEVICE, "x" * 43)),
    ("door.local", lambda: ("c300x-0003504affff", "y" * 43)),
    # An IPv6 address or a name without IPv4 cannot be proven: a new entry, no key sent.
    ("fd00::5", None),
    ("gone.local", None),
])
def test_an_unproven_address_gets_no_key_and_keeps_its_entry(monkeypatch, host, agent):
    other = _entry(f"bticino_c300x:{host}:8080", host, title="Other")
    before = (dict(other.data), dict(other.options), other.unique_id)
    keys: dict = {}
    # The station at the setup's address proves itself.
    agents = {("192.0.2.30", 8091): lambda: _station_holding(keys)()}
    if agent:
        agents[("192.0.2.10", 8091)] = agent
    network = _Network(monkeypatch, {"door.local": "192.0.2.10", "station.example": "192.0.2.30"}, agents)
    read_setup = AsyncMock(return_value={"device_id": DEVICE})

    def install(*_args, **kwargs):
        keys.update(kwargs)
        return _INSTALLED

    flow, result, keys, migrate = _setup(monkeypatch, [other], read_setup, AsyncMock(side_effect=install))
    assert result["step_id"] == "user_features"
    assert (other.data, other.options, other.unique_id) == before
    flow.hass.config_entries.async_update_entry.assert_not_called()
    assert network.proofs == ([("192.0.2.30", 8091), ("192.0.2.10", 8091)] if host == "door.local" else [])
    assert {call.args[1][CONF_AGENT_HOST] for call in read_setup.await_args_list} <= {"station.example"}
    assert flow._setup_connection[CONF_AGENT_TOKEN] == keys["api_token"]
    migrate.assert_awaited_once()


def test_the_entry_of_another_station_is_left_alone(monkeypatch):
    other = _entry("bticino_c300x:other.local:8080", "other.local", title="Other")
    before = (dict(other.data), dict(other.options), other.unique_id)
    _Network(monkeypatch, {"other.local": "192.0.2.20"}, {})
    flow, result, keys, migrate = _setup(
        monkeypatch, [other], AsyncMock(side_effect=C300XAgentApiAuthError()),
    )
    assert result["step_id"] == "user_features"
    assert (other.data, other.options, other.unique_id) == before
    flow.hass.config_entries.async_update_entry.assert_not_called()
    assert flow._setup_connection[CONF_AGENT_TOKEN] == keys["api_token"]
    migrate.assert_awaited_once()


def test_keys_a_failed_install_left_on_the_station_are_kept(monkeypatch):
    existing = _entry(STATION, "door-old.local")
    failure = C300XDeviceInstallError("device_install_verify_failed")
    # The configuration with the new keys was written; a later step failed.
    failure.keys_written = True
    installer = AsyncMock(side_effect=[failure, _INSTALLED])
    asked = []

    async def read_setup(_hass, connection, *, api_token=""):
        asked.append((connection[CONF_AGENT_HOST], api_token))
        return {"device_id": DEVICE}

    flow, result, keys, _ = _setup(monkeypatch, [existing], read_setup, installer)
    # The failure is shown; the entry of the station has the keys at once.
    assert result["step_id"] == "bootstrap_install"
    assert result["errors"] == {"base": "device_install_verify_failed"}
    assert asked == [("station.example", keys["api_token"])]
    _assert_entry_has_the_new_keys(flow, existing, keys)
    # The entry now has the setup's address. It is the station this setup
    # installs, not a duplicate: the retry runs the install again and writes
    # the same keys, so nothing on the station changes hands.
    result = asyncio.run(flow.async_step_bootstrap_install({}))
    assert installer.await_count == 2
    assert installer.await_args.kwargs == keys
    assert result["reason"] == "reinstall_entry_updated"
    assert existing.data[CONF_AGENT_TOKEN] == keys["api_token"]


def test_an_entry_of_the_same_address_still_stops_a_new_setup_before_any_install(monkeypatch):
    """Only the entry this setup handed its keys to is exempt from the duplicate check."""
    same = _entry("bticino_c300x:elsewhere:8080", "station.example")
    same.data[CONF_AGENT_PORT] = 8091
    same.options = {}
    installer = AsyncMock(return_value=_INSTALLED)
    with pytest.raises(AbortFlow, match="already_configured"):
        _setup(monkeypatch, [same], AsyncMock(), installer)
    installer.assert_not_called()


def test_keys_of_a_failed_install_that_wrote_none_are_not_reused(monkeypatch):
    installer = AsyncMock(side_effect=[C300XDeviceInstallError("ssh_login_refused"), _INSTALLED])
    read_setup = AsyncMock()
    flow, result, first, _ = _setup(monkeypatch, [], read_setup, installer)
    assert result["errors"] == {"base": "ssh_login_refused"}
    read_setup.assert_not_called()
    asyncio.run(flow.async_step_bootstrap_install({}))
    assert installer.await_args.kwargs["api_token"] != first["api_token"]


# 3.0.6: the install ran its display step and the Qt 5 display failed it. The
# agent runs with the new keys; the entry records the owed step for the core
# Repair, as a reauth reinstall does, and keeps a full patch already owed.
@pytest.mark.parametrize("owed,expected", [(None, False), (False, False), (True, True)])
def test_a_reinstall_on_3_0_6_with_a_failed_display_step_records_it_in_the_entry(monkeypatch, owed, expected):
    existing = _entry(STATION, "door-old.local")
    if owed is not None:
        existing.data[CONF_DISPLAY_FOLLOWUP_PENDING] = owed
    installed = SimpleNamespace(display_pending=True, display_kind="qt5_rcc")
    flow, result, keys, _ = _setup(monkeypatch, [existing], AsyncMock(), AsyncMock(return_value=installed))
    assert result["reason"] == "reinstall_entry_updated"
    assert existing.data.pop(CONF_DISPLAY_FOLLOWUP_PENDING) is expected
    _assert_entry_has_the_new_keys(flow, existing, keys)


@pytest.mark.parametrize("kind", ["qt4_ondisk", "qt5_rcc", "qt5_ondisk"])
def test_a_reinstall_without_an_owed_display_step_leaves_the_record_alone(monkeypatch, kind):
    existing = _entry(STATION, "door-old.local")
    existing.data[CONF_DISPLAY_FOLLOWUP_PENDING] = True
    installed = SimpleNamespace(display_pending=False, display_kind=kind)
    flow, result, keys, _ = _setup(monkeypatch, [existing], AsyncMock(), AsyncMock(return_value=installed))
    assert result["reason"] == "reinstall_entry_updated"
    # A step owed from before stays owed; this install did not run it.
    assert existing.data.pop(CONF_DISPLAY_FOLLOWUP_PENDING) is True
    _assert_entry_has_the_new_keys(flow, existing, keys)


def _setup_at_the_entry_address(monkeypatch, entries, probes, installer=None):
    """A new setup typed with the address an existing entry has; the agent probe answers ``probes``."""
    flow = BticinoC300XConfigFlow()
    hass = station_flow_harness.hass(entries)
    registry = hass.config_entries
    registry.async_update_entry = Mock(side_effect=registry.async_update_entry)
    registry.async_schedule_reload = Mock(side_effect=registry.async_schedule_reload)
    station_flow_harness.attach(flow, hass)

    async def no_read(*, api_token: str = "") -> None:
        pytest.fail("the reinstall for the entry depends on no read of the new agent")

    flow._async_adopt_agent_unique_id = no_read
    installer = installer or AsyncMock(return_value=_INSTALLED)
    probe = AsyncMock(side_effect=probes)
    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(config_flow, "async_install_device_agent", installer)
    monkeypatch.setattr(config_flow, "_async_probe_agent", probe)
    monkeypatch.setattr(config_flow, "async_migrate_legacy_mqtt_for_connection", AsyncMock())
    monkeypatch.setattr(config_flow_agent, "async_agent_setup_data", AsyncMock(side_effect=C300XAgentApiError()))
    return flow, installer, probe


_AT_THE_ENTRY = {"name": "Door", CONF_AGENT_HOST: "station.example", CONF_AGENT_PORT: 8080}


def _install_for_the_entry(flow):
    assert asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))["step_id"] == "agent_missing_entry"
    return asyncio.run(flow.async_step_agent_missing_entry({config_flow.CONF_BOOTSTRAP_INSTALL_AGENT: True}))


def test_a_reflashed_station_at_the_entry_address_gets_its_agent_through_the_setup(monkeypatch):
    """A reflash removed the agent: the setup at the same address installs it for the entry.

    The station's agent port may time out (the stock firewall drops it) or
    refuse: the probe finds no agent either way. The install proves over
    SSH, before it writes, that the station is the entry's; the entry gets
    the keys without any read of the new agent.
    """
    existing = _entry(STATION, "station.example")
    flow, installer, probes = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"])

    result = _install_for_the_entry(flow)
    installer.assert_awaited_once()
    request = installer.await_args.args[0]
    assert (request.station_id, request.require_station, request.c100x_confirmed) == (STATION, True, True)
    # The confirmation of the entry's setup holds for its station only, not for the flow.
    assert flow._c100x_confirmed is False
    keys = installer.await_args.kwargs
    assert result["type"] == "abort" and result["reason"] == "reinstall_entry_updated"
    assert existing.data[CONF_AGENT_TOKEN] == keys["api_token"]
    assert existing.data[CONF_MAINTENANCE_TOKEN] == keys["maintenance_token"]
    assert existing.unique_id == STATION
    assert flow.hass.config_entries.async_schedule_reload.call_args_list[-1].args == (existing.entry_id,)
    assert probes.await_count == 1


@pytest.mark.parametrize(("reason", "abort"), [
    (WRONG_STATION, "address_of_another_station"),
    (SSH_UNREACHABLE, "reinstall_ssh_unreachable"),
    (STATION_UNREADABLE, "reinstall_station_unreadable"),
])
def test_an_install_for_the_entry_that_stops_before_writing_names_why(monkeypatch, reason, abort):
    existing = _entry(STATION, "station.example")
    before = (dict(existing.data), dict(existing.options), existing.unique_id)
    installer = AsyncMock(side_effect=C300XDeviceInstallError(reason))
    flow, _, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"], installer)
    result = _install_for_the_entry(flow)
    assert (result["type"], result["reason"]) == ("abort", abort)
    assert result["description_placeholders"]["name"] == "Door"
    assert (existing.data, existing.options, existing.unique_id) == before
    assert flow.hass.config_entries.entries == [existing]


def test_the_install_form_for_the_entry_names_it_and_what_the_install_does(monkeypatch):
    existing = _entry(STATION, "station.example", title="Front door")
    flow, installer, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"])
    form = asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))
    assert (form["type"], form["step_id"]) == ("form", "agent_missing_entry")
    assert form["description_placeholders"]["name"] == "Front door"
    assert set(form["data_schema"].schema) == {config_flow.CONF_BOOTSTRAP_INSTALL_AGENT}
    installer.assert_not_called()


def test_a_new_setup_without_an_agent_keeps_the_general_form(monkeypatch):
    flow, installer, _ = _setup_at_the_entry_address(monkeypatch, [], ["missing"])
    form = asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))
    assert (form["type"], form["step_id"]) == ("form", "agent_missing")
    assert "name" not in form["description_placeholders"]


# What each language says the install for the entry needs and does.
_ENTRY_INSTALL_TEXT = {
    "strings.json": ("SSH root access", "Before anything is written", "keeps its devices"),
    "translations/en.json": ("SSH root access", "Before anything is written", "keeps its devices"),
    "translations/de.json": ("SSH-Root-Zugriff", "Bevor etwas geschrieben wird", "behält seine Geräte"),
    "translations/es.json": ("acceso root por SSH", "Antes de escribir nada", "conserva sus dispositivos"),
    "translations/fr.json": ("accès root SSH", "Avant toute écriture", "garde ses appareils"),
    "translations/it.json": ("accesso root SSH", "Prima di scrivere qualsiasi cosa", "mantiene i suoi dispositivi"),
}


@pytest.mark.parametrize("name", sorted(_ENTRY_INSTALL_TEXT))
def test_the_install_form_for_the_entry_says_what_install_does(name):
    """Continuing without the install only ends the setup: no text offers a manual agent."""
    steps = json.loads((_TEXTS / name).read_text(encoding="utf-8"))["config"]["step"]
    step = steps["agent_missing_entry"]
    assert step["data"] == steps["agent_missing"]["data"]
    text = step["description"]
    assert "{name}" in text and "{model}" in text
    for part in _ENTRY_INSTALL_TEXT[name]:
        assert part in text, part
    lowered = text.lower()
    # The general form's way to a manually installed agent does not apply,
    # and no rooting tool is named.
    assert not any(word in lowered for word in ("manual", "manuell", "manuel", "tool", "werkzeug", "outil", "herramienta", "strumento"))


def test_a_setup_whose_entry_was_removed_while_its_form_was_open_installs_nothing(monkeypatch):
    """The install was for that entry only: no new setup, no Classe 100X confirmation taken over."""
    existing = _entry(STATION, "station.example")
    flow, installer, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"])
    assert asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))["step_id"] == "agent_missing_entry"
    asyncio.run(flow.hass.config_entries.async_remove(existing.entry_id))
    with pytest.raises(AbortFlow, match="reinstall_entry_removed"):
        asyncio.run(flow.async_step_agent_missing_entry({config_flow.CONF_BOOTSTRAP_INSTALL_AGENT: True}))
    installer.assert_not_called()
    assert flow._c100x_confirmed is False


def test_a_retry_after_the_entry_was_removed_installs_nothing(monkeypatch):
    existing = _entry(STATION, "station.example")
    installer = AsyncMock(side_effect=[C300XDeviceInstallError("ssh_login_refused"), _INSTALLED])
    flow, _, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"], installer)
    assert _install_for_the_entry(flow)["errors"] == {"base": "ssh_login_refused"}
    asyncio.run(flow.hass.config_entries.async_remove(existing.entry_id))
    with pytest.raises(AbortFlow, match="reinstall_entry_removed"):
        asyncio.run(flow.async_step_bootstrap_install({}))
    assert installer.await_count == 1


def test_keys_a_failed_install_for_the_entry_wrote_go_to_that_entry(monkeypatch):
    """Written after the station was proven: no read of the new agent is needed."""
    existing = _entry(STATION, "station.example")
    failure = C300XDeviceInstallError("device_install_verify_failed")
    failure.keys_written = True
    flow, installer, _ = _setup_at_the_entry_address(
        monkeypatch, [existing], ["missing"], AsyncMock(side_effect=[failure, _INSTALLED]),
    )
    result = _install_for_the_entry(flow)
    keys = installer.await_args.kwargs
    assert result["step_id"] == "bootstrap_install"
    assert result["errors"] == {"base": "device_install_verify_failed"}
    assert existing.data[CONF_AGENT_TOKEN] == keys["api_token"]
    # The retry writes the same keys and ends at the entry.
    result = asyncio.run(flow.async_step_bootstrap_install({}))
    assert installer.await_args.kwargs == keys
    assert result["reason"] == "reinstall_entry_updated"
    assert existing.data[CONF_MAINTENANCE_TOKEN] == keys["maintenance_token"]


@pytest.mark.parametrize("unique_id", [
    "bticino_c300x:station.example:8080", None, "",
    # The agent's fallback name, for a station without a MAC address or host
    # name: no station fact can prove it, so an install could never pass.
    _AGENT_FALLBACK_NAME,
])
def test_an_entry_under_its_address_is_not_reinstalled_by_a_new_setup(monkeypatch, unique_id):
    """Its station has no name to prove: the setup stays already configured, before any SSH login."""
    existing = _entry(unique_id, "station.example")
    existing.source = "user"
    flow, installer, probes = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"])
    with pytest.raises(AbortFlow, match="already_configured"):
        asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))
    installer.assert_not_called()
    probes.assert_not_called()


def test_a_setup_at_the_entry_address_without_the_install_stays_already_configured(monkeypatch):
    existing = _entry(STATION, "station.example")
    flow, installer, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"])
    assert asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))["step_id"] == "agent_missing_entry"
    result = asyncio.run(flow.async_step_agent_missing_entry({config_flow.CONF_BOOTSTRAP_INSTALL_AGENT: False}))
    assert result["type"] == "abort" and result["reason"] == "already_configured"
    installer.assert_not_called()


@pytest.mark.parametrize("probe", ["reachable", "auth_required"])
def test_a_station_whose_agent_answers_at_the_entry_address_stays_already_configured(monkeypatch, probe):
    existing = _entry(STATION, "station.example")
    flow, installer, probes = _setup_at_the_entry_address(monkeypatch, [existing], [probe])
    with pytest.raises(AbortFlow, match="already_configured"):
        asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))
    installer.assert_not_called()
    assert probes.await_count == 1
    flow.hass.config_entries.async_update_entry.assert_not_called()


_TEXTS = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
# How each language names the Reconfigure action of an entry, and the removal
# it allows only for a replaced station.
_ANOTHER_STATION_WAY_OUT = {
    "strings.json": ("**Reconfigure**", "Remove that entry only if its station was replaced."),
    "translations/en.json": ("**Reconfigure**", "Remove that entry only if its station was replaced."),
    "translations/de.json": ("**Neu konfigurieren**", "Entferne den Eintrag nur, wenn seine Station ersetzt wurde."),
    "translations/es.json": ("**Reconfigurar**", "Elimina esa entrada solo si su estación se ha sustituido."),
    "translations/fr.json": ("**Reconfigurer**", "Ne supprimez cette entrée que si sa station a été remplacée."),
    "translations/it.json": ("**Riconfigura**", "Rimuovi quella voce solo se la sua stazione è stata sostituita."),
}


@pytest.mark.parametrize("name", sorted(_ANOTHER_STATION_WAY_OUT))
def test_another_station_at_the_entry_address_points_to_reconfigure_before_any_removal(name):
    """Two stations are supported: the entry's station may only have moved (DHCP).

    The text sends the user to Reconfigure on that entry for a new address and
    allows the removal only for a replaced station; it never asks to remove
    the entry outright.
    """
    text = json.loads((_TEXTS / name).read_text(encoding="utf-8"))["config"]["abort"]["address_of_another_station"]
    reconfigure, removal = _ANOTHER_STATION_WAY_OUT[name]
    assert "{name}" in text and "{model}" in text
    assert reconfigure in text and removal in text
    assert text.index(reconfigure) < text.index(removal)
    if name.endswith("de.json"):
        # The model is "der {model}"; the user is addressed with "du".
        assert "der {model} von {name}" in text and " Sie " not in text and "trag sie" in text


_DOCS = Path(__file__).resolve().parents[1] / "docs"


@pytest.mark.parametrize(("stored", "model", "login"), [
    ("C300X", "C300X", "C300X"),
    ("C100X", "C100X", "C100X"),
    # The entry never named its model: the text keeps the C300X one, as
    # reconfigure does, and the installer tries both factory logins.
    (None, "C300X", ""),
])
def test_the_reinstall_names_the_model_of_the_entry_and_logs_in_as_it(monkeypatch, stored, model, login):
    """The agent is missing, so only the entry knows the model.

    The form names it, so the checkbox reads as the Repair for a replaced
    call routing and the troubleshooting page quote it; the install tries
    that model's factory login, and its refusal names the model as well.
    """
    existing = _entry(STATION, "station.example")
    if stored is not None:
        existing.data[STATION_MODEL] = stored
    installer = AsyncMock(side_effect=C300XDeviceInstallError(WRONG_STATION))
    flow, _, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"], installer)
    form = asyncio.run(flow.async_step_user(dict(_AT_THE_ENTRY)))
    assert form["description_placeholders"]["model"] == model

    result = asyncio.run(flow.async_step_agent_missing_entry({config_flow.CONF_BOOTSTRAP_INSTALL_AGENT: True}))
    assert installer.await_args.args[0].device_model == login
    assert result["reason"] == "address_of_another_station"
    assert result["description_placeholders"]["model"] == model

    if stored is None:
        return
    # Every text that sends the user to the reinstall names the checkbox as the form renders it.
    for name in _ANOTHER_STATION_WAY_OUT:
        texts = json.loads((_TEXTS / name).read_text(encoding="utf-8"))
        label = texts["config"]["step"]["agent_missing_entry"]["data"]["bootstrap_install_agent"].replace(
            "{model}", model,
        )
        issues = texts["issues"]
        assert f"**{label}**" in issues["foreign_active_route"]["description"].replace("{model}", model), name
        for path, text in (
            ("exceptions/foreign_active_route", texts["exceptions"]["foreign_active_route"]["message"]),
            ("device_user_required", issues["device_user_required"]["fix_flow"]["error"]["foreign_active_route"]),
            ("media_setup_repair_required",
             issues["media_setup_repair_required"]["fix_flow"]["error"]["foreign_active_route"]),
        ):
            assert label in text.replace("{model}", model), (name, path)
    texts = json.loads((_TEXTS / "strings.json").read_text(encoding="utf-8"))
    label = texts["config"]["step"]["agent_missing_entry"]["data"]["bootstrap_install_agent"].replace("{model}", model)
    page = _DOCS / f"classe-{model[1:4]}x" / "4-troubleshooting.md"
    assert f"**{label}**" in " ".join(page.read_text(encoding="utf-8").split())


@pytest.mark.parametrize(("kind", "pages", "owed"), [
    # C300X 1.7.19 / 2.0.2 and 3.0.6 with the Display patch on.
    ("qt4_ondisk", True, True),
    ("qt5_rcc", True, True),
    # Display patch off, or never chosen: the install's core step is all.
    ("qt4_ondisk", False, None),
    ("qt4_ondisk", None, None),
    # C100X: its pages come with their own activation, not the C300X Repair.
    ("qt5_ondisk", True, None),
])
def test_a_reinstall_for_an_entry_with_display_pages_raises_the_display_repair(monkeypatch, kind, pages, owed):
    """The setup install runs only the core display step; a reflash took the pages.

    After the reload the new agent reports the core hook patched and the
    pages missing. Nothing applies the Display setting at that start (no
    setting mark) and the bundle is current (no agent update), so the entry
    records the display follow-up and the core Repair brings the pages back.
    """
    existing = _entry(STATION, "station.example")
    if pages is not None:
        existing.options[CONF_DEVICE_UI_ENABLED] = pages
    installed = SimpleNamespace(display_pending=False, display_kind=kind)
    flow, _, _ = _setup_at_the_entry_address(monkeypatch, [existing], ["missing"], AsyncMock(return_value=installed))
    # The C100X end of the setup says how its pages come back (Activate display pages).
    reason = "reinstall_entry_updated_c100x" if kind == "qt5_ondisk" else "reinstall_entry_updated"
    assert _install_for_the_entry(flow)["reason"] == reason
    assert existing.data.get(CONF_DISPLAY_FOLLOWUP_PENDING) is owed
    assert CONF_DISPLAY_SETTING_PENDING not in existing.data

    create, delete = Mock(), Mock()
    monkeypatch.setattr(repair_issues, "_entry_media_enabled", lambda entry: True)
    monkeypatch.setattr(repair_issues, "_create_issue", create)
    monkeypatch.setattr(repair_issues, "async_delete_repair_issue", delete)
    existing.runtime_data = SimpleNamespace(
        capabilities={"maintenance": {"supported": True, "qml_core_patch": True}},
        qml_patch_status={"core_state": "patched", "core_patched": True, "patched": False, "state": "original"},
        diagnostics=SimpleNamespace(qml_patch_diagnostics=SimpleNamespace(last_error=None)),
    )
    repair_issues._sync_device_core_qml_hook_issue(SimpleNamespace(), existing)
    if owed:
        create.assert_called_once()
        assert create.call_args.kwargs["translation_key"] == "device_display_followup_pending"
    else:
        create.assert_not_called()


# What an update failure alone would say: the reinstall for a reflashed
# station also raises the display follow-up Repair, where nothing failed.
_UPDATE_FAILURE_ONLY = {
    "strings.json": ("after the update", "did not succeed", "left undone"),
    "translations/en.json": ("after the update", "did not succeed", "left undone"),
    "translations/de.json": ("nach dem Update", "nicht erfolgreich", "offen gelassen"),
    "translations/es.json": ("tras la actualización", "no han tenido éxito", "dejó sin hacer"),
    "translations/fr.json": ("après la mise à jour", "n'ont pas abouti", "laissées en suspens"),
    "translations/it.json": ("dopo l'aggiornamento", "non sono riusciti", "lasciati in sospeso"),
}


@pytest.mark.parametrize("name", sorted(_UPDATE_FAILURE_ONLY))
def test_the_display_follow_up_repair_fits_an_update_and_a_reinstall(name):
    repair = json.loads((_TEXTS / name).read_text(encoding="utf-8"))["issues"]["device_display_followup_pending"]
    text = repair["title"] + " " + repair["fix_flow"]["step"]["confirm"]["description"]
    for claim in _UPDATE_FAILURE_ONLY[name]:
        assert claim not in text, claim
    if name == "strings.json":
        # The docs quote the title as the user sees it after the station name.
        page = " ".join((_DOCS / "classe-300x" / "4-troubleshooting.md").read_text(encoding="utf-8").split())
        assert f"**{repair['title'].removeprefix('{entry_title}: ')}**" in page

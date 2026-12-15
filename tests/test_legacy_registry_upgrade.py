"""A current agent replacing a USB-derived HA identity, without an install flow."""

import asyncio
import hmac
import json
import re
from ipaddress import IPv4Address
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from homeassistant import config_entries as ce
from homeassistant import loader
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.bticino_c300x import (
    agent_update,
    call_sync,
    config_flow,
    config_flow_auth,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.discovery import C300X_ZEROCONF_TYPE
from custom_components.bticino_c300x.identity import station_id_known
from custom_components.bticino_c300x.runtime_manager import C300XRuntimeManager
from tests.test_api import _FakeResponse
from tests.test_identity_migration_registries import _entry, _hass

USB = "c300x-000350810210"
WLAN = "c300x-001122334455"
HOST, PORT = "192.0.2.41", 8091
TOKEN = "fixture-per-entry-api-credential-" + "0" * 24
HASH = "sha256:" + "a" * 64
BUNDLE = {"agent_version": "3.3.0", "api_version": "2", "bundle_hash": HASH}
UNITS = {"default_unit": "20", "units": [
    {"id": "20", "where": "20#2", "name": "Front", "default": True},
    {"id": "21", "where": "21", "name": "Side"},
]}


class Station:
    """Only these reads of the configured endpoint exist; no SSH or device actions."""

    def __init__(self):
        self.version, self.bundle_hash, self.api_version = "3.3.0", HASH, "2"
        self.station_id = self.proof_id = WLAN
        self.token, self.signed_host = TOKEN, HOST
        self.bearer, self.proof = TOKEN, "signed"
        self.nonces = []
        self.reads = []
        self.after_units = lambda: None
        self.units = UNITS

    def request(self, method, url, **kwargs):
        parts = urlsplit(url)
        assert (parts.hostname, parts.port) == (HOST, PORT)
        path = parts.path.removeprefix("/api/v1/")
        headers = kwargs.get("headers", {})
        self.reads.append(path)
        if path == "health":
            assert method == "GET" and not headers and kwargs["allow_redirects"] is False
            data = {"ok": True, "agent": "native-c", "version": self.version}
        elif path == "identity/proof":
            assert method == "POST" and not headers and kwargs["allow_redirects"] is False
            body = kwargs["json"]
            assert set(body) == {"nonce"} and re.fullmatch("[0-9a-f]{64}", nonce := body["nonce"])
            assert nonce not in self.nonces
            self.nonces.append(nonce)
            if self.proof == "unreachable":
                raise TimeoutError
            if self.proof == "unavailable":  # http_identity.c: api.noAuth or an API key under 32 characters
                return _FakeResponse(status=404, text='{"ok":false,"error":"identity_proof_unavailable"}')
            msg = f"c300x-identity-v1\n{self.proof_id}\n{self.signed_host}:{PORT}\n{nonce}"
            data = {"ok": True, "id": self.proof_id,
                    "proof": hmac.digest(self.token.encode(), msg.encode(), "sha256").hex()}
        else:
            assert method == "GET" and headers["Authorization"] == f"Bearer {self.bearer}"
            if path == "outdoor-units":
                self.after_units()
            data = {
                "capabilities": {
                    "agent": {"version": self.version, "bundle_hash": self.bundle_hash, "self_update_supported": True},
                    "api_version": self.api_version, "device": {"id": self.station_id, "model": "C300X"},
                    "capabilities": {"outdoor_units": True, "calls": True},
                },
                "outdoor-units": self.units, "calls": {"calls": []},
                "events/subscriptions": {"subscriptions": []},
            }[path]
        return _FakeResponse(text=json.dumps(data))


@pytest.fixture
def station(monkeypatch):
    endpoint = Station()
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda _: endpoint)
    monkeypatch.setattr(config_flow_auth, "async_get_clientsession", lambda _: endpoint)
    monkeypatch.setattr(agent_update, "async_load_packaged_bundle_metadata", AsyncMock(return_value=BUNDLE))
    return endpoint


async def sync(hass, entry):
    manager = C300XRuntimeManager(hass, entry)
    manager.api = manager._build_agent_api()
    await manager.async_validate_agent()
    # The product's own runtime data, as async_setup stores it between these two steps.
    manager.unregister_webhook = manager.unregister_event_webhook = lambda: None
    manager._store_runtime_data()
    await manager.async_sync_calls()
    return manager


def legacy_entry(hass, stored):
    data = {"agent_host": HOST, "agent_port": PORT, "agent_token": TOKEN}
    if stored:
        data["station_id"] = stored
    entry = _entry(hass, data, 2 if stored else 1)
    hass.config_entries.async_update_entry(entry, unique_id=USB.replace("-", ""))
    return entry


async def announce(hass):
    await (await loader.async_get_integration(hass, DOMAIN)).async_get_platform("config_flow")
    ip = IPv4Address(HOST)
    info = ZeroconfServiceInfo(
        ip_address=ip, ip_addresses=[ip], port=PORT, hostname="station.local.", type=C300X_ZEROCONF_TYPE,
        name="Fixture." + C300X_ZEROCONF_TYPE, properties={"id": WLAN, "model": "C300X"},
    )
    return await hass.config_entries.flow.async_init(DOMAIN, context={
        "source": ce.SOURCE_ZEROCONF,
        "discovery_key": ce.DiscoveryKey(domain="zeroconf", key=(info.type, info.name), version=1),
    }, data=info)


@pytest.mark.parametrize("stored", [None, USB, WLAN], ids=["3.0", "3.1-3.2", "already-migrated-entities"])
def test_current_agent_preserves_entry_entities_discovery_and_reauth(tmp_path, station, monkeypatch, stored):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, stored)
            old = stored or entry.entry_id
            dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, old)})
            entities = er.async_get(hass)
            camera = entities.async_get_or_create("camera", DOMAIN, f"{old}_doorbell_camera", config_entry=entry,
                                                  device_id=dev.id, suggested_object_id="owner_front")
            camera = entities.async_update_entity(camera.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
            await sync(hass, entry)
            assert hass.config_entries.async_entries(DOMAIN) == [entry]
            assert hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, WLAN.replace("-", "")) is entry
            assert hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, USB.replace("-", "")) is None
            assert entry.data["station_id"] == WLAN
            assert station.nonces
            assert station.reads[:station.reads.index("capabilities")] == ["health", *(["identity/proof"] * len(station.nonces))]
            row = entities.async_get(camera.entity_id)
            assert (row.id, row.unique_id, row.device_id, row.disabled_by) == (
                camera.id, f"{WLAN}_doorbell_camera", dev.id, er.RegistryEntryDisabler.USER,
            )
            station.reads.clear()
            await sync(hass, entry)
            assert "identity/proof" not in station.reads
            # Use HA's persisted unique-id indices, not just the in-memory object.
            entry_id = entry.entry_id
        finally:
            await hass.async_stop(force=True)
        hass = await _hass(tmp_path)
        try:
            entry, = hass.config_entries.async_entries(DOMAIN)
            assert entry.entry_id == entry_id and er.async_get(hass).async_get(camera.entity_id).id == camera.id
            assert (await announce(hass))["reason"] == "already_configured"
            assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
            monkeypatch.setattr(ce.ConfigEntries, "async_reload", AsyncMock(return_value=True))
            auth = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": ce.SOURCE_REAUTH, "entry_id": entry_id}, data=dict(entry.data),
            )
            auth = await hass.config_entries.flow.async_configure(auth["flow_id"], {"agent_token": TOKEN})
            assert auth["reason"] == "reauth_successful" and hass.config_entries.async_entries(DOMAIN) == [entry]
            await hass.async_block_till_done()
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())


def test_announcement_waiting_for_auth_is_closed_by_proven_migration(tmp_path, station, monkeypatch):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, USB)
            monkeypatch.setattr(config_flow, "_async_probe_agent", AsyncMock(return_value="auth_required"))
            pending = await announce(hass)
            assert pending["step_id"] == "agent_auth"
            await sync(hass, entry)
            assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
            assert (await announce(hass))["reason"] == "already_configured"
            assert hass.config_entries.async_entries(DOMAIN) == [entry]
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())


@pytest.mark.parametrize("mismatch", ["version", "hash", "api", "no_hash", "no_units"])
def test_incomplete_or_different_bundle_never_rekeys(tmp_path, station, mismatch):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, None)
            if mismatch == "version":
                station.version = "3.2.3"
                station.station_id = station.proof_id = USB
            elif mismatch == "hash":
                station.bundle_hash = "sha256:" + "b" * 64
            elif mismatch == "api":
                station.api_version = "3"
            elif mismatch == "no_hash":
                station.bundle_hash = ""
            else:
                station.units = {"default_unit": None, "units": []}
            manager = await sync(hass, entry)
            assert manager.agent_update_state.update_required is (mismatch != "no_units")
            if mismatch == "version":
                assert "identity/proof" not in station.reads
            assert entry.version == 1 and "station_id" not in entry.data
            assert entry.unique_id == USB.replace("-", "")
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())


OTHER = "c300x-112233445566"
UNPROVEN = [(why, stored) for why in (
    "no_auth", "short_key", "unreachable", "wrong_key", "other_address", "token_shared", "uid_taken", "stored_taken",
    "endpoint_shared",
) for stored in (None, USB)] + [("no_auth", WLAN), ("conflicting_old_station", OTHER)]


def unproven(hass, entry, station, why):
    """Make the station or the registry withhold the proof; return the second entry, if any."""
    if why == "no_auth":
        station.proof = "unavailable"
    elif why == "short_key":
        station.proof = station.bearer = "unavailable"
        hass.config_entries.async_update_entry(entry, data={**entry.data, "agent_token": "unavailable"})
    elif why == "unreachable":
        station.proof = "unreachable"
    elif why == "wrong_key":
        station.token = "unrelated-fixture-key"
    elif why == "other_address":  # Address or port translation: the station signs another endpoint.
        station.signed_host = "192.0.2.42"
    elif why != "conflicting_old_station":
        other = _entry(hass, {"agent_host": "192.0.2.42", "agent_port": PORT, "agent_token": "unrelated"}, 2)
        hass.config_entries.async_update_entry(
            other, unique_id=WLAN.replace("-", "") if why == "uid_taken" else "other",
            data={**other.data, "station_id": WLAN if why == "stored_taken" else "another"},
            options={"agent_token": TOKEN} if why == "token_shared" else (
                {"agent_host": HOST} if why == "endpoint_shared" else {}
            ),
        )
        return other
    return None


@pytest.mark.parametrize(("why", "stored"), UNPROVEN, ids=[f"{why}-{stored or '3.0'}" for why, stored in UNPROVEN])
def test_unproven_owner_sets_up_under_its_old_name_and_never_takes_the_reported_one(tmp_path, station, why, stored):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, stored)
            other = unproven(hass, entry, station, why)
            connection = {key: entry.data[key] for key in ("agent_host", "agent_port", "agent_token")}
            second = other and (other.unique_id, dict(other.data), dict(other.options))
            old, kept = stored or entry.entry_id, stored or USB
            devices, entities = dr.async_get(hass), er.async_get(hass)
            dev = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, old)})
            camera = entities.async_get_or_create(
                "camera", DOMAIN, f"{old}_doorbell_camera", config_entry=entry, device_id=dev.id,
            )
            manager = await sync(hass, entry)
            # Health and the nonce-only proof route, then the ordinary authenticated setup of the saved host.
            before_setup = station.reads[:station.reads.index("capabilities")]
            assert before_setup[0] == "health" and set(before_setup[1:]) == {"identity/proof"} and len(before_setup) <= 3
            assert manager.capabilities and manager.agent_update_state.update_required is False
            assert manager._legacy_registry_proof is None and "outdoor-units" in station.reads
            assert entry.unique_id == USB.replace("-", "") and entry.version == 2
            # An entry from 3.0 gets the name 3.1 stored, so its entities can be built.
            assert entry.data["station_id"] == kept and station_id_known(entry)
            assert {key: entry.data[key] for key in connection} == connection
            row = entities.async_get(camera.entity_id)
            assert (row.id, row.unique_id, row.device_id) == (camera.id, f"{kept}_doorbell_camera", dev.id)
            assert devices.async_get(dev.id).identifiers == {(DOMAIN, kept)}
            if stored != WLAN:
                assert WLAN not in repr((
                    entry.unique_id, entry.data["station_id"],
                    [row.unique_id for row in er.async_entries_for_config_entry(entities, entry.entry_id)],
                    [row.identifiers for row in dr.async_entries_for_config_entry(devices, entry.entry_id)],
                ))
            assert second == (other and (other.unique_id, dict(other.data), dict(other.options)))
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())


@pytest.mark.parametrize(("proven", "stored", "reloads"), [
    (False, None, 0), (False, USB, 0), (False, WLAN, 0), (True, USB, 1), (True, WLAN, 1),
], ids=["unproven-3.0", "unproven-3.1-3.2", "unproven-migrated-entities", "proven-3.1-3.2", "proven-migrated-entities"])
def test_unit_refresh_after_setup_reloads_only_for_a_proven_identity_change(
    tmp_path, station, monkeypatch, proven, stored, reloads,
):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, stored)
            if proven:
                # The units were not readable at setup, so the proven change is still to come.
                station.units = {"default_unit": None, "units": []}
            else:
                station.proof = "unavailable"
            await sync(hass, entry)
            assert entry.unique_id == USB.replace("-", "") and entry.data.get("station_id") == (stored or (None if proven else USB))
            station.units = UNITS
            scheduled = []
            monkeypatch.setattr(hass.config_entries, "async_schedule_reload", scheduled.append)
            for _ in range(2):
                assert await call_sync.async_refresh_units(hass, entry)
            assert scheduled == [entry.entry_id] * reloads * 2
            assert entry.unique_id == USB.replace("-", "") and entry.data.get("station_id") == (stored or (None if proven else USB))
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())


def test_entry_from_3_0_without_proof_or_units_reloads_once_for_its_old_name(tmp_path, station, monkeypatch):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, None)
            station.proof, station.units = "unavailable", {"default_unit": None, "units": []}
            await sync(hass, entry)
            assert entry.version == 1 and "station_id" not in entry.data and not station_id_known(entry)
            station.units = UNITS
            scheduled = []
            monkeypatch.setattr(hass.config_entries, "async_schedule_reload", scheduled.append)
            assert await call_sync.async_refresh_units(hass, entry)
            assert scheduled == [entry.entry_id]
            await sync(hass, entry)  # The scheduled reload: the next setup reads the units.
            assert entry.unique_id == USB.replace("-", "") and entry.data["station_id"] == USB and entry.version == 2
            for _ in range(2):
                assert await call_sync.async_refresh_units(hass, entry)
            assert scheduled == [entry.entry_id] and entry.data["station_id"] == USB
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())


@pytest.mark.parametrize("race", ["port", "token", "uid", "station_id", "removed", "uid_taken", "token_shared"])
def test_proof_cannot_outlive_its_registry_owner_or_connection(tmp_path, station, race):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = legacy_entry(hass, None)

            def change():
                if race == "removed":
                    del hass.config_entries._entries[entry.entry_id]
                elif race in {"uid_taken", "token_shared"}:
                    other = _entry(hass, {}, 2)
                    hass.config_entries.async_update_entry(
                        other, unique_id=WLAN.replace("-", "") if race == "uid_taken" else "other",
                        options={"agent_token": TOKEN} if race == "token_shared" else {},
                    )
                elif race == "uid":
                    hass.config_entries.async_update_entry(entry, unique_id="replacement")
                elif race == "station_id":
                    hass.config_entries.async_update_entry(entry, data={**entry.data, "station_id": "replacement"})
                else:
                    hass.config_entries.async_update_entry(entry, options={
                        "agent_port" if race == "port" else "agent_token": PORT + 1 if race == "port" else "changed",
                    })

            if race == "removed":
                # Removal during the unit read also stops HA's ordinary unit-cache update.
                hass.config_entries.async_update_entry(entry, data={**entry.data, "outdoor_units": UNITS})
            station.after_units = change
            await sync(hass, entry)
            assert entry.unique_id == ("replacement" if race == "uid" else USB.replace("-", ""))
            assert entry.version == 1 and entry.data.get("station_id") == ("replacement" if race == "station_id" else None)
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())

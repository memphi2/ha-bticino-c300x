"""Exercise setup's SSH/HTTP handoff with the real installer and simulated station."""

import asyncio

import pytest
import test_station_reinstall_e2e as e2e

from custom_components.bticino_c300x import config_flow
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_BOOTSTRAP_INSTALL_AGENT,
    CONF_MAINTENANCE_TOKEN,
)
from custom_components.bticino_c300x.install_identity import CONF_STATION_WLAN_ID

network = e2e.network
HOST = "front-door.local"


def _saved_keys(entry):
    return entry.data[CONF_AGENT_TOKEN], entry.data[CONF_MAINTENANCE_TOKEN]


async def _missing(ha, host):
    flow = ha.flow()
    form = await ha.step(flow, "user", {CONF_AGENT_HOST: host, CONF_AGENT_PORT: e2e.PORT, "name": "Door"})
    assert form["step_id"] in {"agent_missing", "agent_missing_entry"}
    return flow, form["step_id"]


def test_add_reattaches_without_writing_or_disclosing_keys(network, tmp_path):
    station = e2e._station(network, tmp_path, "1.7.19", HOST, ip=e2e.SECOND_IP)
    before = station.files()
    owner = e2e._saved_entry(e2e.UNIQUE_ID, e2e.IP)
    owner.options.update(zip((CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN), station.held_keys(), strict=True))
    ha = e2e.HA([owner])

    _, result = asyncio.run(ha.setup(HOST))

    assert station.files() == before and station.log("init") == ["start"]
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert set(network.ssh_hosts) == {e2e.SECOND_IP}
    assert (owner.data[CONF_AGENT_HOST], owner.data[CONF_STATION_WLAN_ID]) == (e2e.SECOND_IP, e2e.DEVICE)
    assert ha.entries == [owner] and ha.registry.reloaded == [owner.entry_id]
    assert not any(req.token or req.maintenance for req in network.requests)


def test_moved_entry_keeps_working_keys_when_http_goes_offline_after_ssh(network, tmp_path, monkeypatch):
    station = e2e._station(network, tmp_path, "1.7.19", HOST, ip=e2e.SECOND_IP)
    owner = e2e._saved_entry(e2e.UNIQUE_ID, e2e.IP)
    owner.options.clear()
    owner.data[CONF_AGENT_TOKEN], owner.data[CONF_MAINTENANCE_TOKEN] = station.held_keys()
    ha = e2e.HA([owner])
    answer, offline = station.answer, True

    def after_ssh(*args):
        return None if network.ssh_hosts and offline else answer(*args)

    monkeypatch.setattr(station, "answer", after_ssh)

    async def run():
        nonlocal offline
        initial = station.files()
        flow, wait = await ha.setup(HOST)
        assert _saved_keys(owner) == station.held_keys()
        assert wait["step_id"] == "bootstrap_verify"
        assert owner.data[CONF_AGENT_HOST] == e2e.IP and ha.registry.reloaded == []
        hosts = list(network.ssh_hosts)
        offline = False
        result = await ha.step(flow, wait["step_id"], {})
        assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
        assert owner.data[CONF_AGENT_HOST] == e2e.SECOND_IP and _saved_keys(owner) == station.held_keys()
        assert hosts == network.ssh_hosts and station.files() == initial
        assert not any(req.token or req.maintenance for req in network.requests)

    asyncio.run(run())


@pytest.mark.parametrize("existing", [False, True], ids=["new", "explicit"])
def test_http_timeout_after_ssh_retries_only_verification(network, tmp_path, monkeypatch, existing):
    station = e2e._station(network, tmp_path, "1.7.19", HOST)
    e2e._reflash(station)
    owner = e2e._saved_entry(e2e.UNIQUE_ID, HOST)
    ha = e2e.HA([owner] if existing else [])
    answer, unavailable = station.answer, "offline"
    before_http = []

    def restarting(*args):
        if "restart" in station.log("init") and unavailable == "offline":
            if existing:
                before_http.append((owner.data[CONF_AGENT_HOST], _saved_keys(owner), owner.data.get(CONF_STATION_WLAN_ID)))
            return None
        reply = answer(*args)
        if args[1] == "/api/v1/capabilities" and reply and reply[0] == 200:
            if unavailable == "old_version":
                reply[1]["agent"]["version"] = "3.0.0"
            elif unavailable == "wrong_bundle":
                reply[1]["agent"]["bundle_hash"] = "sha256:" + "0" * 64
        return reply

    monkeypatch.setattr(station, "answer", restarting)

    async def run():
        nonlocal unavailable
        flow, step = await _missing(ha, HOST)
        wait = await ha.step(flow, step, {CONF_BOOTSTRAP_INSTALL_AGENT: True})
        assert wait.get("errors") == {"base": "device_install_verify_failed"}
        written = station.held_keys()
        if existing:
            assert before_http and all(row == (e2e.IP, written, e2e.DEVICE) for row in before_http)
        starts = station.log("init")
        hosts = list(network.ssh_hosts)
        # A DNS change after the write must not move this operation.
        network.names[HOST] = e2e.SECOND_IP
        for mismatch in ("old_version", "wrong_bundle"):
            unavailable = mismatch
            old = await ha.step(flow, wait["step_id"], {})
            assert old["step_id"] == "bootstrap_verify" and old["errors"] == wait["errors"]
        unavailable = ""
        result = await ha.wizard(flow, await ha.step(flow, wait["step_id"], {}))
        assert result["type"] == ("abort" if existing else "create_entry")
        if existing:
            assert result["reason"] == "reinstall_entry_updated"
        assert station.held_keys() == written and station.log("init") == starts
        assert network.ssh_hosts == hosts and set(hosts) == {e2e.IP}
        assert len(ha.entries) == 1 and _saved_keys(ha.entries[0]) == written
        assert (ha.entries[0].data[CONF_AGENT_HOST], ha.entries[0].data[CONF_STATION_WLAN_ID]) == (e2e.IP, e2e.DEVICE)
        assert {req.host for req in network.requests if req.token or req.maintenance} == {e2e.IP}

    asyncio.run(run())


def test_closed_wizard_cannot_lose_keys_after_ssh_wrote(network, tmp_path, monkeypatch):
    station = e2e._station(network, tmp_path, "1.7.19", HOST)
    e2e._reflash(station)
    owner = e2e._saved_entry(e2e.UNIQUE_ID, HOST)
    ha = e2e.HA([owner])
    install = config_flow.async_install_device_agent

    async def run():
        finished, resume = asyncio.Event(), asyncio.Event()

        async def hold_result(request, **keys):
            result = await install(request, **keys)
            finished.set()
            await resume.wait()
            return result

        monkeypatch.setattr(config_flow, "async_install_device_agent", hold_result)
        flow, step = await _missing(ha, HOST)
        submit = asyncio.create_task(ha.step(flow, step, {CONF_BOOTSTRAP_INSTALL_AGENT: True}))
        async with asyncio.timeout(30):
            await finished.wait()
        submit.cancel()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await submit
        # The request no longer owns the handoff; let the install task finish.
        for _ in range(10):
            if _saved_keys(owner) == station.held_keys():
                break
            await asyncio.sleep(0)
        assert (_saved_keys(owner), owner.data[CONF_AGENT_HOST], owner.data.get(CONF_STATION_WLAN_ID)) == (
            station.held_keys(), e2e.IP, e2e.DEVICE,
        )
        assert ha.registry.reloaded == [owner.entry_id]

    asyncio.run(run())


@pytest.mark.parametrize("change", ["replace", "move", "rotate", "identity", "wlan", "disable"])
@pytest.mark.parametrize("partial", [False, True], ids=["completed", "partial"])
def test_written_binding_does_not_follow_changed_entry(network, tmp_path, monkeypatch, change, partial):
    station = e2e._station(network, tmp_path, "1.7.19", HOST)
    e2e._reflash(station)
    if partial:
        station.fail_next("restart")
    owner = e2e._saved_entry(e2e.UNIQUE_ID, HOST)
    ha = e2e.HA([owner])
    install = config_flow.async_install_device_agent

    async def changed(request, **keys):
        try:
            return await install(request, **keys)
        finally:
            if change == "replace":
                ha.entries[:] = [e2e._saved_entry(e2e.UNIQUE_ID, HOST)]
            elif change == "move":
                owner.options[CONF_AGENT_HOST] = "192.0.2.99"
            elif change == "rotate":
                owner.options[CONF_MAINTENANCE_TOKEN] = "different"
            elif change == "identity":
                owner.unique_id = e2e.SECOND.replace("-", "")
            elif change == "wlan":
                owner.data[CONF_STATION_WLAN_ID] = e2e.SECOND
            else:
                owner.disabled_by = "user"

    monkeypatch.setattr(config_flow, "async_install_device_agent", changed)

    async def run():
        flow, step = await _missing(ha, HOST)
        result = await ha.step(flow, step, {CONF_BOOTSTRAP_INSTALL_AGENT: True})
        assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_removed")
        assert station.held_keys() != _saved_keys(ha.entries[0])
        assert ha.registry.reloaded == []
        assert not any(req.token or req.maintenance for req in network.requests)

    asyncio.run(run())


def test_changed_owner_during_read_only_endpoint_proof_is_not_moved(network, tmp_path, monkeypatch):
    station = e2e._station(network, tmp_path, "1.7.19", HOST, ip=e2e.SECOND_IP)
    owner = e2e._saved_entry(e2e.UNIQUE_ID, e2e.IP)
    owner.options.update(zip((CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN), station.held_keys(), strict=True))
    ha = e2e.HA([owner])
    before, answer = station.files(), station.answer

    def rotate(method, path, *args):
        response = answer(method, path, *args)
        if path == "/api/v1/identity/proof":
            owner.options[CONF_AGENT_TOKEN] = "updated-during-verification"
        return response

    monkeypatch.setattr(station, "answer", rotate)
    _, result = asyncio.run(ha.setup(HOST))
    assert (result["type"], result["reason"]) == ("abort", "reinstall_entry_removed")
    assert owner.data[CONF_AGENT_HOST] == e2e.IP and CONF_STATION_WLAN_ID not in owner.data
    assert owner.options[CONF_AGENT_TOKEN] == "updated-during-verification"
    assert station.files() == before and not ha.registry.reloaded
    assert not any(req.token or req.maintenance for req in network.requests)


def test_partial_new_install_retries_with_the_keys_on_the_station(network, tmp_path):
    station = e2e._station(network, tmp_path, "1.7.19")
    station.fail_next("restart")
    ha = e2e.HA()

    async def run():
        flow, partial = await ha.setup(e2e.IP)
        assert partial["step_id"] == "bootstrap_install" and partial["errors"] == {"base": "device_install_failed"}
        written = station.held_keys()
        assert written != e2e.KEYS
        result = await ha.wizard(flow, await ha.step(flow, partial["step_id"], {}))
        assert result["type"] == "create_entry" and len(ha.entries) == 1
        assert _saved_keys(ha.entries[0]) == station.held_keys() == written
        assert station.log("init") == ["start", "stop", "restart", "start", "restart", "status"]

    asyncio.run(run())

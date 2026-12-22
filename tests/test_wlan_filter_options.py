"""The optional LLC filter uses the station profile, never a user-supplied path."""

import asyncio
import threading
import zlib
from base64 import b64encode
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x import _api_maintenance as maintenance
from custom_components.bticino_c300x.api import C300XAgentApi, C300XAgentApiError
from tests.test_config_flow_helpers import _options_flow

FILTER = "/api/v1/maintenance/wlan-filter"
CHANNEL = "/api/v1/maintenance/display-channel"
REBOOT = "/api/v1/maintenance/reboot"
PROFILE = "c300x-1.7.19"
OFF = {"ok": True, "supported": True, "enabled": False, "active": False, "profile": PROFILE, "reason": "off"}
ON = {**OFF, "enabled": True, "active": True, "reason": "on"}


def flow_with(*replies):
    api = C300XAgentApi(Mock(), "http://station.invalid", "access", "maintenance")
    requests = []

    async def request(method, path, *, json_data, extra_headers, **kwargs):
        assert extra_headers == api._maintenance_headers() and extra_headers
        requests.append((method, path, json_data))
        if path == CHANNEL:
            return {"ok": True, "supported": True, "enabled": bool(json_data), "changed": bool(json_data)}
        if path == REBOOT:
            return {"ok": True}
        assert path == FILTER
        return await respond()

    respond = AsyncMock(side_effect=replies)
    api._request_json = request
    runtime = SimpleNamespace(api=api, capabilities={"maintenance": {"supported": True, "display_channel": True}})
    return _options_flow(SimpleNamespace(runtime_data=runtime, options={}, data={})), requests


@pytest.mark.parametrize("profile", [PROFILE, "c300x-2.0.2", "c100x-1.5.8"])
def test_module_only_on_done_before_channel_reboot(tmp_path, monkeypatch, profile):
    monkeypatch.setattr(maintenance, "_WLAN_FILTER_DIR", tmp_path, raising=False)
    module = bytes(range(256)) * 8
    path = tmp_path / f"{profile}.ko"
    path.write_bytes(module)
    read = type(path).read_bytes
    reads = []

    def checked_read(file):
        assert threading.current_thread() is not threading.main_thread()
        reads.append(file)
        return read(file)

    monkeypatch.setattr(type(path), "read_bytes", checked_read)
    flow, requests = flow_with(dict(OFF, profile=profile), dict(ON, profile=profile))
    asyncio.run(flow.async_step_init())
    asyncio.run(flow.async_step_system_maintenance())
    assert not requests
    form = asyncio.run(flow.async_step_advanced_system())
    assert form["data_schema"]({}) == {"enabled": False, "wlan_filter": False}
    asyncio.run(flow.async_step_advanced_system({"enabled": True, "wlan_filter": True}))
    assert requests == [("GET", CHANNEL, None), ("GET", FILTER, None)] and not reads
    assert asyncio.run(flow.async_step_done())["type"] == "create_entry"
    assert reads == [path]
    assert requests[2:] == [
        ("POST", FILTER, {"confirm": "set_wlan_filter", "enabled": True,
                          "module": b64encode(zlib.compress(module, 9)).decode("ascii")}),
        ("GET", CHANNEL, None),
        ("POST", CHANNEL, {"enabled": True, "confirm": "set_display_channel"}),
        ("POST", REBOOT, {"confirm": "reboot", "only_if_idle": True}),
    ]


@pytest.mark.parametrize("reply", [
    C300XAgentApiError("offline"), [], dict(OFF, supported=False, profile=""),
    dict(OFF, supported=1), dict(OFF, profile="../other"), dict(OFF, profile="c300x-3.0.6"),
    dict(OFF, profile=[]), dict(OFF, enabled=0), dict(OFF, active=0), dict(OFF, ok=False),
])
def test_unavailable_filter_leaves_channel_usable(reply):
    flow, requests = flow_with(reply)
    form = asyncio.run(flow.async_step_advanced_system())
    assert form["data_schema"]({}) == {"enabled": False}
    asyncio.run(flow.async_step_advanced_system({"enabled": True}))
    asyncio.run(flow.async_step_done())
    assert [path for _, path, _ in requests] == [CHANNEL, FILTER, CHANNEL, CHANNEL, REBOOT]


@pytest.mark.parametrize("undo", [True, False])
def test_disable_without_module_or_restart(undo):
    flow, requests = flow_with(ON, OFF)
    form = asyncio.run(flow.async_step_advanced_system())
    assert form["data_schema"]({})["wlan_filter"] is True
    asyncio.run(flow.async_step_advanced_system({"enabled": False, "wlan_filter": False}))
    if undo:
        form = asyncio.run(flow.async_step_advanced_system())
        assert form["data_schema"]({})["wlan_filter"] is False
        asyncio.run(flow.async_step_advanced_system({"enabled": False, "wlan_filter": True}))
    assert asyncio.run(flow.async_step_done())["type"] == "create_entry"
    assert requests[2:] == ([] if undo else [("POST", FILTER, {"confirm": "set_wlan_filter", "enabled": False})])


@pytest.mark.parametrize("reply", [
    dict(OFF, active=True), dict(OFF, enabled=True), dict(OFF, active=0),
    dict(OFF, profile="c300x-2.0.2"), C300XAgentApiError("busy"),
])
def test_unconfirmed_filter_blocks_reboot_until_retry(reply):
    flow, requests = flow_with(ON, reply, OFF)
    asyncio.run(flow.async_step_advanced_system())
    asyncio.run(flow.async_step_advanced_system({"enabled": True, "wlan_filter": False}))
    assert asyncio.run(flow.async_step_done())["errors"] == {"base": "wlan_filter_save_failed"}
    assert [path for _, path, _ in requests] == [CHANNEL, FILTER, FILTER]
    assert asyncio.run(flow.async_step_done())["type"] == "create_entry"
    assert requests[-1][1] == REBOOT


def test_missing_module_does_not_send_a_write(tmp_path, monkeypatch):
    monkeypatch.setattr(maintenance, "_WLAN_FILTER_DIR", tmp_path, raising=False)
    flow, requests = flow_with(OFF)
    asyncio.run(flow.async_step_advanced_system())
    asyncio.run(flow.async_step_advanced_system({"enabled": False, "wlan_filter": True}))
    assert asyncio.run(flow.async_step_done())["errors"] == {"base": "wlan_filter_save_failed"}
    assert len(requests) == 2

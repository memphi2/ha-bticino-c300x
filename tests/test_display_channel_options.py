"""The station is changed only by finishing an edited options flow."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x.api import C300XAgentApi, C300XAgentApiError
from custom_components.bticino_c300x.config_flow_options_menu import OptionsMenuSteps
from tests.test_config_flow_helpers import _options_flow


@pytest.mark.parametrize("model,versions", [("C300X", "1.7.19, 2.0.2, 3.0.6"), ("C100X", "1.5.8")])
def test_menu_and_station_round_trip(model, versions):
    api = C300XAgentApi(Mock(), "http://station.invalid", "test", "maintenance")
    writes = []
    enabled = False

    async def request(method, path, *, json_data, extra_headers, **kwargs):
        nonlocal enabled
        assert extra_headers == api._maintenance_headers()
        if path == "/api/v1/maintenance/wlan-filter":
            assert method == "GET"
            raise C300XAgentApiError("unavailable")
        if method == "POST":
            writes.append((path, json_data))
            if path == "/api/v1/maintenance/reboot":
                return {"ok": True}
            enabled = json_data["enabled"]
        assert path == "/api/v1/maintenance/display-channel"
        return {"ok": True, "supported": True, "enabled": enabled, "changed": method == "POST"}

    api._request_json = request
    runtime = SimpleNamespace(api=api, agent_info={"model": model}, capabilities={
        "maintenance": {"supported": True, "display_channel": True},
    })
    entry = SimpleNamespace(data={}, options={}, runtime_data=runtime)
    for wanted in (True, False):
        flow = _options_flow(entry)
        assert "system_maintenance" in asyncio.run(flow.async_step_init())["menu_options"]
        assert "advanced_system" in asyncio.run(flow.async_step_system_maintenance())["menu_options"]
        form = asyncio.run(flow.async_step_advanced_system())
        assert form["description_placeholders"]["firmware"] == f"{model} {versions}"
        assert form["data_schema"]({}) == {"enabled": not wanted}
        asyncio.run(flow.async_step_advanced_system({"enabled": wanted}))
        asyncio.run(flow.async_step_init())
        assert not writes
        assert asyncio.run(flow.async_step_done())["type"] == "create_entry"
        assert writes == [
            ("/api/v1/maintenance/display-channel", {"enabled": wanted, "confirm": "set_display_channel"}),
            ("/api/v1/maintenance/reboot", {"confirm": "reboot", "only_if_idle": True}),
        ]
        writes.clear()


class Flow(OptionsMenuSteps):
    def __init__(self):
        self._media_drafts = {}
        self._media_restart = False
        self._station_settings = {}
        self.api = SimpleNamespace(
            async_display_channel=AsyncMock(return_value={"supported": True, "enabled": False}),
            async_wlan_filter=AsyncMock(side_effect=C300XAgentApiError("unsupported")),
            async_reboot=AsyncMock(),
        )
        self._config_entry = SimpleNamespace(runtime_data=SimpleNamespace(api=self.api), options={})
        self.async_show_form = Mock(side_effect=lambda **kw: kw)
        self.async_create_entry = Mock(side_effect=lambda **kw: kw)
        self.async_show_menu = Mock(side_effect=lambda **kw: kw)


@pytest.mark.parametrize("undo", [False, True])
def test_channel_writes_only_on_done(undo):
    asyncio.run(_channel_writes_only_on_done(undo))


async def _channel_writes_only_on_done(undo):
    flow = Flow()
    await flow.async_step_advanced_system()
    await flow.async_step_advanced_system({"enabled": True})
    assert flow.api.async_display_channel.await_count == 1
    flow.api.async_reboot.assert_not_awaited()
    if undo:
        await flow.async_step_advanced_system({"enabled": False})
    else:
        flow.api.async_display_channel.side_effect = [
            {"supported": True, "enabled": False}, {"ok": True, "enabled": True, "changed": True},
        ]
    await flow.async_step_done()
    if undo:
        assert flow.api.async_display_channel.await_count == 1
        flow.api.async_reboot.assert_not_awaited()
    else:
        flow.api.async_display_channel.assert_awaited_with(True)
        flow.api.async_reboot.assert_awaited_once_with(only_if_idle=True)


def test_busy_reboot_retry_does_not_rewrite():
    asyncio.run(_busy_reboot_retry())


def test_done_preserves_drafts_through_reload_and_timeout():
    flow = Flow()
    flow._channel_original, flow._channel_draft = False, True
    runtime = flow._config_entry.runtime_data
    flow._config_entry.runtime_data = None
    assert asyncio.run(flow.async_step_done())["errors"] == {"base": "maintenance_failed"}
    flow.api.async_display_channel.assert_not_awaited()
    flow._config_entry.runtime_data = runtime
    flow.api.async_display_channel.side_effect = [
        TimeoutError(), {"supported": True, "enabled": False}, {"ok": True, "enabled": True, "changed": True},
    ]
    assert asyncio.run(flow.async_step_done())["errors"] == {"base": "maintenance_failed"}
    asyncio.run(flow.async_step_done())
    flow.api.async_reboot.assert_awaited_once_with(only_if_idle=True)


async def _busy_reboot_retry():
    flow = Flow()
    await flow.async_step_advanced_system()
    await flow.async_step_advanced_system({"enabled": True})
    flow.api.async_display_channel.side_effect = [
        {"supported": True, "enabled": False}, {"ok": True, "enabled": True, "changed": True},
        {"supported": True, "enabled": True},
    ]
    flow.api.async_reboot.side_effect = [C300XAgentApiError("busy"), {}]
    assert (await flow.async_step_done())["errors"] == {"base": "channel_save_failed"}
    await flow.async_step_done()
    assert flow.api.async_reboot.await_count == 2
    assert sum(bool(args.args) for args in flow.api.async_display_channel.await_args_list) == 1
@pytest.mark.parametrize("reply", [[], {"ok": True, "enabled": 1, "supported": True, "changed": True}])
def test_invalid_channel_reply_cannot_schedule_reboot(reply):
    api = C300XAgentApi(Mock(), "http://station.invalid", "test", "maintenance")
    api._request_json = AsyncMock(side_effect=[
        {"ok": True, "supported": True, "enabled": False, "changed": False}, reply,
    ])
    flow = Flow()
    flow._config_entry.runtime_data.api = api
    flow._channel_original, flow._channel_draft = False, True
    assert asyncio.run(flow.async_step_done())["errors"] == {"base": "channel_save_failed"}
    assert api._request_json.await_count == 2


@pytest.mark.parametrize("answer,reason", [
    (C300XAgentApiError("busy"), "channel_unavailable"),
    ({"supported": False, "enabled": False}, "channel_unsupported"),
])
def test_opening_the_settings_never_speaks_of_a_change(answer, reason):
    flow = Flow()
    flow.async_abort = Mock(side_effect=lambda **kw: kw)
    flow.api.async_display_channel.side_effect = [answer]
    assert asyncio.run(flow.async_step_advanced_system()) == {"reason": reason}

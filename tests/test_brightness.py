"""Panel brightness is available only after a confirmed lit reading."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.brightness import (
    C300XBrightness,
    async_setup_brightness,
)
from custom_components.bticino_c300x.const import CONF_STATION_ID
from custom_components.bticino_c300x.number import SCAN_INTERVAL


def test_standby_poll_budget_and_screen_changes(monkeypatch):
    async def run():
        clock = 0
        monkeypatch.setattr("custom_components.bticino_c300x.brightness.monotonic", lambda: clock)
        read = AsyncMock(return_value=(64, None))
        connection = SimpleNamespace(available=True)
        entry = SimpleNamespace(
            entry_id="one", title="Station", data={CONF_STATION_ID: "station"}, options={},
            runtime_data=SimpleNamespace(api=SimpleNamespace(async_brightness=read), connection_state=connection),
        )
        panel = C300XBrightness(entry, 64, None)
        panel.async_write_ha_state = Mock()
        panel.async_schedule_update_ha_state = Mock()
        assert panel.should_poll
        for clock in range(60, 3601, 60):
            if panel.should_poll and clock % SCAN_INTERVAL.total_seconds() == 0:
                await panel.async_update()
            panel._check_lit(None)
        panel.async_schedule_update_ha_state.assert_not_called()
        assert read.await_count == 12
        assert not panel.available
        event = SimpleNamespace(data={"entry_id": "one", "event_type": "display_screen_changed"})
        panel._screen_changed(event)
        panel.async_schedule_update_ha_state.assert_called_once_with(force_refresh=True)
        read.return_value = (64, 42)
        await panel.async_update()
        assert panel.available and panel.native_value == 42
        assert panel.entity_category == "config"
        clock += 60
        panel.async_schedule_update_ha_state.reset_mock()
        panel._check_lit(None)
        panel.async_schedule_update_ha_state.assert_called_once_with(force_refresh=True)
        read.return_value = (64, 18)
        await panel.async_update()
        assert panel.native_value == 18
        panel._screen_changed(event)
        assert not panel.available
        read.return_value = (64, None)
        await panel.async_update()
        assert not panel.available

        async def disconnect():
            connection.available = False
            panel._handle_c300x_connection_state_changed("one")
            return 64, 32

        read.side_effect = disconnect
        await panel.async_update()
        assert panel.native_value is None
        await panel.async_update()
        assert read.await_count == 16
        connection.available = True
        read.side_effect = None
        read.return_value = (64, 15)
        await panel.async_update()
        assert panel.available and panel.native_value == 15

        async def sleep_during_read():
            panel._screen_changed(event)
            read.side_effect = None
            read.return_value = (64, None)
            return 64, 15

        read.side_effect = sleep_during_read
        await panel.async_update()
        assert not panel.available and read.await_count == 19

    asyncio.run(run())


@pytest.mark.parametrize("reply", [32, True, 31, None, 65])
def test_brightness(reply):
    async def run():
        requests = []
        current = None

        async def receive(request):
            assert request.headers.get("Authorization") == "Bearer token"
            body = await request.json() if request.method == "POST" else None
            requests.append(body)
            return web.json_response({"ok": True, "maximum": 64, "brightness": reply if body else current})

        app = web.Application()
        app.router.add_route("*", "/api/v1/display/brightness", receive)
        async with TestServer(app) as server, ClientSession() as session:
            api = C300XAgentApi(session, str(server.make_url("")), "token")
            entry = SimpleNamespace(
                entry_id="one", title="Station", data={CONF_STATION_ID: "station"}, options={},
                runtime_data=SimpleNamespace(api=api, capabilities={}),
            )
            entities = []
            await async_setup_brightness(entry, entities.extend)
            assert not entities and not requests
            entry.runtime_data.capabilities["display_navigation"] = True
            await async_setup_brightness(entry, entities.extend)
            number, = entities
            number.async_write_ha_state = Mock()
            assert not number.available and number.native_max_value == 64
            with pytest.raises(HomeAssistantError):
                await number.async_set_native_value(32)
            current = 64
            await number.async_update()
            assert number.available and number.native_value == 64
            for invalid in (0, 65, 1.5, True):
                with pytest.raises(HomeAssistantError):
                    await number.async_set_native_value(invalid)
            if reply == 32:
                await number.async_set_native_value(32)
                assert number.native_value == 32
            else:
                with pytest.raises(HomeAssistantError):
                    await number.async_set_native_value(32)
                assert not number.available
            assert requests == [None, None, {"brightness": 32}]

    asyncio.run(run())

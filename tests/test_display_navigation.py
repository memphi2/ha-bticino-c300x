"""The station display command and observed wake are independent."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.binary_sensor import C300XScreenBinarySensor
from custom_components.bticino_c300x.button import C300XSmartHomeButton
from custom_components.bticino_c300x.capabilities import events_for_capabilities
from custom_components.bticino_c300x.const import (
    CONF_DEVICE_UI_ENABLED,
    CONF_STATION_ID,
)
from custom_components.bticino_c300x.event import C300XDisplayWakeEventEntity


def entry(api):
    return SimpleNamespace(
        entry_id="one", title="Station", data={CONF_STATION_ID: "station", CONF_DEVICE_UI_ENABLED: True},
        options={}, runtime_data=SimpleNamespace(api=api, capabilities={"display_navigation": True}),
    )


@pytest.mark.parametrize("accepted", [True, False, 1])
def test_display_navigation_once(accepted):
    async def run():
        requests = []

        async def receive(request):
            requests.append((request.headers.get("Authorization"), await request.read()))
            return web.json_response({"ok": True, "accepted": accepted})

        app = web.Application()
        app.router.add_post("/api/v1/display/smart-home", receive)
        async with TestServer(app) as server, ClientSession() as session:
            button = C300XSmartHomeButton(entry(C300XAgentApi(session, str(server.make_url("")), "token")))
            if accepted is True:
                await button.async_press()
            else:
                with pytest.raises(HomeAssistantError):
                    await button.async_press()
        assert requests == [("Bearer token", b"")]

    asyncio.run(run())


def test_screen_requires_fresh_literal_reading():
    async def run():
        responses = iter([True, False, 1, 0, "false", True, None])

        async def receive(request):
            on = next(responses)
            return web.json_response({"ok": True, "on": on}, status=503 if on is None else 200)

        app = web.Application()
        app.router.add_get("/api/v1/display/screen", receive)
        async with TestServer(app) as server, ClientSession() as session:
            sensor = C300XScreenBinarySensor(entry(C300XAgentApi(session, str(server.make_url("")), "token")))
            assert not sensor.available
            for expected in [True, False, None, None, None, True, None]:
                await sensor.async_update()
                assert sensor.is_on is expected
                assert sensor.available == (expected is not None)
            sensor.async_schedule_update_ha_state = Mock()
            for owner, key in [("two", "display_screen_changed"), ("one", "display_wake"), ("one", "display_screen_changed")]:
                sensor._screen_changed(SimpleNamespace(data={"entry_id": owner, "event_type": key}))
            sensor.async_schedule_update_ha_state.assert_called_once_with(force_refresh=True)

    asyncio.run(run())


def test_disconnect_discards_pending_screen_read():
    async def run():
        target = entry(SimpleNamespace())
        target.runtime_data.connection_state = SimpleNamespace(available=True)
        sensor = C300XScreenBinarySensor(target)
        sensor.async_write_ha_state = Mock()

        async def read():
            target.runtime_data.connection_state.available = False
            sensor._handle_c300x_connection_state_changed(target.entry_id)
            target.runtime_data.connection_state.available = True
            return True

        target.runtime_data.api.async_screen_on = read
        await sensor.async_update()
        assert not sensor.available and sensor.is_on is None

    asyncio.run(run())


def test_display_wake_is_entry_scoped():
    assert "display.wake" in events_for_capabilities({"display_navigation": True})
    assert "display.wake" not in events_for_capabilities({"display_navigation": "false"})
    entity = C300XDisplayWakeEventEntity(entry(None))
    entity._trigger_event = Mock()
    entity.async_write_ha_state = Mock()
    for owner in ("two", "one"):
        entity._agent_event(SimpleNamespace(data={"entry_id": owner, "event_type": "display_wake"}))
    entity._trigger_event.assert_called_once_with("wake", {})
    entity.async_write_ha_state.assert_called_once_with()

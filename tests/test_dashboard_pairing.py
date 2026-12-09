"""The renderer receives only a station- and URL-specific key."""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.bticino_c300x import dashboard_pairing as p
from custom_components.bticino_c300x.ha_dashboard_renderer import RendererAddon

ID = "c300x-001122334455"
URL = "https://192.0.2.10:8566/touch"
PROJECT = "https://github.com/memphi2/ha-c300x-dashboard"
TARGET = p.Target("192.0.2.20", ID, RendererAddon("Renderer", "192.0.2.10", {"touch_url": URL}, True, "local_c300x_dashboard"))


def test_touch_key_is_not_a_maintenance_credential():
    key = "a" * 64
    derived = p.touch_psk(key, ID, URL)
    assert derived != key and len(derived) == 64
    assert derived != p.touch_psk(key, "c300x-001122334456", URL)
    assert derived != p.touch_psk(key, ID, URL.replace("8566", "8567"))
    with pytest.raises(ValueError):
        p.touch_psk("weak", ID, URL)


def test_configure_once_and_never_steal_another_station():
    asyncio.run(_configure())


async def _configure():
    api, agent = AsyncMock(), AsyncMock()
    hass = SimpleNamespace(data={})
    options = {"touch_enabled": True, "fps": 15}
    api.addon_info.return_value = SimpleNamespace(repository="local", url=PROJECT, options=options,
                                                 state="started", network={"8566/tcp": 8566}, schema=[{"name":"touch_psk"}])
    api.set_addon_options.side_effect = lambda _slug, posted: options.update(posted.config)
    with patch.dict(sys.modules, {"homeassistant.components.hassio": SimpleNamespace(get_supervisor_client=lambda _: SimpleNamespace(addons=api)), "aiohasupervisor.models.addons": SimpleNamespace(AddonsOptions=SimpleNamespace)}):
        await p.configure_touch(hass, TARGET, "a"*64, agent)
        await p.configure_touch(hass, TARGET, "a"*64, agent)
        api.restart_addon.assert_awaited_once()
        assert agent.async_check_dashboard_touch.await_count == 2
        assert options["fps"] == 15 and options["touch_station"] == ID
        options["touch_station"] = "c300x-001122334456"
        with pytest.raises(ValueError):
            await p.configure_touch(hass, TARGET, "a"*64, agent)
        options["touch_station"] = ID
        api.addon_info.return_value.url = "https://example.org/other"
        with pytest.raises(ValueError, match="source"):
            await p.configure_touch(hass, TARGET, "a"*64, agent)
        api.set_addon_options.assert_awaited_once()
        assert agent.async_check_dashboard_touch.await_count == 2

def test_one_save_provisions_both_purpose_bound_keys():
    async def run():
        from custom_components.bticino_c300x.ha_dashboard_renderer import (
            renderer_addresses,
        )

        agent, api = AsyncMock(), AsyncMock()
        info = SimpleNamespace(repository="local", url=PROJECT, options={"touch_enabled": True},
                               schema=[{"name": "touch_psk"}, {"name": "media_psk"}], state="started",
                               network={"8566/tcp": 8566, "8567/tcp": 9007})
        addresses = renderer_addresses(TARGET.addon.host, info)
        assert addresses["still_url"].endswith(":9007/still")
        target = p.Target(TARGET.station, ID, RendererAddon("Renderer", TARGET.addon.host, addresses, True, TARGET.addon.slug))
        api.addon_info.return_value = info
        api.set_addon_options.side_effect = lambda _, posted: info.options.update(posted.config)
        agent.async_live_cameras.return_value = {}
        hass = SimpleNamespace(data={})
        with patch.dict(sys.modules, {"homeassistant.components.hassio": SimpleNamespace(get_supervisor_client=lambda _: SimpleNamespace(addons=api)),
                                      "aiohasupervisor.models.addons": SimpleNamespace(AddonsOptions=SimpleNamespace)}):
            with pytest.raises(ValueError, match="update station agent"):
                await p.configure_touch(hass, target, "a" * 64, agent)
            api.set_addon_options.assert_not_awaited()
            agent.async_live_cameras.return_value = {"paired_media": True}
            for _ in range(2):
                await p.configure_touch(hass, target, "a" * 64, agent)
            api.set_addon_options.assert_awaited_once()
            api.restart_addon.assert_awaited_once()
            assert info.options["media_psk"] == p.media_psk("a" * 64, ID, addresses["stream_url"])
            assert len({info.options["media_psk"], info.options["touch_psk"], "a" * 64}) == 3

    asyncio.run(run())


def test_probe_retries_transient_refusal_only_after_restart():
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    async def run():
        agent = AsyncMock()
        transient = C300XAgentApiConnectionError("renderer starting", http_status=502)
        agent.async_check_dashboard_touch.side_effect = [transient, None]
        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep:
            await p._confirm_touch(agent, URL, "proof", restarted=True)
            sleep.assert_awaited_once()
        for status, restarted in ((403, True), (404, True), (502, False)):
            denied = C300XAgentApiConnectionError("refused", http_status=status)
            agent.async_check_dashboard_touch.side_effect = denied
            with patch("asyncio.sleep", new_callable=AsyncMock) as sleep:
                with pytest.raises(C300XAgentApiConnectionError):
                    await p._confirm_touch(agent, URL, "proof", restarted=restarted)
                sleep.assert_not_awaited()

    asyncio.run(run())

def test_configuration_refusals_do_not_change_renderer_or_contact_station():
    async def run():
        api, agent = AsyncMock(), AsyncMock()
        with patch.dict(sys.modules, {"homeassistant.components.hassio": SimpleNamespace(get_supervisor_client=lambda _: SimpleNamespace(addons=api)), "aiohasupervisor.models.addons": SimpleNamespace(AddonsOptions=SimpleNamespace)}):
            for admin, options, schema, error in (
                ("short", {}, [], p.InvalidStationCredential),
                ("a"*64, {"touch_enabled": True, "touch_station": "c300x-abcdef123456"}, [{"name": "touch_psk"}], p.RendererAssigned),
                ("a"*64, {"touch_enabled": True}, [], p.RendererNeedsUpdate),
                ("a"*64, {"touch_enabled": True, "height": 600}, [{"name": "touch_psk"}], ValueError),
            ):
                api.addon_info.return_value = SimpleNamespace(repository="local", url=PROJECT, options=options, schema=schema)
                with pytest.raises(error):
                    await p.configure_touch(SimpleNamespace(data={}), TARGET, admin, agent)
        api.set_addon_options.assert_not_awaited()
        agent.async_check_dashboard_touch.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["stream", "touch", "stopped"])
def test_changed_instance_after_discovery_cannot_receive_a_key(change):
    async def run():
        api, agent = AsyncMock(), AsyncMock()
        info = SimpleNamespace(repository="local", url=PROJECT, state="started", schema=[{"name": "touch_psk"}],
                               options={"touch_enabled": True}, network={"8566/tcp": 8566})
        addresses = {"stream_url": "rtsp://192.0.2.10:8564/dash", "still_url": "http://192.0.2.10:8565/still",
                     "touch_url": URL}
        target = p.Target(TARGET.station, ID, RendererAddon("Renderer", TARGET.addon.host, addresses, True, TARGET.addon.slug))
        if change == "stream":
            info.options["rtsp_path"] = "other"
        elif change == "touch":
            info.network["8566/tcp"] += 1
        else:
            info.state = "stopped"
        api.addon_info.return_value = info
        with (
            patch.dict(sys.modules, {
                "homeassistant.components.hassio": SimpleNamespace(get_supervisor_client=lambda _: SimpleNamespace(addons=api)),
                "aiohasupervisor.models.addons": SimpleNamespace(AddonsOptions=SimpleNamespace),
            }),
            pytest.raises(ValueError),
        ):
            await p.configure_touch(SimpleNamespace(data={}), target, "a" * 64, agent)
        api.set_addon_options.assert_not_awaited()
        api.restart_addon.assert_not_awaited()
        agent.async_check_dashboard_touch.assert_not_awaited()

    asyncio.run(run())

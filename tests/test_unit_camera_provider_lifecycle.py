"""Exercise source changes through HA's camera platform, without an RTSP listener."""

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.camera import Camera
from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS
from homeassistant.components.stream.const import CONF_RTSP_TRANSPORT
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x.call_registry import (
    SIGNAL_OUTDOOR_UNITS_CHANGED,
    C300XCallRegistry,
)
from custom_components.bticino_c300x.const import (
    DOMAIN,
    SIGNAL_AGENT_INFO_CHANGED,
    SIGNAL_CONNECTION_STATE_CHANGED,
)
from custom_components.bticino_c300x.named_camera_entities import _Catalog, _NamedCamera
from custom_components.bticino_c300x.unit_entity import async_register_unit_device
from custom_components.bticino_c300x.unit_platforms import C300XUnitCamera
from tests.test_identity_migration_registries import _entry, _hass


def _units(supported):
    return normalize_outdoor_units({"default_unit": "20", "units": [
        {"id": "20", "where": "20#2", "default": True, "unit_stream_supported": supported},
        {"id": "21", "where": "21", "unit_stream_supported": True},
    ]})


@pytest.mark.parametrize("change", ["agent", "inventory", "disconnect", "transport", "rename_unit", "rename_named"])
def test_running_unit_camera_follows_its_live_permission(tmp_path, change, monkeypatch):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front", "agent_host": "front", "video_enabled": True}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            registry = C300XCallRegistry()
            registry.set_units(_units(True))
            entry.runtime_data = SimpleNamespace(
                calls=registry, capabilities={"unit_stream": True}, connection_state=SimpleNamespace(available=True),
            )
            provider = SimpleNamespace(async_is_supported=lambda url: url.startswith("rtsp://front:"),
                                       async_register_camera=AsyncMock(), async_unregister_camera=AsyncMock())
            hass.data[DATA_WEBRTC_PROVIDERS] = [provider]
            platform = EntityPlatform(hass=hass, logger=logging.getLogger(__name__), domain="camera",
                                      platform_name=DOMAIN, platform=None, scan_interval=timedelta(seconds=30),
                                      entity_namespace=None)
            platform.config_entry = entry
            cameras = []
            for unit in registry.units.values():
                async_register_unit_device(hass, entry, unit)
                cameras.append(C300XUnitCamera(entry, unit))
            await platform.async_add_entities(cameras)
            front, side = cameras
            assert front.webrtc_provider is side.webrtc_provider is provider
            assert (await front.stream_source()).endswith("/outdoor-units/20/video")
            if change.startswith("rename_"):
                target = front
                if change == "rename_named":
                    target = _NamedCamera(_Catalog(hass, entry, lambda _: None), {
                        "type": "tvcc", "where": "21#2", "id": "tvcc_21_2", "name": "Yard"})
                    await platform.async_add_entities([target])
                url = await target.stream_source()
                assert url and target.webrtc_provider is provider
                started, release = asyncio.Event(), asyncio.Event()
                old_stream = SimpleNamespace(stop=AsyncMock())

                async def delayed(entity):
                    started.set()
                    await release.wait()
                    entity.stream = old_stream
                    return old_stream

                monkeypatch.setattr(Camera, "async_create_stream", delayed)
                pending = asyncio.create_task(target.async_create_stream())
                await started.wait()
                er.async_get(hass).async_update_entity(target.entity_id, new_entity_id="camera.renamed")
                await hass.async_block_till_done()
                release.set()
                assert await pending is None
                old_stream.stop.assert_awaited_once()
                assert target.entity_id == "camera.renamed" and target.webrtc_provider is provider
                assert await target.stream_source() == url
                assert side.webrtc_provider is provider
                return
            if change == "transport":
                assert front.stream_options.get(CONF_RTSP_TRANSPORT) == "tcp"
                return
            front.stream = stream = SimpleNamespace(stop=AsyncMock())
            if change == "agent":
                entry.runtime_data.capabilities["unit_stream"] = False
                signal = SIGNAL_AGENT_INFO_CHANGED
            elif change == "inventory":
                registry.set_units(_units(False))
                signal = SIGNAL_OUTDOOR_UNITS_CHANGED
            else:
                entry.runtime_data.connection_state.available = False
                signal = SIGNAL_CONNECTION_STATE_CHANGED
            async_dispatcher_send(hass, signal, entry.entry_id)
            await hass.async_block_till_done()
            assert front.webrtc_provider is None
            stream.stop.assert_awaited_once()
            assert front.stream is None
            assert await front.stream_source() is None
            if change == "inventory":
                assert side.webrtc_provider is provider
                assert (await side.stream_source()).endswith("/outdoor-units/21/video")
            registry.set_units(_units(True))
            entry.runtime_data.capabilities["unit_stream"] = True
            entry.runtime_data.connection_state.available = True
            async_dispatcher_send(hass, signal, entry.entry_id)
            await hass.async_block_till_done()
            assert front.webrtc_provider is provider
            assert (await front.stream_source()).endswith("/outdoor-units/20/video")
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())

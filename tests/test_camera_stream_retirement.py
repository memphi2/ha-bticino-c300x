"""Releasing an HA Stream must stop even a preloaded RTSP worker."""

import asyncio
import threading
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.camera import Camera
from homeassistant.components.camera.prefs import DynamicStreamSettings
from homeassistant.components.stream import STREAM_SETTINGS_NON_LL_HLS, Stream
from homeassistant.components.stream import worker as stream_worker_module
from homeassistant.core import HomeAssistant

from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera import C300XDoorbellCamera
from custom_components.bticino_c300x.named_camera_entities import _Catalog, _NamedCamera
from custom_components.bticino_c300x.unit_platforms import C300XUnitCamera
from tests.test_camera import _FakeEntry
from tests.test_named_camera_entities import TVCC, _Station


@pytest.mark.parametrize("role", ["indoor", "indoor_pending", "unit", "named", "named_revoked", "unit_revoked"])
def test_retiring_preload_stops_worker_without_changing_camera_preference(tmp_path, role, monkeypatch):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = _Station()
        if role.startswith("indoor"):
            camera = C300XDoorbellCamera(_FakeEntry())
        elif role.startswith("unit"):
            entry.runtime_data.calls = registry = C300XCallRegistry()
            registry.set_units(normalize_outdoor_units({"units": [
                {"id": "21", "where": "21", "unit_stream_supported": True}]}))
            camera = C300XUnitCamera(entry, registry.units["21"])
        else:
            camera = _NamedCamera(_Catalog(hass, entry, lambda _: None), TVCC)
        camera.hass = hass
        settings = DynamicStreamSettings(preload_stream=True)
        stream = Stream(hass, "rtsp://fixture.invalid/video", {}, STREAM_SETTINGS_NON_LL_HLS, settings)
        # No connection or decoding: HA's own start, stop and join run a stand-in read.
        running, abandon, workers = threading.Event(), threading.Event(), []

        def read_until_quit(_source, _options, _settings, _state, _converter, quit_event):
            workers.append(threading.current_thread())
            running.set()
            while not quit_event.wait(0.01) and not abandon.is_set():
                pass

        monkeypatch.setattr(stream_worker_module, "stream_worker", read_until_quit)
        await stream.start()
        assert await asyncio.to_thread(running.wait, 5)
        try:
            stream.access_token = "previous-session"
            if role == "indoor_pending":
                started, release = asyncio.Event(), asyncio.Event()

                async def delayed(entity):
                    started.set()
                    await release.wait()
                    entity.stream = stream
                    return stream

                monkeypatch.setattr(Camera, "async_create_stream", delayed)
                pending = asyncio.create_task(camera.async_create_stream())
                await started.wait()
                await camera.async_will_remove_from_hass()
                release.set()
                assert await pending is None
            else:
                camera.stream = stream
                if role == "named_revoked":
                    camera.set_source(None)
                    await entry.settle()
                elif role == "unit_revoked":
                    await camera.async_added_to_hass()
                    entry.runtime_data.capabilities["unit_stream"] = False
                    camera._sync_source(entry.entry_id)
                    await entry.settle()
                else:
                    await camera.async_will_remove_from_hass()
            assert camera.stream is None and stream.access_token is None
            assert not workers[0].is_alive() and len(workers) == 1
            assert settings.preload_stream
        finally:
            # A worker the camera left running must not outlive the test.
            abandon.set()
            stream.dynamic_stream_settings = DynamicStreamSettings(preload_stream=False)
            await asyncio.to_thread(workers[0].join, 5)

    asyncio.run(run())


def test_station_stops_web_rtc_even_if_retiring_ha_worker_blocks_then_fails(tmp_path):
    async def run():
        camera = C300XDoorbellCamera(_FakeEntry())
        camera.hass = HomeAssistant(str(tmp_path))
        started, release = asyncio.Event(), asyncio.Event()

        async def stop():
            started.set()
            await release.wait()
            raise RuntimeError("worker stopped unexpectedly")

        camera.stream = Mock(stop=stop)
        api = camera._runtime_data.api
        api.async_stop_doorbell_video = AsyncMock()
        removal = asyncio.create_task(camera.async_will_remove_from_hass())
        await started.wait()
        try:
            assert camera._background_tasks.closing
            assert await camera.async_create_stream() is None
        finally:
            release.set()
            await removal
        api.async_stop_doorbell_video.assert_awaited_once()

    asyncio.run(run())

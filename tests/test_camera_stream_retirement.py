"""Releasing an HA Stream must stop even a preloaded RTSP worker."""

import asyncio
import threading
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import stream as ha_stream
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


@pytest.mark.parametrize("stop", [False, True])
def test_hls_reuses_one_stream_with_current_source(tmp_path, monkeypatch, stop):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.components.add("stream")
        streams = []
        hass.data["stream"] = {
            ha_stream.ATTR_SETTINGS: STREAM_SETTINGS_NON_LL_HLS,
            ha_stream.ATTR_STREAMS: streams,
        }
        settings = DynamicStreamSettings(preload_stream=True)
        monkeypatch.setattr(f"{Camera.__module__}.get_dynamic_camera_stream_settings", AsyncMock(return_value=settings))
        camera = C300XDoorbellCamera(_FakeEntry())
        camera.hass = hass
        camera.entity_id = "camera.door"
        source = AsyncMock()
        monkeypatch.setattr(camera, "stream_source", source)
        for i in range(10):
            source.return_value = "rtsp://fixture.invalid/doorbell" + ("-video" if i % 2 else "")
            stream = await camera.async_create_stream()
            assert streams == [stream]
            assert stream.source == source.return_value
            assert stream.dynamic_stream_settings.preload_stream
            if stop:
                stream.access_token = "previous-session"
                await camera._stop_stream()
                assert stream.access_token is None

    asyncio.run(run())


@pytest.mark.parametrize("remove", [False, True])
@pytest.mark.parametrize("preload", [False, True])
def test_hls_stops_after_switching_path_while_stopped(tmp_path, monkeypatch, preload, remove):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.components.add("stream")
        hass.data["stream"] = {ha_stream.ATTR_SETTINGS: STREAM_SETTINGS_NON_LL_HLS, ha_stream.ATTR_STREAMS: []}
        settings = DynamicStreamSettings(preload_stream=preload)
        monkeypatch.setattr(f"{Camera.__module__}.get_dynamic_camera_stream_settings", AsyncMock(return_value=settings))
        abandon, workers, sources = threading.Event(), [], []

        def read_until_quit(source, _options, _settings, _state, _converter, quit_event):
            workers.append(threading.current_thread())
            sources.append(source)
            while not quit_event.wait(0.01) and not abandon.is_set():
                pass

        monkeypatch.setattr(stream_worker_module, "stream_worker", read_until_quit)
        camera = C300XDoorbellCamera(_FakeEntry())
        camera.hass = hass
        camera.entity_id = "camera.door"
        source = AsyncMock(return_value="rtsp://fixture.invalid/doorbell")
        monkeypatch.setattr(camera, "stream_source", source)
        stream = None
        try:
            # Live viewing ends, then a ring preview opens HLS on its own path.
            for path in ("doorbell", "doorbell-video"):
                source.return_value = "rtsp://fixture.invalid/" + path
                stream = await camera.async_create_stream()
                stream.add_provider("hls")
                await stream.start()
                await asyncio.sleep(0.1)
                if path == "doorbell":
                    await camera._stop_stream()
            ending = camera.async_will_remove_from_hass() if remove else camera._stop_stream()
            await asyncio.wait_for(ending, 3)
            await asyncio.sleep(0.1)
            assert sources == ["rtsp://fixture.invalid/doorbell", "rtsp://fixture.invalid/doorbell-video"]
            assert not [worker for worker in workers if worker.is_alive()]
        finally:
            abandon.set()
            if stream is not None:
                stream.dynamic_stream_settings = DynamicStreamSettings(preload_stream=False)
                if quit_event := getattr(stream, "_thread_quit", None):
                    quit_event.set()
            for worker in workers:
                await asyncio.to_thread(worker.join, 5)

    asyncio.run(run())


@pytest.mark.parametrize("role", ["indoor", "indoor_stop", "indoor_pending", "unit", "named", "named_revoked", "unit_revoked"])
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
                if role == "indoor_stop":
                    await camera._stop_stream()
                    assert camera.stream is stream
                    assert stream.dynamic_stream_settings is settings
                    assert not workers[0].is_alive() and stream.access_token is None
                    await camera.async_will_remove_from_hass()
                elif role == "named_revoked":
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

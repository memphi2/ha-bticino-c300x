"""Standalone cameras come only from this station's executable named catalog."""

import asyncio
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)

from custom_components.bticino_c300x import camera
from custom_components.bticino_c300x._api_media import _ApiMediaMixin
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiResponseError,
    C300XAgentApiUnsupportedError,
)
from custom_components.bticino_c300x.const import (
    DOMAIN,
    SIGNAL_ACCESSORY_CAMERAS,
    SIGNAL_CONNECTION_STATE_CHANGED,
)


def _item(kind, where, name, executable=True):
    return {"type": kind, "where": where, "id": f"{kind}_{where.replace('#', '_')}",
            "name": name, "executable": executable}


TVCC = _item("tvcc", "21#2", "Courtyard")
VDE = _item("vde_camera", "24", "Garage")


class _Api:
    async_video_sources = _ApiMediaMixin.async_video_sources

    def __init__(self):
        self._request_json = AsyncMock(return_value={"ok": True, "items": [TVCC, VDE]})


class _Station:
    def __init__(self, station_id="front", flag=True):
        self.entry_id = f"entry-{station_id}"
        self.title = station_id
        self.data = {"station_id": station_id, "agent_host": station_id, "video_enabled": True}
        self.options = {}
        self.runtime_data = SimpleNamespace(
            api=_Api(), capabilities={"unit_stream": flag, "doorbell_video": False},
            connection_state=SimpleNamespace(available=True),
        )
        self.tasks = []
        self.unloads = []

    def async_on_unload(self, cancel):
        self.unloads.append(cancel)

    def async_create_background_task(self, hass, work, name, **kwargs):
        task = asyncio.create_task(work, name=name)
        self.tasks.append(task)
        return task

    async def settle(self):
        await asyncio.gather(*self.tasks)


def test_late_catalog_adds_only_exact_executable_sources_without_starting_media(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = _Station()
        read = entry.runtime_data.api._request_json
        release = asyncio.Event()

        async def catalog(*_):
            await release.wait()
            return {"ok": True, "items": [
                TVCC, VDE, TVCC, _item("tvcc", "23", "Disabled", False),
                _item("tvcc", "22", "Not a boolean", 1), {**VDE, "id": "../video"},
            ]}

        read.side_effect = catalog
        entities = []
        await asyncio.wait_for(camera.async_setup_entry(hass, entry, entities.extend), 1)
        assert not entities
        release.set()
        await entry.settle()
        assert len(entities) == 2
        for entity, item in zip(entities, [TVCC, VDE], strict=True):
            entity.entity_id = f"camera.{item['id']}"
            assert entity.available
            assert entity.name == item["name"]
            assert entity.unique_id == f"front_camera_{item['id']}"
            assert entity.extra_state_attributes == {"source_id": item["id"], "source_type": item["type"]}
            assert not entity.should_poll
            assert entity.supported_features & camera.CameraEntityFeature.STREAM
            assert entity.stream_options["rtsp_transport"] == "tcp"
            assert await entity.stream_source() == f"rtsp://front:6554/cameras/{item['id']}/video"
            assert await entity.async_camera_image() is None
            assert entity.entity_picture is None
            assert not entity.use_stream_for_stills
        read.assert_awaited_once_with("GET", "/api/v1/cameras")

    asyncio.run(run())


def test_repaired_transport_discovers_existing_sources_without_reloading(tmp_path):
    from custom_components.bticino_c300x.const import SIGNAL_AGENT_INFO_CHANGED

    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = _Station(flag=None)
        added = []
        await camera.async_setup_entry(hass, entry, added.extend)
        read = entry.runtime_data.api._request_json

        async def notify(signal, entry_id):
            async_dispatcher_send(hass, signal, entry_id)
            await hass.async_block_till_done()
            await entry.settle()

        entry.runtime_data.capabilities["unit_stream"] = 1
        await notify(SIGNAL_AGENT_INFO_CHANGED, entry.entry_id)
        entry.runtime_data.capabilities["unit_stream"] = True
        await notify(SIGNAL_AGENT_INFO_CHANGED, "another-entry")
        read.assert_not_awaited()

        await notify(SIGNAL_AGENT_INFO_CHANGED, entry.entry_id)
        await notify(SIGNAL_CONNECTION_STATE_CHANGED, entry.entry_id)
        read.assert_awaited_once_with("GET", "/api/v1/cameras")
        assert [entity.extra_state_attributes["source_id"] for entity in added] == [TVCC["id"], VDE["id"]]
        entry.runtime_data.capabilities["unit_stream"] = False
        await notify(SIGNAL_AGENT_INFO_CHANGED, entry.entry_id)
        assert all(not entity.available for entity in added)
        for cancel in entry.unloads:
            cancel()
        entry.runtime_data.capabilities["unit_stream"] = True
        await notify(SIGNAL_AGENT_INFO_CHANGED, entry.entry_id)
        assert read.await_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("flag", [None, False, 1, "true", {"supported": True}])
def test_no_catalog_request_without_literal_transport(tmp_path, flag):
    async def run():
        entry = _Station(flag=flag)
        added = []
        await camera.async_setup_entry(HomeAssistant(str(tmp_path)), entry, added.extend)
        await entry.settle()
        assert not added
        entry.runtime_data.api._request_json.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("error", [C300XAgentApiUnsupportedError, C300XAgentApiResponseError])
def test_missing_catalog_does_not_invent_a_source_or_change_unit_setup(tmp_path, error):
    async def run():
        entry = _Station()
        read = entry.runtime_data.api._request_json
        read.side_effect = error("no camera catalog")
        added = []
        await camera.async_setup_entry(HomeAssistant(str(tmp_path)), entry, added.extend)
        await entry.settle()
        read.assert_awaited_once_with("GET", "/api/v1/cameras")
        assert not added

    asyncio.run(run())


@pytest.mark.parametrize("unload", [False, True])
def test_failed_discovery_recovers_without_reconnect(tmp_path, monkeypatch, unload):
    from custom_components.bticino_c300x import named_camera_entities as named

    async def run():
        entry = _Station()
        read = entry.runtime_data.api._request_json
        read.side_effect = [C300XAgentApiResponseError("missing"), {"ok": True, "items": [TVCC]}]
        added, retries = [], []
        def later(hass, delay, fn):
            retries.append(fn)
            return lambda: retries.remove(fn)

        monkeypatch.setattr(named, "async_call_later", later)
        await camera.async_setup_entry(HomeAssistant(str(tmp_path)), entry, added.extend)
        await entry.settle()
        assert not added and len(retries) == 1
        if unload:
            for cancel in entry.unloads:
                cancel()
            assert not retries and read.await_count == 1
            return
        retries.pop()(None)
        await entry.settle()
        assert len(added) == 1 and not retries and read.await_count == 2

    asyncio.run(run())


def test_two_stations_one_removed_source_and_reconnect(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        front, back = _Station(), _Station("back")
        a, b = [], []
        await camera.async_setup_entry(hass, front, a.extend)
        await camera.async_setup_entry(hass, back, b.extend)
        await asyncio.gather(front.settle(), back.settle())
        assert len(a) == len(b) == 2
        assert a[0].unique_id != b[0].unique_id
        assert await b[0].stream_source() == "rtsp://back:6554/cameras/tvcc_21_2/video"
        read = front.runtime_data.api._request_json
        active_stream = SimpleNamespace(stop=AsyncMock(), available=True)
        a[0].stream = active_stream
        read.return_value = {"ok": True, "items": [{**VDE, "name": "New garage name"}]}
        await a[0].async_update()
        await front.settle()
        active_stream.stop.assert_awaited_once()
        assert a[0].stream is None
        assert not a[0].available
        assert await a[0].stream_source() is None
        assert await a[0].async_create_stream() is None
        assert b[0].available
        assert a[1].name == "New garage name"
        read.return_value = {"ok": True, "items": [TVCC]}
        for online in (False, True, True, True):
            front.runtime_data.connection_state.available = online
            async_dispatcher_send(hass, SIGNAL_CONNECTION_STATE_CHANGED, front.entry_id)
            await hass.async_block_till_done()
            await front.settle()
            if not online:
                assert await a[1].stream_source() is None
        assert len(a) == 2
        assert a[0].available and not a[1].available
        assert read.await_count == 3
        back.runtime_data.capabilities["unit_stream"] = 1
        assert await b[0].stream_source() is None
        back.runtime_data.api._request_json.assert_awaited_once()

    asyncio.run(run())


def test_named_camera_device_is_the_exact_registered_source_of_its_station(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        front, back = _Station(), _Station("back")
        front.runtime_data.inventory_devices = {
            ("tvcc", "21#2"), ("tvcc", "24"), ("vde_camera", "99"),
        }
        back.runtime_data.inventory_devices = {("tvcc", "21"), ("vde_camera", "24")}
        a, b, signals = [], [], []
        async_dispatcher_connect(hass, SIGNAL_ACCESSORY_CAMERAS, callback(lambda entry_id: signals.append(entry_id)))
        await camera.async_setup_entry(hass, front, a.extend)
        await camera.async_setup_entry(hass, back, b.extend)
        await asyncio.gather(front.settle(), back.settle())
        # Only these accessory devices hold a camera, so only they get a "Save images" switch.
        assert front.runtime_data.accessory_cameras == {("tvcc", "21#2")}
        assert back.runtime_data.accessory_cameras == {("vde_camera", "24")}
        assert sorted(signals) == ["entry-back", "entry-front"]

        def info(identifier):
            return DeviceInfo(identifiers={(DOMAIN, identifier)})

        assert [entity.device_info for entity in a] == [info("front:accessory:tvcc:21#2"), info("front")]
        assert [entity.device_info for entity in b] == [info("back"), info("back:accessory:vde_camera:24")]
        # Losing the catalog disables media; it does not move the HA entity.
        front.runtime_data.inventory_devices.clear()
        front.runtime_data.api._request_json.side_effect = C300XAgentApiResponseError("archive unavailable")
        await a[0].async_update()
        assert not a[0].available and await a[0].stream_source() is None
        assert a[0].device_info == info("front:accessory:tvcc:21#2")
        assert front.runtime_data.accessory_cameras == {("tvcc", "21#2")}

    asyncio.run(run())


def test_failed_catalog_and_ineligible_source_clear_previous_view(tmp_path):
    async def run():
        entry = _Station()
        entities = []
        await camera.async_setup_entry(HomeAssistant(str(tmp_path)), entry, entities.extend)
        await entry.settle()
        read = entry.runtime_data.api._request_json
        read.return_value = {"ok": True, "items": [{**TVCC, "executable": False}, VDE]}
        await entities[0].async_update()
        assert await entities[0].stream_source() is None
        assert entities[1].available
        read.side_effect = C300XAgentApiResponseError("archive unavailable")
        await entities[1].async_update()
        assert all(not entity.available for entity in entities)
        assert await entities[1].stream_source() is None

    asyncio.run(run())


@pytest.mark.parametrize("ignore_cancel", [True, False])
def test_online_agent_restart_invalidates_catalog_and_supersedes_an_old_read(tmp_path, ignore_cancel):
    from custom_components.bticino_c300x.const import SIGNAL_AGENT_INFO_CHANGED

    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = _Station()
        cameras = []
        await camera.async_setup_entry(hass, entry, cameras.extend)
        await entry.settle()
        old_started, new_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def read(*_):
            if not old_started.is_set():
                old_started.set()
                if ignore_cancel:
                    with suppress(asyncio.CancelledError):
                        await release.wait()
                else:
                    await release.wait()
                return {"ok": True, "items": [TVCC]}
            new_started.set()
            await release.wait()
            return {"ok": True, "items": [VDE]}

        entry.runtime_data.api._request_json.side_effect = read
        update = asyncio.create_task(cameras[0].async_update())
        await old_started.wait()
        try:
            async_dispatcher_send(hass, SIGNAL_AGENT_INFO_CHANGED, entry.entry_id)
            await hass.async_block_till_done()
            assert new_started.is_set()
            assert all(not entity.available for entity in cameras)
        finally:
            release.set()
            await update
            await entry.tasks[-1]
        assert not cameras[0].available and await cameras[0].stream_source() is None
        assert cameras[1].available and (await cameras[1].stream_source()).endswith("/cameras/vde_camera_24/video")

    asyncio.run(run())


def test_cancelled_entity_update_does_not_cancel_a_shared_read(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = _Station()
        cameras = []
        await camera.async_setup_entry(hass, entry, cameras.extend)
        await entry.settle()
        started, release = asyncio.Event(), asyncio.Event()

        async def read(*_):
            started.set()
            await release.wait()
            return {"ok": True, "items": [VDE]}

        entry.runtime_data.api._request_json.side_effect = read
        update = asyncio.create_task(cameras[0].async_update())
        await started.wait()
        update.cancel()
        with pytest.raises(asyncio.CancelledError):
            await update
        assert not entry.tasks[-1].done()
        release.set()
        await entry.settle()
        assert not cameras[0].available and cameras[1].available

    asyncio.run(run())


def test_catalog_finishing_after_unload_cannot_add_entities(tmp_path):
    async def run():
        entry = _Station()
        started = asyncio.Event()

        async def late_read(*_):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return {"ok": True, "items": [TVCC]}

        entry.runtime_data.api._request_json.side_effect = late_read
        entities = []
        await camera.async_setup_entry(HomeAssistant(str(tmp_path)), entry, entities.extend)
        # A request must actually be in flight for this to cover late delivery.
        await asyncio.wait_for(started.wait(), 1)
        for cancel in entry.unloads:
            cancel()
        await entry.settle()
        assert not entities

    asyncio.run(run())


def test_named_sources_do_not_duplicate_the_fixed_default_camera(tmp_path, monkeypatch):
    from custom_components.bticino_c300x import unit_entity
    from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
    from custom_components.bticino_c300x.call_registry import C300XCallRegistry
    from custom_components.bticino_c300x.unit_platforms import C300XUnitCamera

    monkeypatch.setattr(unit_entity, "async_register_unit_device", lambda *_: None)

    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = _Station()
        entry.runtime_data.calls = registry = C300XCallRegistry()
        entry.runtime_data.capabilities["doorbell_video"] = True
        registry.set_units(normalize_outdoor_units({
            "default_unit": "20", "units": [{"id": "20", "where": "20", "default": True}],
        }))
        entities = []
        await camera.async_setup_entry(hass, entry, entities.extend)
        assert len(entities) == 2 and isinstance(entities[0], camera.C300XDoorbellCamera)
        assert entities[1].unit_id == "20"
        await entry.settle()
        named = [e for e in entities if e.unique_id.startswith("front_camera_")]
        assert len(named) == 2
        assert [e.unit_id for e in entities if isinstance(e, C300XUnitCamera)] == ["20"]
        await named[0].async_update()
        assert len(entities) == 4

    asyncio.run(run())


def test_catalog_removal_closes_only_that_cameras_webrtc(tmp_path, monkeypatch):
    from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS

    async def run():
        hass = HomeAssistant(str(tmp_path))
        provider = SimpleNamespace(
            async_is_supported=lambda url: url.startswith("rtsp://"),
            async_handle_async_webrtc_offer=AsyncMock(), async_close_session=Mock(),
        )
        hass.data[DATA_WEBRTC_PROVIDERS] = [provider]
        entry = _Station()
        cameras = []
        await camera.async_setup_entry(hass, entry, cameras.extend)
        await entry.settle()
        courtyard, garage = cameras
        for entity, session in zip(cameras, ("courtyard", "garage"), strict=True):
            entity.hass = hass
            entity.entity_id = f"camera.{entity.unique_id}"
            monkeypatch.setattr(entity, "async_write_ha_state", Mock())
            await entity.async_added_to_hass()
            assert entity.camera_capabilities.frontend_stream_types == {"web_rtc"}
            assert await entity.async_create_stream() is None
            await entity.async_handle_async_webrtc_offer("sdp", session, Mock())
        entry.runtime_data.api._request_json.return_value = {"ok": True, "items": [VDE]}
        await courtyard.async_update()
        await entry.settle()
        provider.async_close_session.assert_called_once_with("courtyard")
        garage.close_webrtc_session("garage")
        assert provider.async_close_session.call_count == 2

    asyncio.run(run())


def test_named_camera_has_only_its_own_retained_still(tmp_path):
    from test_stream_snapshot_store import jpeg

    from custom_components.bticino_c300x.scoped_media_index import MediaOrigin
    from custom_components.bticino_c300x.snapshots import StreamSnapshots

    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        entry = _Station()
        cameras = []
        await camera.async_setup_entry(hass, entry, cameras.extend)
        await entry.settle()
        courtyard, garage = cameras
        courtyard.hass = garage.hass = hass
        manager = StreamSnapshots(hass, entry)
        manager.notify = lambda: None
        hass.data.setdefault(DOMAIN, {})["stream_snapshots"] = {entry.entry_id: manager}
        try:
            wanted = jpeg((32, 24))
            await manager.save(wanted, "courtyard", origin=MediaOrigin(source_id=TVCC["id"]))
            await manager.save(jpeg((48, 32)), "same-address-unit", origin=MediaOrigin(unit_id="21_2"))
            courtyard.entity_id = "camera.courtyard"
            courtyard.async_write_ha_state = Mock()
            courtyard._refresh_still(entry.entry_id)
            assert courtyard.entity_picture.startswith("/api/camera_proxy/camera.courtyard?token=")
            assert await courtyard.async_camera_image() == wanted
            assert garage.entity_picture is None
            assert await garage.async_camera_image() is None
        finally:
            await manager.async_shutdown()

    asyncio.run(run())

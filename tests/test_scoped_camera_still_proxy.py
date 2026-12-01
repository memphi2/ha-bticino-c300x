"""HA's own camera image path serves each fixed camera its own retained still."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from homeassistant.components.camera import CameraImageView
from homeassistant.components.http import KEY_AUTHENTICATED
from homeassistant.config_entries import ConfigEntryState
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x.camera_media.scoped_source import (
    ScopedSourceCamera,
)
from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.media_history_scoped import Scope
from custom_components.bticino_c300x.scoped_media_index import MediaOrigin
from custom_components.bticino_c300x.snapshots import StreamSnapshots
from tests.test_identity_migration_registries import _entry, _hass


class FixedCamera(ScopedSourceCamera):
    def _source(self):
        raise AssertionError("Retained still requests must not look up live streams")


def test_camera_proxy_serves_only_the_cameras_own_current_still(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        cameras = {}
        managers = {}
        proxy = CameraImageView(SimpleNamespace(get_entity=cameras.get))
        hass.data[DOMAIN] = {"stream_snapshots": managers}
        app = web.Application()
        app["hass"] = hass

        async def station(name, data, kind="unit_id", address="21"):
            entry = _entry(hass, {CONF_STATION_ID: name}, 2)
            entry.runtime_data = object()
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            mgr = managers.setdefault(entry.entry_id, StreamSnapshots(hass, entry))
            mgr.notify = Mock()
            camera = FixedCamera(entry, Scope(kind, address))
            camera.hass = hass
            camera.entity_id = f"camera.{name}"
            cameras[camera.entity_id] = camera
            if data is not None:
                await mgr.save(data, name, origin=MediaOrigin(**{kind: address}))
            camera.async_write_ha_state = Mock()
            camera._refresh_still(entry.entry_id)
            return entry, mgr, camera

        def request(path, *, authenticated=False):
            req = make_mocked_request("GET", path, app=app)
            req[KEY_AUTHENTICATED] = authenticated
            return req

        async def body(camera, url=None, *, authenticated=False):
            url = url or f"/api/camera_proxy/{camera.entity_id}"
            return (await proxy.get(request(url, authenticated=authenticated), camera.entity_id)).body

        try:
            image, other = jpeg((32, 24)), jpeg((48, 32))
            entry, manager, gate = await station("front_entrance", image)
            _, _, foreign = await station("side_entrance", other)
            _, _, named = await station("garage", other, "source_id", "tvcc_21")
            _, _, empty = await station("back_entrance", None, "unit_id", "22")
            await manager.save(jpeg((64, 48)), "station")

            url = gate.entity_picture
            assert urlsplit(url).path == f"/api/camera_proxy/{gate.entity_id}"
            query = parse_qs(urlsplit(url).query)
            assert query["token"] == [gate.access_tokens[-1]]
            assert query["v"] == [gate._still_metadata["snapshot_latest"]]
            assert await body(gate, url) == image
            assert await body(gate, authenticated=True) == image
            assert await body(foreign, foreign.entity_picture) == other
            assert await body(named, authenticated=True) == other
            with pytest.raises(web.HTTPForbidden):
                await proxy.get(request(f"/api/camera_proxy/{gate.entity_id}?token={foreign.access_tokens[-1]}"),
                                gate.entity_id)

            # No still of its own: no picture, and no fallback to another camera's.
            assert empty.entity_picture is None
            with pytest.raises(web.HTTPInternalServerError):
                await body(empty, authenticated=True)

            # A disk read waits for the store's own lock instead of failing.
            async with manager.lock:
                pending = asyncio.ensure_future(body(gate, authenticated=True))
                await asyncio.sleep(0)
                assert not pending.done()
            assert await pending == image

            disk_job = manager.disk_job

            async def remove_during_read(*args):
                answer = await disk_job(*args)
                gate._source_removed = True
                return answer

            manager.disk_job = remove_during_read
            with pytest.raises(web.HTTPInternalServerError):
                await body(gate, authenticated=True)
            manager.disk_job = disk_job
            assert gate.entity_picture is None
            with pytest.raises(web.HTTPInternalServerError):
                await body(gate, authenticated=True)
            gate._source_removed = False

            manager.default_on = False
            with pytest.raises(web.HTTPInternalServerError):
                await body(gate, authenticated=True)
            manager.default_on = True
            assert await body(gate, authenticated=True) == image
        finally:
            for mgr in managers.values():
                await mgr.async_shutdown()
            await hass.async_stop(force=True)

    asyncio.run(run())

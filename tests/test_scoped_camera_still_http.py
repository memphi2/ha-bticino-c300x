"""Exact HA camera authority for retained pictures, including during disk I/O."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components.camera import DATA_COMPONENT, CameraImageView
from homeassistant.components.http import KEY_AUTHENTICATED, KEY_HASS_USER
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x.camera_media.scoped_source import (
    ScopedSourceCamera,
)
from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.media_history_scoped import Scope
from custom_components.bticino_c300x.scoped_camera_still_http import (
    C300XCameraStillView,
)
from custom_components.bticino_c300x.scoped_media_index import MediaOrigin
from custom_components.bticino_c300x.snapshots import StreamSnapshots
from tests.test_identity_migration_registries import _entry, _hass


class FixedCamera(ScopedSourceCamera):
    def _source(self):
        raise AssertionError("Retained still requests must not look up live streams")


def test_real_still_view_tokens_and_permissions_require_exact_current_camera(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        registry = er.async_get(hass)
        cameras = {}
        managers = {}
        hass.data[DATA_COMPONENT] = component = SimpleNamespace(get_entity=cameras.get)
        hass.data[DOMAIN] = {"stream_snapshots": managers}
        view = C300XCameraStillView()
        allowed = set()
        user = SimpleNamespace(permissions=SimpleNamespace(
            check_entity=lambda name, policy: policy == POLICY_READ and name in allowed,
        ))
        app = web.Application()
        app["hass"] = hass

        async def station(name, data, kind="unit_id", address="21"):
            entry = _entry(hass, {CONF_STATION_ID: name}, 2)
            entry.runtime_data = object()
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            mgr = managers[entry.entry_id] = StreamSnapshots(hass, entry)
            mgr.notify = Mock()
            camera = FixedCamera(entry, Scope(kind, address))
            camera.hass = hass
            uid = f"{name}_{address}"
            row = registry.async_get_or_create("camera", DOMAIN, uid, config_entry=entry,
                                               suggested_object_id=name)
            camera._attr_unique_id = uid
            camera.entity_id = row.entity_id
            cameras[camera.entity_id] = camera
            await mgr.save(data, name, origin=MediaOrigin(**{kind: address}))
            camera.async_write_ha_state = Mock()
            camera._refresh_still(entry.entry_id)
            return entry, mgr, camera

        def request(path, *, authenticated=False):
            req = make_mocked_request("GET", path, app=app)
            req[KEY_AUTHENTICATED] = authenticated
            if authenticated:
                req[KEY_HASS_USER] = user
            return req

        try:
            image, other = jpeg((32, 24)), jpeg((48, 32))
            entry, manager, gate = await station("front_entrance", image)
            second, _, foreign = await station("side_entrance", other)
            named_entry, _, named = await station("garage", other, "source_id", "tvcc_21")
            expected_url = gate.entity_picture
            path = urlsplit(expected_url).path
            token = parse_qs(urlsplit(expected_url).query)["token"][0]
            assert token == gate.state_attributes["access_token"]
            assert not view.requires_auth

            # Stock CameraView genuinely accepts the login, but cannot obtain scoped bytes now.
            allowed.add(foreign.entity_id)
            with pytest.raises(web.HTTPInternalServerError):
                await CameraImageView(component).get(request(path, authenticated=True), gate.entity_id)
            with pytest.raises(web.HTTPForbidden):
                await view.get(request(path, authenticated=True), entry.entry_id, gate.entity_id)
            with pytest.raises(web.HTTPForbidden):
                await view.get(request(path), entry.entry_id, gate.entity_id)
            with pytest.raises(web.HTTPForbidden):
                await view.get(request(f"{path}?token={foreign.access_tokens[-1]}"),
                               entry.entry_id, gate.entity_id)
            with pytest.raises(web.HTTPForbidden):
                await view.get(request(f"{path}?token={token}&token={token}"),
                               entry.entry_id, gate.entity_id)
            with pytest.raises(web.HTTPNotFound):
                await view.get(request(expected_url), second.entry_id, gate.entity_id)
            with pytest.raises(web.HTTPNotFound):
                await view.get(request(foreign.entity_picture), entry.entry_id, foreign.entity_id)

            response = await view.get(request(expected_url), entry.entry_id, gate.entity_id)
            assert (response.content_type, response.body) == ("image/jpeg", image)
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers["Referrer-Policy"] == "no-referrer"
            assert (await view.get(request(named.entity_picture), named_entry.entry_id, named.entity_id)).body == other
            allowed.add(gate.entity_id)
            req = request(path, authenticated=True)
            assert (await view.get(req, entry.entry_id, gate.entity_id)).body == image
            async with manager.lock:
                with pytest.raises(web.HTTPTooManyRequests):
                    await view.get(req, entry.entry_id, gate.entity_id)

            disk_job = manager.disk_job

            async def revoke(*args):
                answer = await disk_job(*args)
                allowed.remove(gate.entity_id)
                return answer

            manager.disk_job = revoke
            with pytest.raises(web.HTTPForbidden):
                await view.get(req, entry.entry_id, gate.entity_id)
            manager.disk_job = disk_job

            gate.async_update_token()
            assert (await view.get(request(expected_url), entry.entry_id, gate.entity_id)).body == image
            gate.async_update_token()
            with pytest.raises(web.HTTPForbidden):
                await view.get(request(expected_url), entry.entry_id, gate.entity_id)

            row = registry.async_update_entity(gate.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
            with pytest.raises(web.HTTPNotFound):
                await view.get(request(gate.entity_picture), entry.entry_id, gate.entity_id)
            registry.async_update_entity(row.entity_id, disabled_by=None)
            old_id, old_url = gate.entity_id, gate.entity_picture
            row = registry.async_update_entity(old_id, new_entity_id="camera.renamed_gate")
            cameras.pop(old_id)
            gate.entity_id = row.entity_id
            cameras[gate.entity_id] = gate
            with pytest.raises(web.HTTPNotFound):
                await view.get(request(old_url), entry.entry_id, old_id)
            assert (await view.get(request(gate.entity_picture), entry.entry_id, gate.entity_id)).body == image
            gate._source_removed = True
            assert gate.entity_picture is None
            with pytest.raises(web.HTTPNotFound):
                await view.get(request(old_url), entry.entry_id, gate.entity_id)
            gate._source_removed = False
            removed_url = gate.entity_picture
            registry.async_remove(gate.entity_id)
            with pytest.raises(web.HTTPNotFound):
                await view.get(request(removed_url), entry.entry_id, gate.entity_id)
        finally:
            for mgr in managers.values():
                await mgr.async_shutdown()
            await hass.async_stop(force=True)

    asyncio.run(run())

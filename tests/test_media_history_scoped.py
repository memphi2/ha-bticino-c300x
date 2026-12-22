"""Source-bound archive reads require artifact evidence and the target camera's grant."""

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from multidict import MultiDict
from test_media_history import clip, fixture
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.snapshot_identity import describe_snapshot


def scoped(tmp_path, monkeypatch):
    manager, _, request, view = fixture(tmp_path, monkeypatch)
    entry = manager.entry
    entry.data[CONF_STATION_ID] = "station"
    entry.domain, entry.runtime_data = DOMAIN, SimpleNamespace()
    manager.hass.config_entries = SimpleNamespace(async_get_entry=lambda key: entry if key == "one" else None)
    registry = {}
    for uid, camera in (
        ("station_doorbell_camera", "camera.station"), ("station_unit_21_camera", "camera.gate"),
        ("station_unit_20_camera", "camera.door"), ("station_camera_tvcc_21_2", "camera.tvcc"),
    ):
        registry[camera] = SimpleNamespace(
            id=camera, domain="camera", platform=DOMAIN, unique_id=uid, config_entry_id="one", disabled_by=None
        )
    from homeassistant.helpers import entity_registry as er

    monkeypatch.setattr(er, "async_get", lambda _: SimpleNamespace(
        async_get_entity_id=lambda domain, platform, uid: next((
            name for name, row in registry.items() if (row.domain, row.platform, row.unique_id) == (domain, platform, uid)
        ), None), async_get=registry.get,
    ))
    records = []
    # A stand-in list the tests change in place: derived anew on every use.
    from custom_components.bticino_c300x.scoped_media_index import derive

    monkeypatch.setattr(manager.scoped_index, "_derive", lambda: derive(records))
    request.query = MultiDict(unit_id="21")
    return manager, registry, records, request, view


async def image_record(manager, **scope):
    image, _ = manager.store.save(jpeg(), str(scope), 14)
    identity = describe_snapshot(manager.hass, "one", image.name, jpeg(), 14)
    return {"kind": "image", "at": image.captured_at, "identity": identity, **scope}


def test_exact_unit_or_camera_projector_and_downloads_never_use_legacy(tmp_path, monkeypatch):
    async def run():
        m, _, records, req, view = scoped(tmp_path, monkeypatch)
        legacy, _ = m.store.save(jpeg(), "legacy", 14)
        a = await image_record(m, unit_id="21")
        b = await image_record(m, unit_id="20")
        path = await clip(m)
        video = m.journal.captures.records[path.name]
        records.extend([a, b, {"kind": "video", "source_id": "tvcc_21_2",
                               "at": video["at"], "identity": video["clip"]}])
        # A legacy visit may have an exact current caller but no proof of captured pixels.
        m.journal.records["legacy"] = {"id": "legacy", "at": a["at"], "unit": "21", "clip": None,
            "snapshot": describe_snapshot(m.hass, "one", legacy.name, jpeg(), 14)}
        async def listing():
            return json.loads((await view.get(req, "one")).text)
        req["hass_user"].permissions.check_entity.side_effect = lambda name, _: name == "camera.gate"
        first = await listing()
        assert first["scope"] == {"unit_id": "21"}
        [item] = first["items"]
        assert set(item) == {"id", "kind", "at", "expires_at", "revision"}
        assert item["kind"] == "image" and (await view.get(req, "one", item["id"])).body == jpeg()
        req.query.clear()
        with pytest.raises(web.HTTPForbidden):
            await listing()
        with pytest.raises(web.HTTPForbidden):
            await view.get(req, "one", item["id"])
        req["hass_user"].permissions.check_entity.side_effect = lambda name, _: name == "camera.station"
        station_archive = await listing()
        assert len(station_archive["items"]) == 4
        assert (await view.get(req, "one", station_archive["items"][0]["id"])).status == 200
        req.query.add("unit_id", "21")
        with pytest.raises(web.HTTPForbidden):
            await view.get(req, "one", item["id"])
        req.query = MultiDict(source_id="tvcc_21_2")
        with pytest.raises(web.HTTPForbidden):
            await view.get(req, "one")
        req["hass_user"].permissions.check_entity.side_effect = lambda *_: True
        with pytest.raises(web.HTTPNotFound):
            await view.get(req, "one", item["id"])
        catalog = await listing()
        assert catalog["scope"] == {"source_id": "tvcc_21_2"}
        [movie] = catalog["items"]
        req.http_range = slice(0, 4)
        response = await view.get(req, "one", movie["id"])
        assert response.status == 206 and response.body == b"comp"
        req.query.clear()
        with pytest.raises(web.HTTPNotFound):
            await view.get(req, "one", movie["id"])
        unfiltered = await listing()
        assert "scope" not in unfiltered and len(unfiltered["items"]) == 4
        req.query.add("unit_id", "21")
        records.clear()
        assert (await listing())["items"] == []
        with pytest.raises(web.HTTPNotFound):
            await view.get(req, "one", unfiltered["items"][0]["id"])
    asyncio.run(run())


@pytest.mark.parametrize("pairs", [
    [("unit_id", "20"), ("unit_id", "21")], [("unit_id", "21"), ("source_id", "tvcc_21")],
    [("unit_id", "")], [("unit_id", "2__1")], [("source_id", "tvcc_21#2")],
    [("source_id", "vde_camera_" + "0"*24)], [("unit", "21")],
])
def test_invalid_scopes_never_fall_back_to_station(tmp_path, monkeypatch, pairs):
    async def run():
        m, _, _, req, view = scoped(tmp_path, monkeypatch)
        req.query = MultiDict(pairs)
        m.disk_job = AsyncMock(side_effect=AssertionError("disk before authorization"))
        with pytest.raises(web.HTTPBadRequest):
            await view.get(req, "one")
        m.disk_job.assert_not_called()
    asyncio.run(run())


@pytest.mark.parametrize("change", ["revoke", "foreign_entry", "disable", "unload", "drop_proof"])
@pytest.mark.parametrize("phase", ["list", "bytes"])
def test_scope_rechecked_after_each_disk_job(tmp_path, monkeypatch, change, phase):
    from homeassistant.config_entries import ConfigEntryState

    async def run():
        m, registry, records, req, view = scoped(tmp_path, monkeypatch)
        records.append(await image_record(m, unit_id="21"))
        [item] = json.loads((await view.get(req, "one")).text)["items"]
        job = m.disk_job
        async def changed(fn, *args):
            output = await job(fn, *args)
            if (phase == "bytes") != isinstance(output, bytes):
                return output
            if change == "foreign_entry":
                registry["camera.gate"].config_entry_id = "two"
            elif change == "disable":
                registry["camera.gate"].disabled_by = "user"
            elif change == "revoke":
                req["hass_user"].permissions.check_entity.return_value = False
            elif change == "unload":
                m.entry.state = ConfigEntryState.UNLOAD_IN_PROGRESS
            else:
                records[0]["unit_id"] = "20"
            return output
        m.disk_job = changed
        if phase == "list" and change == "drop_proof":
            assert json.loads((await view.get(req, "one")).text)["items"] == []
        else:
            with pytest.raises(web.HTTPException) as err:
                await view.get(req, "one", item["id"] if phase == "bytes" else None)
            assert err.value.status in (403, 404)
    asyncio.run(run())


def test_conflicts_and_changed_file_bytes_never_served(tmp_path, monkeypatch):
    async def run():
        m, _, records, req, view = scoped(tmp_path, monkeypatch)
        rec = await image_record(m, unit_id="21")
        records.extend([rec, {**rec, "unit_id": "20"}])
        assert json.loads((await view.get(req, "one")).text)["items"] == []
        records.pop()
        [item] = json.loads((await view.get(req, "one")).text)["items"]
        path = m.store.root / rec["identity"]["name"]
        st = path.stat()
        path.write_bytes(b"x"*st.st_size)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        with pytest.raises(web.HTTPNotFound):
            await view.get(req, "one", item["id"])
    asyncio.run(run())


def test_scoped_clip_requires_current_ctime_and_does_not_scan_or_use_a_legacy_link(tmp_path, monkeypatch):
    from custom_components.bticino_c300x.snapshot_store import SnapshotStore

    async def run():
        m, _, records, req, view = scoped(tmp_path, monkeypatch)
        path = await clip(m)
        old = m.journal.captures.records[path.name]
        record = {"kind": "video", "at": old["at"], "unit_id": "21", "identity": dict(old["clip"])}
        records.append(record)
        monkeypatch.setattr(SnapshotStore, "items", lambda *_: pytest.fail("full station archive scan"))
        [item] = json.loads((await view.get(req, "one")).text)["items"]
        changed = record["identity"].pop("changed_ns")
        assert json.loads((await view.get(req, "one")).text)["items"] == []
        record["identity"]["changed_ns"] = changed
        st = path.stat()
        path.write_bytes(b"x"*st.st_size)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        assert json.loads((await view.get(req, "one")).text)["items"] == []
        with pytest.raises(web.HTTPNotFound):
            await view.get(req, "one", item["id"])
    asyncio.run(run())


def test_real_registry_requires_exact_entry_even_for_an_admin(tmp_path):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.helpers import entity_registry as er

    from custom_components.bticino_c300x.media_history_scoped import (
        Scope,
        authorize_history,
    )
    from tests.test_identity_migration_registries import OLD, _entry, _hass

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {CONF_STATION_ID: OLD}, 2)
            other = _entry(hass, {CONF_STATION_ID: "other-station"}, 2)
            entry.runtime_data = object()
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            mgr = SimpleNamespace(entry=entry, closed=False)
            hass.data[DOMAIN] = {"stream_snapshots": {entry.entry_id: mgr}}
            request = SimpleNamespace(app={"hass": hass}, get=lambda _: SimpleNamespace(is_admin=True))
            registry = er.async_get(hass)
            for scope, suffix in (
                (None, "doorbell_camera"), (Scope("unit_id", "21"), "unit_21_camera"),
                (Scope("source_id", "tvcc_21_2"), "camera_tvcc_21_2"),
            ):
                uid = f"{OLD}_{suffix}"
                foreign = registry.async_get_or_create("camera", DOMAIN, uid, config_entry=other)
                with pytest.raises(web.HTTPForbidden):
                    authorize_history(request, entry.entry_id, scope)
                registry.async_remove(foreign.entity_id)
                valid = registry.async_get_or_create("camera", DOMAIN, uid, config_entry=entry)
                assert authorize_history(request, entry.entry_id, scope) == (entry, mgr, valid.id)
        finally:
            await hass.async_stop(force=True)
    asyncio.run(run())

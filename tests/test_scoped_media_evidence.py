"""An artifact can be scoped only at acquisition and keeps its exact local file identity."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from PIL import Image
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x import scoped_media_index as index
from custom_components.bticino_c300x.snapshots import StreamSnapshots

CLIP = {"name": f"doorbell_20260101_000000_{'a' * 32}.mp4",
        "signature": [1, 2, 3, 4], "changed_ns": 5}


def test_index_is_bounded_immutable_and_fails_closed_on_bad_disk_records(tmp_path, monkeypatch):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        owner = index.ScopedMediaIndex(hass, "one")
        owner.store = AsyncMock()
        unit = index.MediaOrigin(unit_id="21")
        monkeypatch.setattr(index, "MAX_SCOPED", {"image": 2, "video": 2})
        for i in range(3):
            identity = {**CLIP, "name": CLIP["name"].replace("a" * 32, f"{i:032x}")}
            await owner.add("video", i + 1, unit, identity)
        records = owner.records()
        assert [r["at"] for r in records] == [3, 2]
        records[0]["identity"]["signature"].clear()
        assert owner.records()[0]["identity"]["signature"] == [1, 2, 3, 4]
        with pytest.raises(ValueError, match="rebind"):
            await owner.add("video", 4, index.MediaOrigin(source_id="tvcc_21"), unit_clip := owner.records()[0]["identity"])
        for corrupt in (
            {"unit_id": "21", "source_id": "tvcc_21"},
            {"unit_id": "21_", "identity": unit_clip},
            {"unit_id": "21", "identity": {k: v for k, v in CLIP.items() if k != "changed_ns"}},
            {"source_id": "tvcc_21", "visit_id": "a" * 32},
            {"visit_id": None, "unit_id": "21"},
            {"unit_id": "21", "at": True},
            {"unit_id": "21", "at": float("nan")},
        ):
            owner.store.async_load.return_value = [{"kind": "video", "at": 1, "identity": CLIP, **corrupt}]
            await owner.load()
            assert owner.records() == []
        legit = {"kind": "video", "at": 1, "identity": CLIP, "unit_id": "21"}
        owner.store.async_load.return_value = [legit, {**legit, "unit_id": "22"}]
        await owner.load()
        assert not owner.records()
        owner.store.async_load.return_value = [legit] * 3
        await owner.load()
        assert not owner.records()

    asyncio.run(run())


def test_station_artifact_cannot_be_rebound_or_mistaken_for_visit(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        manager = StreamSnapshots(hass, SimpleNamespace(entry_id="one", data={}, options={}))
        manager.notify = lambda: None
        # Same pixels and same session do not authorize backfilling a legacy file.
        data = jpeg()
        await manager.save(data, "shared")
        with pytest.raises(ValueError, match="existing snapshot"):
            await manager.save(data, "shared", origin=index.MediaOrigin(unit_id="21"))
        assert not manager.scoped_index.records()
        visit = "a" * 32
        await manager.save(data, "guarded", origin=index.MediaOrigin(unit_id="21", visit_id=visit))
        record, = manager.scoped_index.records()
        assert record["visit_id"] == visit and record["unit_id"] == "21"
        assert "source_id" not in record
        await manager.async_shutdown()

    asyncio.run(run())


def test_station_poster_and_latest_alias_exclude_child_after_restart_without_index(tmp_path):
    from io import BytesIO

    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        entry = SimpleNamespace(entry_id="one", data={}, options={})
        manager = StreamSnapshots(hass, entry)
        manager.notify = lambda: None
        station = jpeg()
        output = BytesIO()
        Image.new("RGB", (32, 32), "blue").save(output, "JPEG")
        child = output.getvalue()
        await manager.save(station, "station")
        scoped = await manager.save(child, "child", origin=index.MediaOrigin(source_id="tvcc_21"))
        assert manager.preview == station
        assert not scoped.station_preview
        await manager.async_shutdown()
        await index.async_remove_scoped_index(hass, entry.entry_id)
        restored = StreamSnapshots(hass, entry)
        restored.notify = lambda: None
        await restored.scoped_index.load()
        assert not restored.scoped_index.records()
        await restored.refresh()
        assert restored.preview == station
        assert await restored.disk_job(restored.store.read, "latest", 14) == station
        assert await restored.disk_job(restored.store.read, scoped.name, 14) == child
        await restored.async_shutdown()

    asyncio.run(run())


def test_lost_scoped_offer_during_index_write_does_not_publish_or_remove_existing_image(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        manager = StreamSnapshots(hass, SimpleNamespace(entry_id="one", data={}, options={}))
        manager.notify = lambda: None
        data = jpeg()
        existing = await manager.save(data, "prior", origin=index.MediaOrigin(source_id="tvcc_23"))
        records = manager.scoped_index.records()
        current = True
        save = manager.scoped_index.store.async_save

        async def retire_after_write(value):
            nonlocal current
            await save(value)
            current = False

        manager.scoped_index.store.async_save = retire_after_write
        with pytest.raises(ValueError, match="owner changed"):
            await manager.save(data, "new", origin=index.MediaOrigin(unit_id="21"), is_current=lambda: current)
        assert manager.scoped_index.records() == records
        assert await manager.scoped_index.store.async_load() == records
        assert list(manager.store.root.glob("*.jpg")) == [manager.store.root / existing.name]
        assert manager.preview is None
        await manager.async_shutdown()

    asyncio.run(run())


def test_attributions_of_kept_files_are_not_pushed_out_by_newer_ones(tmp_path):
    """A busy door: more associations than the old 256, images and clips mixed."""
    import time

    from custom_components.bticino_c300x.media_owner import indexed_image_owners

    async def run():
        hass = HomeAssistant(str(tmp_path))
        owner = index.ScopedMediaIndex(hass, "one")
        owner.store = AsyncMock()
        unit = index.MediaOrigin(unit_id="21")
        now = time.time()
        expired = {"name": f"c300x-{int((now - 20 * 86400) * 1000):013d}-{'f' * 32}.jpg",
                   "signature": [1, 2, 3, 4], "sha256": "e" * 64}
        await owner.add("image", now - 20 * 86400, unit, expired)
        for i in range(400):
            at = now - 400 + i
            image = {"name": f"c300x-{int(at * 1000):013d}-{i:032x}.jpg", "signature": [1, 2, 3, 4], "sha256": "e" * 64}
            await owner.add("image", at, unit, image)
            clip = {**CLIP, "name": CLIP["name"].replace("a" * 32, f"{i:032x}")}
            await owner.add("video", at, unit, clip)
        records = owner.records()
        assert len([r for r in records if r["kind"] == "image"]) == 401
        assert len([r for r in records if r["kind"] == "video"]) == 400
        # An expired association proves nothing and goes with the next write.
        await owner.add("video", now, unit, {**CLIP, "name": CLIP["name"].replace("a" * 32, "b" * 32)}, retention_days=14)
        records = owner.records()
        assert expired["name"] not in {r["identity"]["name"] for r in records}
        assert len(records) == 801
        proofs = owner.scope_proofs("unit_id", "21")
        assert len(proofs) == 801
        stream = owner.scope_images("unit_id", "21")
        assert iter(stream) is stream
        assert [row["identity"]["name"] for row in stream] == [
            row["identity"]["name"] for row in records if row["kind"] == "image"
        ]
        oldest = min((r for r in records if r["kind"] == "image"), key=lambda r: r["at"])
        assert indexed_image_owners(None, owner, oldest["identity"]["name"]) == ("station", "unit:21")
        # What was saved loads again in full.
        owner.store.async_load.return_value = owner.store.async_save.call_args.args[0]
        await owner.load()
        assert len(owner.records()) == 801

    asyncio.run(run())


def test_a_record_from_the_future_counts_once_its_time_has_come(tmp_path, monkeypatch):
    """The derived lookups are cached per change; the clock check runs on every read."""
    import time

    async def run():
        hass = HomeAssistant(str(tmp_path))
        owner = index.ScopedMediaIndex(hass, "one")
        owner.store = AsyncMock()
        now = time.time()
        later = now + 2 * 86400
        image = {"name": f"c300x-{int(later * 1000):013d}-{'c' * 32}.jpg", "signature": [1, 2, 3, 4], "sha256": "e" * 64}
        await owner.add("image", later, index.MediaOrigin(unit_id="21"), image)
        assert owner.scope_proofs("unit_id", "21") == {}
        assert list(owner.scope_images("unit_id", "21")) == []
        derived = owner._derived
        monkeypatch.setattr(index.time, "time", lambda: later)
        assert list(owner.scope_proofs("unit_id", "21")) == [("image", image["name"])]
        assert [row["identity"]["name"] for row in owner.scope_images("unit_id", "21")] == [image["name"]]
        # Without a write in between: the same derived data, read again.
        assert owner._derived is derived

    asyncio.run(run())

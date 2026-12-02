"""Each device's "Save images" switch saves and shows only that device's images."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from multidict import MultiDict
from test_media_history_scoped import scoped
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x import switch_save_images as module
from custom_components.bticino_c300x.media_history_scoped import Scope
from custom_components.bticino_c300x.scoped_camera_stills import (
    async_scoped_camera_image,
    scoped_camera_image_metadata,
)
from custom_components.bticino_c300x.scoped_media_index import MediaOrigin


def history(tmp_path, monkeypatch):
    manager, _, _, request, view = scoped(tmp_path, monkeypatch)
    # The live manager's own index, not the fixture's stand-in list.
    monkeypatch.delattr(manager.scoped_index, "_derive")
    request["hass_user"].permissions.check_entity.side_effect = lambda *_: True
    return manager, request, view


async def names(manager, view, request, **query):
    request.query = MultiDict(query)
    items = json.loads((await view.get(request, "one")).text)["items"]
    return len(items)


def test_a_device_switched_off_neither_saves_nor_shows_its_images(tmp_path, monkeypatch):
    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        await manager.save(jpeg(), "station")
        await manager.save(jpeg(), "station-of-21", unit="21")
        await manager.save(jpeg(), "still-of-21", origin=MediaOrigin(unit_id="21"))
        await manager.save(jpeg(), "still-of-20", origin=MediaOrigin(unit_id="20"))
        assert await names(manager, view, request) == 4
        assert await names(manager, view, request, unit_id="21") == 2
        assert scoped_camera_image_metadata(manager.hass, manager.entry, Scope("unit_id", "21"))

        await manager.async_set_saving("unit:21", False)
        # Saving stops for this unit only, also for station images of its calls.
        for origin, unit in ((MediaOrigin(unit_id="21"), None), (None, "21")):
            with pytest.raises(ValueError, match="disabled"):
                await manager.save(jpeg(), f"refused-{unit}", origin=origin, unit=unit)
        await manager.save(jpeg(), "still-of-20-later", origin=MediaOrigin(unit_id="20"))
        # Its images are hidden from history and still display; the files stay.
        assert await names(manager, view, request, unit_id="21") == 0
        assert await names(manager, view, request, unit_id="20") == 2
        assert await names(manager, view, request) == 3
        assert scoped_camera_image_metadata(manager.hass, manager.entry, Scope("unit_id", "21")) == {}
        assert len(list(manager.store.root.glob("*.jpg"))) == 5

        await manager.async_set_saving("station", False)
        with pytest.raises(ValueError, match="disabled"):
            await manager.save(jpeg(), "refused-station")
        assert manager.preview is None
        assert await names(manager, view, request) == 2
        assert await names(manager, view, request, unit_id="20") == 2

        await manager.async_set_saving("unit:21", True)
        await manager.async_set_saving("station", True)
        assert await names(manager, view, request) == 5
        assert manager.preview is not None
        await manager.async_shutdown()

    asyncio.run(run())


def test_the_station_preview_follows_the_unit_of_its_newest_image(tmp_path, monkeypatch):
    async def run():
        manager, _, _ = history(tmp_path, monkeypatch)
        await manager.save(jpeg(), "station-of-21", unit="21")
        assert manager.preview is not None
        await manager.async_set_saving("unit:21", False)
        assert manager.preview is None
        await manager.refresh()
        assert manager.preview is None
        await manager.async_set_saving("unit:21", True)
        assert manager.preview is not None
        await manager.async_shutdown()

    asyncio.run(run())


def test_a_camera_without_an_accessory_device_follows_the_station(tmp_path, monkeypatch):
    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        runtime = manager.entry.runtime_data = SimpleNamespace(inventory_devices=set(), saved_inventory_bindings=set())
        await manager.save(jpeg(), "camera", origin=MediaOrigin(source_id="tvcc_21_2"))
        await manager.async_set_saving("station", False)
        # On the station's device: the station's switch.
        assert await names(manager, view, request, source_id="tvcc_21_2") == 0
        with pytest.raises(ValueError, match="disabled"):
            await manager.save(jpeg(), "refused", origin=MediaOrigin(source_id="tvcc_21_2"))
        # On its own accessory device: its own switch.
        runtime.inventory_devices = {("tvcc", "21#2")}
        assert await names(manager, view, request, source_id="tvcc_21_2") == 1
        await manager.async_set_saving("source:tvcc_21_2", False)
        assert await names(manager, view, request, source_id="tvcc_21_2") == 0
        await manager.async_shutdown()

    asyncio.run(run())


def test_every_device_with_a_camera_gets_a_config_switch(monkeypatch):
    tracked, signals, added = [], [], []
    monkeypatch.setattr(module, "async_track_outdoor_units", lambda *args: tracked.append(args[3]))
    monkeypatch.setattr(module, "async_dispatcher_connect", lambda _hass, signal, target: signals.append(target))
    runtime = SimpleNamespace(
        capabilities={"doorbell_video": {"supported": True}},
        # An inventory camera without a configured camera gets no switch.
        inventory_devices={("tvcc", "21#2"), ("tvcc", "21#3"), ("actuator", "5")},
        saved_inventory_bindings=set(), accessory_cameras=set(),
    )
    entry = SimpleNamespace(
        entry_id="one", title="C300X", data={"station_id": "c300x-0123456789ab"}, options={"video_enabled": True},
        runtime_data=runtime, async_on_unload=lambda _: None,
    )
    entities = []
    module.async_add_save_images_switches(None, entry, entities, added.extend)
    [station] = entities
    # The camera catalog placed a camera on the accessory device.
    runtime.accessory_cameras = {("tvcc", "21#2")}
    signals[0]("other")
    assert added == []
    signals[0]("one")
    signals[0]("one")
    [accessory] = added
    [unit_switch] = tracked[0](SimpleNamespace(id="21", name="Gate", where="21"))
    assert (station._owner, accessory._owner, unit_switch._owner) == ("station", "source:tvcc_21_2", "unit:21")
    assert station.unique_id == "c300x-0123456789ab_stream_snapshots"
    assert accessory.unique_id == "c300x-0123456789ab_save_images_tvcc_21_2"
    assert unit_switch.unique_id == "c300x-0123456789ab_unit_21_save_images"
    for switch in (station, accessory, unit_switch):
        assert switch.entity_category is EntityCategory.CONFIG
    assert accessory.device_info == DeviceInfo(identifiers={("bticino_c300x", "c300x-0123456789ab:accessory:tvcc:21#2")})


def test_a_unit_camera_shows_its_newest_image_and_a_source_never_a_display_image(tmp_path, monkeypatch):
    """The right picture in the right window: by capture time, by attribution."""
    from custom_components.bticino_c300x.snapshot_identity import describe_snapshot

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        unit = Scope("unit_id", "20")

        async def saved(*args, **kwargs):
            await asyncio.sleep(0.01)
            return await manager.save(*args, **kwargs)

        await saved(jpeg(), "still-of-20", origin=MediaOrigin(unit_id="20"))
        display = await saved(jpeg(), "display-of-20", unit="20")
        # The station's display image of unit 20's ring is newer: it wins.
        assert scoped_camera_image_metadata(manager.hass, manager.entry, unit)["snapshot_latest"] == display.name
        still = await saved(jpeg(), "later-still-of-20", origin=MediaOrigin(unit_id="20"))
        assert scoped_camera_image_metadata(manager.hass, manager.entry, unit)["snapshot_latest"] == still.name
        # Unattributed and other units' display images never show for unit 20.
        await saved(jpeg(), "plain-display")
        await saved(jpeg(), "display-of-21", unit="21")
        assert scoped_camera_image_metadata(manager.hass, manager.entry, unit)["snapshot_latest"] == still.name
        assert await names(manager, view, request, unit_id="20") == 3

        # A display image associated with a camera source is refused there.
        camera = Scope("source_id", "tvcc_21_2")
        plain = await saved(jpeg(), "display-for-camera")
        identity = describe_snapshot(manager.hass, "one", plain.name, (manager.store.root / plain.name).read_bytes(), 14)
        await manager.scoped_index.add("image", plain.captured_at, MediaOrigin(source_id="tvcc_21_2"), identity)
        assert scoped_camera_image_metadata(manager.hass, manager.entry, camera) == {}
        assert await names(manager, view, request, source_id="tvcc_21_2") == 0
        own = await saved(jpeg(), "camera-still", origin=MediaOrigin(source_id="tvcc_21_2"))
        assert scoped_camera_image_metadata(manager.hass, manager.entry, camera)["snapshot_latest"] == own.name
        assert await names(manager, view, request, source_id="tvcc_21_2") == 1
        await manager.async_shutdown()

    asyncio.run(run())


def test_a_still_update_with_a_full_index_does_not_recompute_it(tmp_path, monkeypatch):
    """Each camera recomputes its still on every image change: that must not walk the index."""
    import time

    from custom_components.bticino_c300x import media_history_scoped
    from custom_components.bticino_c300x import scoped_media_index as index_module

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        newest = await manager.save(jpeg(), "still-of-20", origin=MediaOrigin(unit_id="20"))
        index = manager.scoped_index
        now = time.time()
        filler = [
            {"kind": "image", "at": now - 1000 - i, "unit_id": "21",
             "identity": {"name": f"c300x-{int((now - 1000 - i) * 1000):013d}-s{i:032x}.jpg",
                          "signature": [1, 2, 3, 4], "sha256": "e" * 64}}
            for i in range(index_module.MAX_SCOPED["image"] - 1)
        ]
        rows = [*index.records(), *filler]
        index.store = SimpleNamespace(async_load=AsyncMock(return_value=rows), async_save=AsyncMock())
        await index.load()
        assert len(index.records()) == len(rows)
        derived = []
        whole = getattr(media_history_scoped, "proofs_by_scope", None)
        monkeypatch.setattr(media_history_scoped, "proofs_by_scope", lambda raw: derived.append(1) or whole(raw),
                            raising=False)

        def no_copy():
            raise AssertionError("the whole index is copied")

        monkeypatch.setattr(index, "records", no_copy)
        unit = Scope("unit_id", "20")
        for _ in range(50):
            assert scoped_camera_image_metadata(manager.hass, manager.entry, unit)["snapshot_latest"] == newest.name
        assert derived == [1]
        # A new association is seen at once, derived once more.
        later = await manager.save(jpeg(), "later-still-of-20", origin=MediaOrigin(unit_id="20"))
        assert scoped_camera_image_metadata(manager.hass, manager.entry, unit)["snapshot_latest"] == later.name
        assert derived == [1, 1]
        monkeypatch.undo()
        await manager.async_shutdown()

    asyncio.run(run())


def test_a_station_image_whose_attribution_failed_stays_the_stations(tmp_path, monkeypatch):
    from custom_components.bticino_c300x import snapshots

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        # The unit association cannot be recorded (the file changed meanwhile).
        monkeypatch.setattr(snapshots, "describe_snapshot", lambda *args: None)
        await manager.save(jpeg(), "display-of-20", unit="20")
        assert await names(manager, view, request, unit_id="20") == 0
        await manager.async_set_saving("unit:20", False)
        # Preview and history agree: the image is the station's only.
        assert manager.preview is not None
        assert await names(manager, view, request) == 1
        await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("second", ["unit:21", "unit:20"])
def test_concurrent_switch_turns_keep_memory_and_store_alike(tmp_path, monkeypatch, second):
    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        stored = []

        async def write(data):
            if len(stored) == 1:
                raise OSError("disk full")
            stored.append(data["devices"])

        manager.settings = SimpleNamespace(async_save=write)
        # Both turns come in while an image is being stored.
        await manager.lock.acquire()
        first = asyncio.ensure_future(manager.async_set_saving("unit:20", False))
        then = asyncio.ensure_future(manager.async_set_saving(second, second == "unit:20"))
        await asyncio.sleep(0)
        manager.lock.release()
        await first
        with pytest.raises(OSError):
            await then
        # The failed turn is undone in memory; nothing unwritten stays.
        assert stored == [{"unit:20": False}]
        assert manager.devices == stored[-1]
        await manager.async_shutdown()

    asyncio.run(run())


def test_history_requests_with_a_full_index_do_not_recompute_it(tmp_path, monkeypatch):
    import time

    from custom_components.bticino_c300x import scoped_media_index as index_module

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        await manager.save(jpeg(), "still-of-20", origin=MediaOrigin(unit_id="20"))
        await manager.save(jpeg(), "station")
        index = manager.scoped_index
        now = time.time()
        filler = [
            {"kind": "image", "at": now - 1000 - i, "unit_id": "21",
             "identity": {"name": f"c300x-{int((now - 1000 - i) * 1000):013d}-s{i:032x}.jpg",
                          "signature": [1, 2, 3, 4], "sha256": "e" * 64}}
            for i in range(index_module.MAX_SCOPED["image"] - 1)
        ]
        rows = [*index.records(), *filler]
        index.store = SimpleNamespace(async_load=AsyncMock(return_value=rows), async_save=AsyncMock())
        await index.load()
        derived = []
        whole = getattr(index_module, "derive", None)
        monkeypatch.setattr(index_module, "derive", lambda raw: derived.append(1) or whole(raw), raising=False)

        def no_copy():
            raise AssertionError("the whole index is copied")

        monkeypatch.setattr(index, "records", no_copy)
        for _ in range(5):
            assert await names(manager, view, request, unit_id="20") == 1
            assert await names(manager, view, request) == 2
        assert derived == [1]
        monkeypatch.undo()
        await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("stored", [{}, {"unit:20": False}])
def test_a_switch_turn_cancelled_before_its_write_changes_nothing(tmp_path, monkeypatch, stored):
    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        manager.devices = dict(stored)
        manager.settings = SimpleNamespace(async_save=AsyncMock())
        # An image is being stored: the turn waits for the lock.
        await manager.lock.acquire()
        turning = asyncio.ensure_future(manager.async_set_saving("unit:20", not manager.saves("unit:20")))
        await asyncio.sleep(0)
        turning.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turning
        manager.lock.release()
        manager.settings.async_save.assert_not_awaited()
        assert manager.devices == stored
        await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("cancel", ["later_turn", "writing_turn"])
def test_overlapping_turns_of_one_switch_keep_memory_and_store_alike(tmp_path, monkeypatch, cancel):
    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        stored = [{}]
        writing, finish = asyncio.Event(), asyncio.Event()

        async def write(data):
            writing.set()
            await finish.wait()
            stored.append(data["devices"])

        manager.settings = SimpleNamespace(async_save=write)
        off = asyncio.ensure_future(manager.async_set_saving("unit:20", False))
        await writing.wait()
        on = asyncio.ensure_future(manager.async_set_saving("unit:20", True))
        await asyncio.sleep(0)
        # One of the two turns is cancelled while the first one's write is pending.
        (on if cancel == "later_turn" else off).cancel()
        await asyncio.sleep(0)
        finish.set()
        results = await asyncio.gather(off, on, return_exceptions=True)
        assert isinstance(results[0 if cancel == "writing_turn" else 1], asyncio.CancelledError)
        # A write that had begun completes; memory always says what the store says.
        assert manager.devices == stored[-1]
        assert stored[1] == {"unit:20": False}
        assert len(stored) == (2 if cancel == "later_turn" else 3)
        # No display read stays paused once the turns are over.
        assert manager.pausing == {}
        await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("owner", ["station", "unit:21"])
@pytest.mark.parametrize("write", ["slow", "failing"])
def test_a_turn_to_off_hides_the_images_while_it_is_written(tmp_path, monkeypatch, owner, write):
    """Preview, history, media browser and camera hide at once; a failed write brings them back."""

    from custom_components.bticino_c300x import snapshots

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        await manager.save(jpeg(), "station-of-21", unit="21")
        await manager.save(jpeg(), "still-of-21", origin=MediaOrigin(unit_id="21"))
        images = [row["identity"]["name"] for row in manager.scoped_index.scope_images("unit_id", "21")]
        signals = []
        monkeypatch.setattr(snapshots, "async_dispatcher_send", lambda *args: signals.append(args[1:]))
        written = asyncio.Event()

        async def gated_write(data):
            await written.wait()
            if write == "failing":
                raise OSError("disk full")

        def shown():
            camera = scoped_camera_image_metadata(manager.hass, manager.entry, Scope("unit_id", "21"))
            return (manager.preview is not None, bool(camera),
                    sorted(manager.image_shown(name) for name in images))

        manager.settings = SimpleNamespace(async_save=gated_write)
        assert len(images) == 2 and shown() == (True, True, [True, True])
        # The station's switch hides its display image; the unit's hides both.
        hidden = (False, True, [False, True]) if owner == "station" else (False, False, [False, False])
        switching = asyncio.ensure_future(manager.async_set_saving(owner, False))
        await asyncio.sleep(0)
        # The write has not finished: the images are hidden already, and the
        # card, media browser and cameras were told.
        assert manager.saves(owner) and shown() == hidden
        if owner == "unit:21":
            # The unit camera answers at once, without waiting for the turn's lock.
            assert await asyncio.wait_for(
                async_scoped_camera_image(manager.hass, manager.entry, Scope("unit_id", "21")), 1,
            ) is None
        assert signals
        signals.clear()
        written.set()
        if write == "failing":
            with pytest.raises(OSError):
                await switching
            assert manager.saves(owner) and shown() == (True, True, [True, True])
            assert signals
        else:
            await switching
            assert not manager.saves(owner) and shown() == hidden
        assert manager.pausing == {}
        left = 2 if write == "failing" else 1 if owner == "station" else 0
        assert await names(manager, view, request) == left
        await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("owner", ["station", "unit:21"])
@pytest.mark.parametrize("write", ["slow", "failing"])
@pytest.mark.parametrize("first", ["store", "turn"])
def test_a_store_during_a_turn_to_off_follows_the_stored_switch(tmp_path, monkeypatch, owner, write, first):
    """The pause only hides: a store is judged by the switch as stored, and then shows as its device does.

    A store under way when the turn begins is written; one that waits for
    the turn is written only when the turn's write failed. After a turn to off
    that succeeded, a written image is hidden like every image of the device
    switched off, and its file stays.
    """

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        written = asyncio.Event()

        async def gated_write(data):
            await written.wait()
            if write == "failing":
                raise OSError("disk full")

        manager.settings = SimpleNamespace(async_save=gated_write)
        switching = []

        def turn():
            switching.append(asyncio.ensure_future(manager.async_set_saving(owner, False)))

        def store(**kwargs):
            if owner == "station":
                return manager.save(jpeg(), "during-the-turn", **kwargs)
            return manager.save(jpeg(), "during-the-turn", origin=MediaOrigin(unit_id="21"), **kwargs)

        if first == "store":
            # The store holds the lock: the turn begins while it writes.
            item = await store(writing=turn)
            written.set()
        else:
            turn()
            await asyncio.sleep(0)
            storing = asyncio.ensure_future(store())
            await asyncio.sleep(0)
            written.set()
        if write == "failing":
            with pytest.raises(OSError):
                await switching[0]
        else:
            await switching[0]
        if first == "turn":
            if write == "failing":
                item = await storing
            else:
                with pytest.raises(ValueError, match="disabled"):
                    await storing
                item = None
        stored = write == "failing" or first == "store"
        assert (item is not None) == stored
        assert len(list(manager.store.root.glob("*.jpg"))) == int(stored)
        assert manager.saves(owner) == (write == "failing") and manager.pausing == {}
        if item is not None:
            assert manager.image_shown(item.name) == (write == "failing")
            # The station preview shows the newest station image.
            assert (manager.preview is not None) == (owner == "station" and write == "failing")
        assert await names(manager, view, request) == int(write == "failing")
        await manager.async_shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("owner", ["station", "unit:21"])
def test_off_on_off_keeps_the_images_hidden_until_the_last_turn_is_written(tmp_path, monkeypatch, owner):
    """A turn to off pauses whatever is stored: here off, while an earlier turn to on waits to be written."""

    async def run():
        manager, request, view = history(tmp_path, monkeypatch)
        await manager.save(jpeg(), "station-of-21", unit="21")
        name = next(iter(manager.scoped_index.scope_images("unit_id", "21")))["identity"]["name"]
        await manager.async_set_saving(owner, False)
        writes = asyncio.Queue()

        async def gated_write(data):
            gate = asyncio.Event()
            await writes.put((data["devices"][owner], gate))
            await gate.wait()

        manager.settings = SimpleNamespace(async_save=gated_write)
        on = asyncio.ensure_future(manager.async_set_saving(owner, True))
        enabled, gate = await writes.get()
        off = asyncio.ensure_future(manager.async_set_saving(owner, False))
        await asyncio.sleep(0)
        assert enabled and not manager.image_shown(name)
        gate.set()
        await on
        # The turn to on is written; the turn to off that followed is not yet.
        enabled, gate = await writes.get()
        assert not enabled and manager.saves(owner)
        assert not manager.image_shown(name) and manager.preview is None
        gate.set()
        await off
        assert not manager.saves(owner) and not manager.image_shown(name) and manager.pausing == {}
        await manager.async_shutdown()

    asyncio.run(run())

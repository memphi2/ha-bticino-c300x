"""A station capture is listed in the history of the outdoor unit whose call it shows."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from multidict import MultiDict
from test_media_history_scoped import scoped
from test_stream_snapshot_capture import bmp, drain
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x import snapshot_capture as capture
from custom_components.bticino_c300x.call_registry import C300XCallRegistry

CALL = "0badc0de-1"


def station(tmp_path, monkeypatch):
    manager, _, _, request, view = scoped(tmp_path, monkeypatch)
    # The live manager's own index, not the fixture's stand-in list.
    monkeypatch.delattr(manager.scoped_index, "_derive")
    registry = C300XCallRegistry()
    manager.entry.data["video_enabled"] = True
    manager.entry.runtime_data = SimpleNamespace(
        api=SimpleNamespace(async_doorbell_snapshot=AsyncMock(return_value=(bmp(), "image/bmp"))),
        capabilities={"doorbell_video": {"supported": True}}, calls=registry,
    )
    monkeypatch.setattr(capture, "snapshot_options", lambda _: SimpleNamespace(
        delay_seconds=0, size=(688, 480), timestamp=False,
    ))
    request["hass_user"].permissions.check_entity.side_effect = lambda *_: True
    return manager, registry, request, view


def fire(manager, registry, key, data, *, call_event=True, seq="1"):
    if call_event:
        registry.apply_event(key, data)
    unit = registry.call(CALL).unit if registry.call(CALL) is not None else None
    manager.capture._event(SimpleNamespace(data={
        "entry_id": "one", "event_type": key, "event_at": seq, "source_event_id": f"native-a-{seq}",
        "call_id": CALL, "unit": unit, "data": data,
    }))


async def listing(view, request, **query):
    request.query = MultiDict(query)
    return json.loads((await view.get(request, "one")).text)["items"]


@pytest.mark.parametrize("case", ["ring", "ring_identified_later", "view"])
def test_station_capture_is_listed_under_the_unit_of_its_call(tmp_path, monkeypatch, case):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        if case == "view":
            fire(manager, registry, "call_view_started", {"call_id": CALL, "unit": "20"})
            fire(manager, registry, "doorbell_view_requested", {"raw": "*8*1#5#4#20*11##"}, call_event=False)
        else:
            ring = {"call_id": CALL, "press_seq": 1, "unit": None if case != "ring" else "20",
                    "attribution": "pending" if case != "ring" else "caller_frame"}
            fire(manager, registry, "doorbell_pressed", ring)
            if case == "ring_identified_later":
                registry.apply_event("call_caller_identified", {
                    "call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame",
                })
        await drain(manager)
        assert manager.latest is not None and manager.preview is not None
        [item] = await listing(view, request, unit_id="20")
        assert (await view.get(request, "one", item["id"])).body == manager.image
        assert await listing(view, request, unit_id="21") == []
        # The image stays the station's own.
        assert [i["id"] for i in await listing(view, request)] != []
        manager.close()

    asyncio.run(run())


@pytest.mark.parametrize("attribution", ["pending", "default_fallback", "other_press", "joined"])
def test_station_capture_without_a_named_unit_stays_unattributed(tmp_path, monkeypatch, attribution):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        if attribution == "joined":
            # A stream image already under way when the ring came in.
            gate = asyncio.Event()
            api = manager.entry.runtime_data.api.async_doorbell_snapshot

            async def held(*size):
                await gate.wait()
                return bmp(), "image/bmp"

            api.side_effect = held
            manager.capture.capture_requested("stream")
            await asyncio.sleep(0)
        ring = {"call_id": CALL, "press_seq": 1, "unit": "20",
                "attribution": "caller_frame" if attribution in ("other_press", "joined") else attribution}
        if attribution == "pending":
            ring["unit"] = None
        fire(manager, registry, "doorbell_pressed", ring)
        if attribution == "other_press":
            # The call moved on to a later press before the image was stored.
            registry.apply_event("doorbell_pressed", {**ring, "press_seq": 2})
        if attribution == "joined":
            gate.set()
        await drain(manager)
        assert manager.latest is not None
        assert await listing(view, request, unit_id="20") == []
        assert len(await listing(view, request)) == 1
        manager.close()

    asyncio.run(run())


async def recording(manager, number, mode, unit):
    path = manager.store.root.parent.parent / f"doorbell_20261116_120000_{number:032x}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"completed video")
    await manager.journal.attach_clip(None, {
        "output_path": str(path), "entry_id": "one", "capture_mode": mode,
        "captured_at": time.time() - 10, "unit_id": unit,
    })
    return path


def test_ring_recording_is_listed_under_the_unit_it_was_bound_to(tmp_path, monkeypatch):
    async def run():
        manager, _, request, view = station(tmp_path, monkeypatch)
        manager.scoped_index.store = SimpleNamespace(async_load=AsyncMock(return_value=None), async_save=AsyncMock())
        bound = await recording(manager, 1, "ring", "20")
        # No unit named for the press, or an on-demand view: no unit history.
        await recording(manager, 2, "ring", None)
        await recording(manager, 3, "on_demand", "20")
        [item] = await listing(view, request, unit_id="20")
        assert item["kind"] == "video"
        assert (await view.get(request, "one", item["id"])).body == bound.read_bytes()
        assert await listing(view, request, unit_id="21") == []
        assert len(await listing(view, request)) == 3

    asyncio.run(run())


@pytest.mark.parametrize("switched", ["unit:99", "unit:20"])
def test_switching_off_another_device_keeps_the_capture_under_way(tmp_path, monkeypatch, switched):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = asyncio.Event()

        async def held(*size):
            await gate.wait()
            return bmp(), "image/bmp"

        manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = held
        fire(manager, registry, "doorbell_pressed",
             {"call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"})
        await asyncio.sleep(0)
        await manager.async_set_saving(switched, False)
        gate.set()
        await drain(manager)
        # Only the switch of the unit whose ring it is decides.
        stored = len(list(manager.store.root.glob("*.jpg"))) if manager.store.root.exists() else 0
        if switched == "unit:99":
            assert stored == 1
            assert len(await listing(view, request, unit_id="20")) == 1
        else:
            assert stored == 0 and manager.capture.last_failure is None
        manager.close()

    asyncio.run(run())


def test_without_the_station_switch_the_station_takes_no_display_image(tmp_path, monkeypatch):
    from custom_components.bticino_c300x.media_history_scoped import Scope
    from custom_components.bticino_c300x.scoped_camera_stills import (
        scoped_camera_image_metadata,
    )

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        ring = {"call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"}
        fire(manager, registry, "doorbell_pressed", ring)
        await drain(manager)
        assert len(await listing(view, request, unit_id="20")) == 1
        assert scoped_camera_image_metadata(manager.hass, manager.entry, Scope("unit_id", "20"))
        manager.capture.cancel()

        await manager.async_set_saving("station", False)
        api = manager.entry.runtime_data.api.async_doorbell_snapshot
        api.reset_mock()
        registry.apply_event("doorbell_pressed", {**ring, "press_seq": 2})
        fire(manager, registry, "doorbell_pressed", {**ring, "press_seq": 2}, call_event=False, seq="2")
        await drain(manager)
        # No display read, nothing stored, although unit 20 saves.
        api.assert_not_called()
        assert len(list(manager.store.root.glob("*.jpg"))) == 1
        # Its earlier display image is hidden everywhere, also for unit 20.
        assert await listing(view, request, unit_id="20") == []
        assert await listing(view, request) == []
        assert scoped_camera_image_metadata(manager.hass, manager.entry, Scope("unit_id", "20")) == {}
        assert manager.preview is None
        with pytest.raises(ValueError, match="disabled"):
            await manager.save(jpeg(), "refused", unit="20")
        manager.close()

    asyncio.run(run())


def send(manager, registry, key, call_id, unit, data, seq):
    if key.startswith("call_"):
        registry.apply_event(key, {"call_id": call_id, "unit": unit, **data})
    manager.capture._event(SimpleNamespace(data={
        "entry_id": "one", "event_type": key, "event_at": seq, "source_event_id": f"native-v-{seq}",
        "call_id": call_id, "unit": unit, "data": data,
    }))


@pytest.mark.parametrize("switch", ["unit_view", "unit_view_frame_late", "camera_view", "same_view"])
def test_a_view_switch_during_the_capture_drops_the_units_attribution(tmp_path, monkeypatch, switch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = asyncio.Event()

        async def held(*size):
            await gate.wait()
            return bmp(), "image/bmp"

        manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = held
        first, second = "0badc0de-2", "0badc0de-3"
        send(manager, registry, "call_view_started", first, "20", {}, "1")
        send(manager, registry, "doorbell_view_requested", first, "20", {"raw": "*8*1#5#4#20*11##"}, "2")
        await asyncio.sleep(0)
        if switch.startswith("unit_view"):
            # The station shows unit 21 now: the agent ends view A and opens view B.
            registry.apply_event("call_ended", {"call_id": first, "reason": "superseded"})
            send(manager, registry, "call_view_started", second, "21", {}, "3")
            if switch == "unit_view":
                send(manager, registry, "doorbell_view_requested", second, "21", {"raw": "*8*1#5#4#21*11##"}, "4")
        elif switch == "camera_view":
            # A TVCC view opens no call; the agent names the still-live view A.
            send(manager, registry, "doorbell_view_requested", first, "20", {"raw": "*8*1#5#4#21#2*11##"}, "3")
        else:
            send(manager, registry, "doorbell_view_requested", first, "20", {"raw": "*8*1#5#4#20*11##"}, "3")
        gate.set()
        if switch == "unit_view_frame_late":
            await asyncio.sleep(0.05)
            send(manager, registry, "doorbell_view_requested", second, "21", {"raw": "*8*1#5#4#21*11##"}, "4")
        await drain(manager)
        assert len(await listing(view, request)) == 1
        assert await listing(view, request, unit_id="21") == []
        assert len(await listing(view, request, unit_id="20")) == (1 if switch == "same_view" else 0)
        manager.close()

    asyncio.run(run())


def test_a_ring_joining_a_view_capture_of_another_unit_leaves_it_unattributed(tmp_path, monkeypatch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = asyncio.Event()

        async def held(*size):
            await gate.wait()
            return bmp(), "image/bmp"

        manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = held
        watched = "0badc0de-2"
        send(manager, registry, "call_view_started", watched, "21", {}, "1")
        send(manager, registry, "doorbell_view_requested", watched, "21", {"raw": "*8*1#5#4#21*11##"}, "2")
        await asyncio.sleep(0)
        assert manager.capture.bound_call == (watched, None)
        # Unit 20 rings while the frame of unit 21's view is being read.
        fire(manager, registry, "doorbell_pressed",
             {"call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"})
        assert manager.capture.bound_call is None
        gate.set()
        await drain(manager)
        assert len(await listing(view, request)) == 1
        assert await listing(view, request, unit_id="20") == []
        assert await listing(view, request, unit_id="21") == []
        manager.close()

    asyncio.run(run())


@pytest.mark.parametrize("write", ["slow", "failing"])
def test_the_station_switch_holds_while_it_is_written(tmp_path, monkeypatch, caplog, write):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        written = asyncio.Event()

        async def slow_write(data):
            await written.wait()
            if write == "failing":
                raise OSError("disk full")

        manager.settings = SimpleNamespace(async_save=slow_write)
        api = manager.entry.runtime_data.api.async_doorbell_snapshot
        switching = asyncio.ensure_future(manager.async_set_saving("station", False))
        await asyncio.sleep(0)
        # Unit 20 rings while the switch state is still being written.
        fire(manager, registry, "doorbell_pressed",
             {"call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"})
        await drain(manager)
        api.assert_not_called()
        assert manager.capture.last_failure is None
        assert "save_failed" not in caplog.text and not [r for r in caplog.records if r.levelname == "WARNING"]
        written.set()
        if write == "failing":
            with pytest.raises(OSError):
                await switching
            # The switch stays as it was stored.
            assert manager.saves("station")
        else:
            await switching
            assert not manager.saves("station")
        assert not manager.store.root.exists() or not list(manager.store.root.glob("*.jpg"))
        manager.close()

    asyncio.run(run())


@pytest.mark.parametrize("then", ["same_unit", "other_unit"])
def test_a_view_frame_is_checked_against_the_unit_of_its_call(tmp_path, monkeypatch, then):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = asyncio.Event()

        async def held(*size):
            await gate.wait()
            return bmp(), "image/bmp"

        manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = held
        watched = "0badc0de-2"
        send(manager, registry, "call_view_started", watched, "20", {}, "1")
        # HA's own on-demand view: the agent's event carries no frame.
        send(manager, registry, "doorbell_view_requested", watched, "20", {}, "2")
        await asyncio.sleep(0)
        where = "20" if then == "same_unit" else "21#2"
        send(manager, registry, "doorbell_view_requested", watched, "20", {"raw": f"*8*1#5#4#{where}*11##"}, "3")
        gate.set()
        await drain(manager)
        assert len(await listing(view, request, unit_id="20")) == (1 if then == "same_unit" else 0)
        manager.close()

    asyncio.run(run())


def test_a_view_frame_during_a_ring_capture_drops_the_ringing_unit(tmp_path, monkeypatch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = asyncio.Event()

        async def held(*size):
            await gate.wait()
            return bmp(), "image/bmp"

        manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = held
        fire(manager, registry, "doorbell_pressed",
             {"call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"})
        await asyncio.sleep(0)
        # The agent names the ring (current over a view); the frame shows a camera.
        send(manager, registry, "doorbell_view_requested", CALL, "20", {"raw": "*8*1#5#4#21#2*11##"}, "5")
        gate.set()
        await drain(manager)
        assert await listing(view, request, unit_id="20") == []
        manager.close()

    asyncio.run(run())


def test_an_on_demand_view_without_a_frame_stays_unattributed(tmp_path, monkeypatch):
    """The agent holds back the station's view frames for 3.5 s after HA starts a view.

    A switch to a TVCC there reaches HA neither as a frame nor as a call
    event, so a view that no frame confirmed proves no unit.
    """

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        watched = "0badc0de-2"
        send(manager, registry, "call_view_started", watched, "20", {}, "1")
        # Only the agent's own event of HA's view; the station's frames are held back.
        send(manager, registry, "doorbell_view_requested", watched, "20", {}, "2")
        await drain(manager)
        assert len(await listing(view, request)) == 1
        assert await listing(view, request, unit_id="20") == []
        manager.close()

    asyncio.run(run())


def units(registry, *rows, default):
    from custom_components.bticino_c300x.agent_contracts import OutdoorUnit

    registry.units = {
        unit_id: OutdoorUnit(id=unit_id, where=where, action_where=where.partition("#")[0], lock_where="",
                             name=unit_id, source="archive", default=unit_id == default, door=None)
        for unit_id, where in rows
    }
    registry.default_unit = default


@pytest.mark.parametrize(("where", "kept"), [("20", False), ("20#2", True), ("20#1", False)])
def test_a_plain_view_frame_names_the_unit_the_agent_picks(tmp_path, monkeypatch, where, kept):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        # A plain frame is the default unit's to the agent, not every unit at that address.
        units(registry, ("20", "20#1"), ("20_2", "20#2"), default="20")
        gate = asyncio.Event()

        async def held(*size):
            await gate.wait()
            return bmp(), "image/bmp"

        manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = held
        fire(manager, registry, "doorbell_pressed",
             {"call_id": CALL, "press_seq": 1, "unit": "20_2", "attribution": "caller_frame"})
        await asyncio.sleep(0)
        send(manager, registry, "doorbell_view_requested", CALL, "20_2", {"raw": f"*8*1#5#4#{where}*11##"}, "5")
        gate.set()
        await drain(manager)
        assert manager.latest is not None
        owners = {(r.get("unit_id"), r["identity"]["name"]) for r in manager.scoped_index.records()}
        assert owners == ({("20_2", manager.latest.name)} if kept else set())
        manager.close()

    asyncio.run(run())


def test_a_frame_while_the_store_is_busy_still_drops_the_unit(tmp_path, monkeypatch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        api = manager.entry.runtime_data.api.async_doorbell_snapshot
        # The store is busy (another image is being written) when the frame is read.
        await manager.lock.acquire()
        fire(manager, registry, "doorbell_pressed",
             {"call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"})
        for _ in range(200):
            if api.await_count:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        # The display shows a TVCC before the image is written.
        send(manager, registry, "doorbell_view_requested", CALL, "20", {"raw": "*8*1#5#4#21#2*11##"}, "5")
        manager.lock.release()
        await drain(manager)
        assert manager.latest is not None
        assert manager.scoped_index.records() == []
        manager.close()

    asyncio.run(run())

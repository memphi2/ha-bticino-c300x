"""A station capture is listed in the history of the outdoor unit whose call it shows.

The agent's events reach the integration through its webhook handler, which
feeds the call registry, and a real Home Assistant bus.
"""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agent_event_path import agent_event, connect, view_frame
from homeassistant.core import HomeAssistant
from multidict import MultiDict
from test_media_history_scoped import scoped
from test_stream_snapshot_capture import bmp, drain
from test_stream_snapshot_store import jpeg

from custom_components.bticino_c300x import snapshot_capture as capture
from custom_components.bticino_c300x.call_registry import C300XCallRegistry

CALL = "0badc0de-1"
RING = {"raw": "*8*1#1#4#21*11##", "call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame"}


def station(tmp_path, monkeypatch):
    manager, _, _, request, view = scoped(tmp_path, monkeypatch)
    # The live manager's own index, not the fixture's stand-in list.
    monkeypatch.delattr(manager.scoped_index, "_derive")
    registry = C300XCallRegistry()
    units(registry, ("20", "20"), ("21", "21"), default="20")
    manager.entry.data["video_enabled"] = True
    manager.entry.runtime_data = SimpleNamespace(
        api=SimpleNamespace(async_doorbell_snapshot=AsyncMock(return_value=(bmp(), "image/bmp"))),
        capabilities={"doorbell_video": {"supported": True}}, calls=registry,
    )
    monkeypatch.setattr(capture, "snapshot_options", lambda _: SimpleNamespace(
        delay_seconds=0, size=(688, 480), timestamp=False,
    ))
    request["hass_user"].permissions.check_entity.side_effect = lambda *_: True
    hass = HomeAssistant(str(tmp_path / "ha"))
    connect(monkeypatch, hass, manager.entry)
    manager.hass.bus = hass.bus
    manager.hass.agent = hass
    manager.capture.start()
    return manager, registry, request, view


async def send(manager, event_type, data):
    """An agent event, e.g. doorbell.pressed, through the webhook handler."""

    await agent_event(manager.hass.agent, manager.entry, event_type, data)


def held(manager):
    """Hold the display read until the returned gate opens."""

    gate = asyncio.Event()

    async def read(*size):
        await gate.wait()
        return bmp(), "image/bmp"

    manager.entry.runtime_data.api.async_doorbell_snapshot.side_effect = read
    return gate


async def reading(manager):
    """Wait until the display read began."""

    api = manager.entry.runtime_data.api.async_doorbell_snapshot
    for _ in range(200):
        if api.await_count:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the display was not read")


def unit_records(manager):
    return {record.get("unit_id") for record in manager.scoped_index.records()}


async def listing(view, request, **query):
    request.query = MultiDict(query)
    return json.loads((await view.get(request, "one")).text)["items"]


@pytest.mark.parametrize("case", ["ring", "ring_identified_later", "ring_with_its_view_frame", "view"])
def test_station_capture_is_listed_under_the_unit_of_its_call(tmp_path, monkeypatch, case):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        if case == "view":
            gate = held(manager)
            await send(manager, "call.view_started", {"call_id": "0badc0de-2", "unit": "20"})
            await send(manager, "doorbell.view_requested",
                       view_frame("20", "unit", "20", call_id="0badc0de-2", unit="20"))
            gate.set()
        elif case == "ring_identified_later":
            await send(manager, "doorbell.pressed", {**RING, "unit": None, "attribution": "pending"})
            await send(manager, "call.caller_identified", {
                "call_id": CALL, "press_seq": 1, "unit": "20", "attribution": "caller_frame",
                "where": "20", "action_where": "20", "raw": "*8*9#1#4*20##",
            })
        else:
            # A single-unit ring as captured: ring frame 21, caller 20, and
            # the display's view frame of unit 20.
            gate = held(manager)
            await send(manager, "doorbell.pressed", RING)
            if case == "ring_with_its_view_frame":
                await send(manager, "doorbell.view_requested", view_frame("20", "unit", "20", call_id=CALL, unit="20"))
            gate.set()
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
            gate = held(manager)
            manager.capture.capture_requested("stream")
            await asyncio.sleep(0)
        ring = {**RING, "attribution": "caller_frame" if attribution in ("other_press", "joined") else attribution}
        if attribution == "pending":
            ring["unit"] = None
        if attribution == "other_press":
            gate = held(manager)
        await send(manager, "doorbell.pressed", ring)
        if attribution == "other_press":
            # The call moved on to a later press before the image was stored.
            registry.apply_event("doorbell_pressed", {**ring, "press_seq": 2})
        if attribution in ("joined", "other_press"):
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
        gate = held(manager)
        await send(manager, "doorbell.pressed", RING)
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
    from custom_components.bticino_c300x.scoped_camera_stills import (
        Scope,
        scoped_camera_image_metadata,
    )

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        await send(manager, "doorbell.pressed", RING)
        await drain(manager)
        assert len(await listing(view, request, unit_id="20")) == 1
        assert scoped_camera_image_metadata(manager.hass, manager.entry, Scope("unit_id", "20"))
        manager.capture.cancel()

        await manager.async_set_saving("station", False)
        api = manager.entry.runtime_data.api.async_doorbell_snapshot
        api.reset_mock()
        await send(manager, "doorbell.pressed", {**RING, "press_seq": 2})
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


@pytest.mark.parametrize("switch", ["unit_view", "camera_view", "unknown_view", "same_view"])
def test_a_view_switch_during_the_capture_drops_the_units_attribution(tmp_path, monkeypatch, switch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = held(manager)
        first, second = "0badc0de-2", "0badc0de-3"
        await send(manager, "call.view_started", {"call_id": first, "unit": "20"})
        await send(manager, "doorbell.view_requested", view_frame("20", "unit", "20", call_id=first, unit="20"))
        await reading(manager)
        if switch == "unit_view":
            # The station shows unit 21 now: the agent ends view A and opens view B.
            await send(manager, "call.ended", {"call_id": first, "unit": "20", "kind": "view", "reason": "superseded"})
            await send(manager, "call.view_started", {"call_id": second, "unit": "21"})
            await send(manager, "doorbell.view_requested", view_frame("21", "unit", "21", call_id=second, unit="21"))
        elif switch == "camera_view":
            # A TVCC view opens no call; the agent names the still-live view A.
            await send(manager, "doorbell.view_requested", view_frame("21#2", "camera", call_id=first, unit="20"))
        elif switch == "unknown_view":
            await send(manager, "doorbell.view_requested", view_frame("29", "unknown", call_id=first, unit="20"))
        else:
            await send(manager, "doorbell.view_requested", view_frame("20", "unit", "20", call_id=first, unit="20"))
        gate.set()
        await drain(manager)
        assert len(await listing(view, request)) == 1
        assert await listing(view, request, unit_id="21") == []
        assert len(await listing(view, request, unit_id="20")) == (1 if switch == "same_view" else 0)
        manager.close()

    asyncio.run(run())


def test_a_ring_joining_a_view_capture_of_another_unit_leaves_it_unattributed(tmp_path, monkeypatch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = held(manager)
        watched = "0badc0de-2"
        await send(manager, "call.view_started", {"call_id": watched, "unit": "21"})
        await send(manager, "doorbell.view_requested", view_frame("21", "unit", "21", call_id=watched, unit="21"))
        await asyncio.sleep(0)
        assert manager.capture.bound_call == (watched, None)
        # Unit 20 rings while the frame of unit 21's view is being read.
        await send(manager, "doorbell.pressed", RING)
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
        await send(manager, "doorbell.pressed", RING)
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
        assert manager.pausing == {}
        manager.close()

    asyncio.run(run())


@pytest.mark.parametrize("frame", ["before_the_read", "after_the_read", "never"])
def test_a_view_counts_only_with_a_frame_of_its_unit_before_the_read(tmp_path, monkeypatch, frame):
    """HA's own view starts without a frame: the agent holds the station's back for 3.5 s.

    A switch to a TVCC there reaches HA neither as a frame nor as a call
    event, so only a frame that came before the display was read proves
    what the image shows; one that comes later proves nothing.
    """

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = held(manager)
        watched = "0badc0de-2"
        await send(manager, "call.view_started", {"call_id": watched, "unit": "20"})
        # The agent's own event of HA's view carries no frame.
        await send(manager, "doorbell.view_requested", {"call_id": watched, "unit": "20"})
        proof = view_frame("20", "unit", "20", call_id=watched, unit="20")
        if frame == "before_the_read":
            await send(manager, "doorbell.view_requested", proof)
        await reading(manager)
        if frame == "after_the_read":
            await send(manager, "doorbell.view_requested", proof)
        gate.set()
        await drain(manager)
        assert len(await listing(view, request)) == 1
        assert len(await listing(view, request, unit_id="20")) == (1 if frame == "before_the_read" else 0)
        manager.close()

    asyncio.run(run())


@pytest.mark.parametrize("frame", ["camera", "unknown", "agent_without_resolution"])
def test_a_view_frame_during_a_ring_capture_drops_the_ringing_unit(tmp_path, monkeypatch, frame):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = held(manager)
        await send(manager, "doorbell.pressed", RING)
        await reading(manager)
        # The agent names the ring (current over a view); the frame shows something else.
        data = {
            "camera": view_frame("21#2", "camera", call_id=CALL, unit="20"),
            "unknown": view_frame("21", "unknown", call_id=CALL, unit="20"),
            "agent_without_resolution": view_frame("20", None, call_id=CALL, unit="20"),
        }[frame]
        await send(manager, "doorbell.view_requested", data)
        gate.set()
        await drain(manager)
        assert manager.latest is not None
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


@pytest.mark.parametrize(("shows_unit", "kept"), [("20_2", True), ("20", False)])
def test_a_frame_counts_as_the_agent_resolved_it(tmp_path, monkeypatch, shows_unit, kept):
    """A plain frame 20 is the default unit's to the agent; HA does not resolve it again."""

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        units(registry, ("20", "20#1"), ("20_2", "20#2"), default="20")
        gate = held(manager)
        await send(manager, "doorbell.pressed", {**RING, "unit": "20_2"})
        await reading(manager)
        await send(manager, "doorbell.view_requested", view_frame("20", "unit", shows_unit, call_id=CALL, unit="20_2"))
        gate.set()
        await drain(manager)
        assert manager.latest is not None
        assert unit_records(manager) == ({"20_2"} if kept else set())
        manager.close()

    asyncio.run(run())


def test_a_frame_while_the_store_is_busy_still_drops_the_unit(tmp_path, monkeypatch):
    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        # The store is busy (another image is being written) when the frame is read.
        await manager.lock.acquire()
        await send(manager, "doorbell.pressed", RING)
        await reading(manager)
        await asyncio.sleep(0.1)
        # The display shows a TVCC after the read, before the image is written.
        await send(manager, "doorbell.view_requested", view_frame("21#2", "camera", call_id=CALL, unit="20"))
        manager.lock.release()
        await drain(manager)
        assert manager.latest is not None
        assert manager.scoped_index.records() == []
        manager.close()

    asyncio.run(run())


def test_the_record_is_fed_by_the_webhook_from_the_rings_start(tmp_path, monkeypatch):
    """The registry keeps the frames of every call on the event loop, with no listener per capture."""

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        manager.capture.close()
        listeners = manager.hass.agent.bus.async_listeners()
        await send(manager, "doorbell.pressed", RING)
        await send(manager, "doorbell.view_requested", view_frame("21#2", "camera", call_id=CALL, unit="20"))
        await send(manager, "doorbell.view_requested", view_frame("20", "unit", "20", call_id=CALL, unit="20"))
        record = registry.evidence[CALL]
        # The ring's caller frame names 20, then the two view frames.
        assert [(f.unit, f.camera) for f in record.frames] == [("20", False), (None, True), ("20", False)]
        assert record.frames[0].at <= record.frames[1].at <= record.frames[2].at <= time.monotonic()
        assert manager.hass.agent.bus.async_listeners() == listeners
        # An agent restart forgets the calls and their records.
        await send(manager, "agent.restarted", {})
        assert registry.evidence == {}

    asyncio.run(run())


@pytest.mark.parametrize("agent", ["dropped_frame", "unreadable", "hangs", "no_field"])
def test_a_station_image_keeps_its_unit_only_as_the_agent_confirms(tmp_path, monkeypatch, agent):
    """The agent saw a frame HA never got, or cannot say: the image stays the station's alone."""

    from agent_event_path import agent_only, fake_agent

    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    async def run():
        manager, registry, request, view = station(tmp_path, monkeypatch)
        gate = held(manager)
        await send(manager, "doorbell.pressed", RING)
        known = fake_agent(manager.entry)
        if agent == "dropped_frame":
            # The agent's post of the camera frame was lost: HA's record stays clean.
            agent_only(manager.entry, "doorbell.view_requested", view_frame("21#2", "camera", call_id=CALL, unit="20"))
            assert {frame.unit for frame in registry.call_evidence(CALL).frames} == {"20"}
        elif agent == "unreadable":
            known.error = C300XAgentApiConnectionError("agent gone")
        elif agent == "hangs":
            from custom_components.bticino_c300x import agent_display

            monkeypatch.setattr(agent_display, "AGENT_DISPLAY_TIMEOUT", 0.05)
            known.hang = True
        else:
            known.display_field = False
        gate.set()
        await drain(manager)
        assert manager.latest is not None
        assert await listing(view, request, unit_id="20") == []
        assert len(await listing(view, request)) == 1
        manager.close()

    asyncio.run(run())

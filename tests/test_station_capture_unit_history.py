"""A station capture is listed in the history of the outdoor unit whose call it shows."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from multidict import MultiDict
from test_media_history_scoped import scoped
from test_stream_snapshot_capture import bmp, drain

from custom_components.bticino_c300x import media_history_http as http
from custom_components.bticino_c300x import snapshot_capture as capture
from custom_components.bticino_c300x.call_registry import C300XCallRegistry

CALL = "0badc0de-1"


def station(tmp_path, monkeypatch):
    manager, _, _, request, view = scoped(tmp_path, monkeypatch)
    # The real index of the live manager, not a stand-in list.
    monkeypatch.setattr(http, "_scoped_media_items", _real_items)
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


def _real_items(hass, entry_id):
    from custom_components.bticino_c300x.scoped_media_index import scoped_media_items

    return scoped_media_items(hass, entry_id)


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


"""Passive stills can only be saved for the exact established camera offer."""

import asyncio
from contextlib import suppress
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS, WebRTCAnswer
from homeassistant.config_entries import ConfigEntryState
from PIL import Image

from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.camera_media.scoped_source import (
    ScopedSourceCamera,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.media_history_scoped import Scope
from custom_components.bticino_c300x.scoped_media_index import MediaOrigin


@pytest.mark.parametrize("case", [
    "unit", "named", "late_answer", "no_answer", "old_agent", "disabled", "closed", "replaced",
    "lost_during_read", "lost_during_decode",
])
def test_scoped_offer_schedules_one_owned_passive_read(case):
    async def run():
        api = SimpleNamespace(async_scoped_video_snapshot=AsyncMock(return_value=(b"h264", 7)))
        runtime = SimpleNamespace(
            api=api, capabilities={"scoped_video_snapshot": 1 if case == "old_agent" else True},
            connection_state=SimpleNamespace(available=True),
        )
        tasks = []

        def schedule(hass, coro, name, **kwargs):
            tasks.append(task := asyncio.create_task(coro))
            return task

        entry = SimpleNamespace(
            entry_id="entry", runtime_data=runtime, state=ConfigEntryState.LOADED,
            data={"snapshot_delay_seconds": 1}, options={}, async_create_background_task=schedule,
        )
        scope = Scope("source_id", "tvcc_21_2") if case == "named" else Scope("unit_id", "20")
        source = "rtsp://station:8554/exact"
        callback = None

        class TestCamera(ScopedSourceCamera):
            def _source(self):
                return source

        async def offer(camera, sdp, session_id, deliver):
            nonlocal callback
            callback = deliver
            if case not in ("no_answer", "late_answer"):
                deliver(WebRTCAnswer("answer"))
                deliver(WebRTCAnswer("duplicate answer"))

        provider = SimpleNamespace(
            async_is_supported=lambda _: True,
            async_handle_async_webrtc_offer=offer, async_close_session=lambda _: None,
        )
        manager = SimpleNamespace(
            entry=entry, enabled=case != "disabled", closed=False, capture=SimpleNamespace(blocked=False),
            disk_job=AsyncMock(return_value=b"jpeg"), save=AsyncMock(),
        )
        manager.saves = lambda owner: manager.enabled and not manager.closed
        camera = TestCamera(entry, scope)
        camera.hass = SimpleNamespace(data={
            DATA_WEBRTC_PROVIDERS: [provider], DOMAIN: {"stream_snapshots": {"entry": manager}},
        })

        async def retire_during_read(_origin):
            entry.runtime_data = SimpleNamespace()
            return b"h264", 7

        async def retire_during_decode(*_args):
            manager.enabled = False
            return b"jpeg"

        if case == "lost_during_read":
            api.async_scoped_video_snapshot.side_effect = retire_during_read
        elif case == "lost_during_decode":
            manager.disk_job.side_effect = retire_during_decode
        await camera.async_handle_async_webrtc_offer("offer", "session", lambda _: None)
        if case == "closed":
            camera.close_webrtc_session("session")
        elif case == "replaced":
            camera.hass.data[DATA_WEBRTC_PROVIDERS] = [object()]
        elif case == "late_answer":
            assert not tasks
            callback(WebRTCAnswer("answer"))
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        if case in {"unit", "named", "late_answer"}:
            origin = MediaOrigin(**{scope.key: scope.value})
            assert api.async_scoped_video_snapshot.await_count == 2
            assert all(call.args == (origin,) for call in api.async_scoped_video_snapshot.await_args_list)
            manager.save.assert_awaited_once()
            assert manager.save.call_args.kwargs["origin"] == origin
        elif case in {"lost_during_read", "lost_during_decode"}:
            api.async_scoped_video_snapshot.assert_awaited_once()
            manager.save.assert_not_called()
        else:
            api.async_scoped_video_snapshot.assert_not_called()
            manager.save.assert_not_called()

    asyncio.run(run())


def _h264(width, height, color=(25, 180, 70)):
    import av

    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height, codec.pix_fmt = width, height, "yuv420p"
    codec.options = {"preset": "ultrafast", "tune": "zerolatency"}
    image = Image.new("RGB", (width, height), color)
    return b"".join(bytes(p) for p in codec.encode(av.VideoFrame.from_image(image)) + codec.encode(None))


@pytest.mark.parametrize(("delay", "final_generation"), [(1, 7), (8, 7), (1, 8)])
def test_scoped_snapshot_delays_after_decodable_frame(monkeypatch, delay, final_generation):
    from custom_components.bticino_c300x.camera_media import scoped_snapshot
    from custom_components.bticino_c300x.config_snapshots import SnapshotOptions

    events = []
    wait = AsyncMock(side_effect=lambda seconds: events.append(("wait", seconds)))
    monkeypatch.setattr(scoped_snapshot, "asyncio", SimpleNamespace(sleep=wait, timeout=asyncio.timeout))
    origin = MediaOrigin(unit_id="20")
    attempts = iter((None, (b"broken", 7), (b"ready", 7), (b"snapshot", final_generation)))

    async def read(requested_origin):
        assert requested_origin == origin
        events.append("read")
        result = next(attempts)
        if result is None:
            raise C300XAgentApiConnectionError(http_status=409, agent_state="scoped_snapshot_unavailable")
        return result

    def decode(_, content, *_args):
        events.append(content)
        if content == b"broken":
            raise ValueError("Incomplete frame")
        return b"jpeg"

    api = SimpleNamespace(async_scoped_video_snapshot=read)
    manager = SimpleNamespace(
        disk_job=AsyncMock(side_effect=decode), save=AsyncMock(),
    )
    options = SnapshotOptions(delay_seconds=delay)
    asyncio.run(scoped_snapshot.async_capture_scoped_snapshot(manager, api, origin, options, lambda: True))
    assert events[:8] == [
        "read", ("wait", 0.5), "read", b"broken", ("wait", 0.5), "read", b"ready", ("wait", delay),
    ]
    if final_generation == 7:
        assert events[8:] == ["read", b"snapshot"]
        manager.save.assert_awaited_once()
    else:
        assert events[8:] == ["read"]
        manager.save.assert_not_called()


def test_scoped_jpeg_decodes_real_annex_b_and_preserves_aspect_ratio():
    from custom_components.bticino_c300x.camera_media.scoped_snapshot import scoped_jpeg

    image = Image.open(BytesIO(scoped_jpeg(_h264(320, 180), (200, 160), None)))
    assert image.format == "JPEG"
    assert image.size == (200, 113)
    assert all(abs(a - b) < 6 for a, b in zip(image.getpixel((80, 30)), (25, 180, 70), strict=True))


def test_outdoor_still_preserves_native_aspect_without_upscaling():
    from custom_components.bticino_c300x.camera_media.scoped_snapshot import scoped_jpeg

    stock = _h264(400, 288)
    assert Image.open(BytesIO(scoped_jpeg(stock, (800, 480), None))).size == (400, 288)
    wide = _h264(640, 384)
    assert Image.open(BytesIO(scoped_jpeg(wide, (800, 480), None))).size == (640, 384)


def test_outdoor_still_accepts_a_valid_completely_dark_frame():
    from custom_components.bticino_c300x.camera_media.scoped_snapshot import scoped_jpeg

    jpeg = scoped_jpeg(_h264(400, 288, (0, 0, 0)), (800, 480), None)
    with Image.open(BytesIO(jpeg)) as image:
        assert image.size == (400, 288)
        assert image.convert("L").getextrema() == (0, 0)


@pytest.mark.parametrize("final_generation", [7, 8])
def test_invalid_first_and_delayed_frame_do_not_replace_the_outdoor_still(monkeypatch, final_generation):
    from custom_components.bticino_c300x.camera_media import scoped_snapshot
    from custom_components.bticino_c300x.config_snapshots import SnapshotOptions

    good = _h264(400, 288)
    read = AsyncMock(side_effect=[(b"broken", 7), (good, 7), (b"broken", 7), (good, final_generation)])
    wait = AsyncMock()
    monkeypatch.setattr(scoped_snapshot, "asyncio", SimpleNamespace(sleep=wait, timeout=asyncio.timeout))

    async def decode(func, *args):
        return func(*args)

    manager = SimpleNamespace(disk_job=decode, save=AsyncMock())
    asyncio.run(scoped_snapshot.async_capture_scoped_snapshot(
        manager, SimpleNamespace(async_scoped_video_snapshot=read), MediaOrigin(unit_id="20"),
        SnapshotOptions(delay_seconds=1), lambda: True,
    ))
    assert [item.args[0] for item in wait.await_args_list] == [0.5, 1, 0.5]
    assert read.await_count == 4
    if final_generation == 7:
        manager.save.assert_awaited_once()
        image = Image.open(BytesIO(manager.save.await_args.args[0]))
        assert image.size == (400, 288)
        assert image.getpixel((25, 25))[1] > 160
    else:
        manager.save.assert_not_called()


@pytest.mark.parametrize("case", ["dimensions", "input_bytes", "not_idr", "twice", "truncated"])
def test_scoped_jpeg_rejects_invalid_or_unbounded_input(case):
    from custom_components.bticino_c300x.camera_media.scoped_snapshot import scoped_jpeg

    content = _h264(2048, 1080) if case == "dimensions" else _h264(320, 180)
    if case == "input_bytes":
        content += bytes(256 * 1024)
    elif case == "not_idr":
        content = b"\x00\x00\x01\x61\x00"
    elif case == "twice":
        content *= 2
    elif case == "truncated":
        content = content[:-100]
    with pytest.raises(ValueError):
        scoped_jpeg(content, (800, 480), None)

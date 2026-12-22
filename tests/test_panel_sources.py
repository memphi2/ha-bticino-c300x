"""Camera provider selection with local media and shared HLS."""

import asyncio
import io
import re
from itertools import pairwise
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import av
import pytest
from test_panel_camera import view
from test_panel_sound import recording

from custom_components.bticino_c300x import panel_camera as cam


def fragmented(path):
    data = io.BytesIO()
    with (
        av.open(path) as source,
        av.open(
            data,
            "w",
            format="mp4",
            options={
                "movflags": "frag_keyframe+empty_moov+default_base_moof",
                "frag_duration": "200000",
            },
        ) as output,
    ):
        tracks = {t.index: output.add_stream_from_template(t) for t in source.streams}
        for item in source.demux():
            if item.dts is not None:
                item.stream = tracks[item.stream.index]
                output.mux(item)
    buf = data.getvalue()
    offsets = [m.start() - 4 for m in re.finditer(b"moof", buf)] + [len(buf)]
    assert len(offsets) > 2
    return NS(
        init=buf[: offsets[0]],
        parts=[NS(data=buf[a:b]) for a, b in pairwise(offsets)],
        sequence=1,
        stream_id=1,
        complete=True,
    )


def test_shared_stream_parts(monkeypatch):
    segment = fragmented(io.BytesIO(recording()))

    async def run():
        handler = view({})
        handler.hass.config.components.add("stream")
        handler.task = asyncio.current_task()
        handler.report = {"packets_forwarded": 0}
        sound = handler.speaker = NS(offer=Mock())

        async def finish(_timeout):
            handler.failed.set()
            return True

        output = NS(last_segment=segment, idle_timer=Mock(), part_recv=finish)
        stream = NS(
            add_provider=Mock(return_value=output),
            start=AsyncMock(),
            outputs=lambda: {"hls": output},
        )
        entity = NS(
            camera_capabilities=NS(frontend_stream_types={"hls"}), stream=stream
        )
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        await handler._stream(48, "camera.x")
        assert handler.report["packets_forwarded"] == 25
        assert any(any(call.args[0]) for call in sound.offer.call_args_list)
        assert output.idle_timer.awake.call_count == len(segment.parts)
        stream.add_provider.assert_called_once_with("hls")

    asyncio.run(run())


def test_saved_entrance_preview_does_not_wait_for_tv_startup(monkeypatch):
    from test_panel_camera import sample

    async def run():
        handler = view({})
        handler.hass.states["camera.tv"] = NS(state="idle")
        handler.platform.side_effect = lambda key: "generic" if key == "camera.tv" else "bticino_c3x2"
        registry = NS(async_get=lambda key: NS(platform=handler.platform(key)))
        monkeypatch.setattr(cam.er, "async_get", lambda _: registry)
        snapshot = AsyncMock(return_value=sample())
        monkeypatch.setattr(cam.camera, "async_get_image", snapshot)
        handler.select({80: "camera.tv", 81: "camera.x"}, -1)
        await handler.task
        assert [c.args[1] for c in snapshot.await_args_list] == ["camera.x", "camera.tv"]
        assert handler.writer.write.call_args_list[0].args[0].startswith(b"%81 P ")

    asyncio.run(run())


@pytest.mark.parametrize("split", [False, True])
def test_c3x2_view_shares_picture_and_volume_without_opening_a_second_stream(monkeypatch, split):
    from homeassistant.config_entries import ConfigEntryState

    def video():
        with av.open(io.BytesIO(recording())) as source:
            track = source.streams.video[0]
            convert = av.BitStreamFilterContext("h264_mp4toannexb", track)
            return next(bytes(pic) for pkt in source.demux(track) for pic in convert.filter(pkt))

    async def run():
        handler = view({"mode": "stream"})
        handler.platform.return_value = "bticino_c3x2"
        handler.entry.entry_id = "monitor"
        levels = AsyncMock()
        levels.async_load.return_value = {"level": 73} if split else None
        store = Mock(return_value=levels)
        monkeypatch.setattr(cam, "sound_store", store)
        handler.entry.data = {"station_id": "c300x-123456789012"}
        handler.entry.state = ConfigEntryState.LOADED
        delivered = asyncio.Event()
        output = NS(write=Mock(side_effect=lambda _: delivered.set()), drain=AsyncMock(), close=Mock())
        api = NS(async_open_panel_audio=AsyncMock(return_value=(NS(at_eof=lambda: False), output)))
        handler.entry.runtime_data = NS(api=api, agent_info={"device_id": handler.entry.data["station_id"]})
        owner = NS()
        handler.hass.config_entries = NS(async_get_entry=lambda _: owner)
        row = NS(platform="bticino_c3x2", config_entry_id="other")
        monkeypatch.setattr(cam.er, "async_get", lambda _: NS(async_get=lambda _: row))
        source = AsyncMock()
        monkeypatch.setattr(cam.camera, "async_get_stream_source", source)
        frame = av.AudioFrame(format="s16", layout="stereo", samples=4800)
        frame.sample_rate = 48000
        frame.planes[0].update(b"\x00\x20" * 9600)
        closed = Mock()

        async def pictures(destination, sound, talk):
            assert talk is None
            assert destination.unique_id == destination.runtime_data.data.identity
            try:
                sound.found()
                picture = video()
                if split:
                    fragments = re.split(rb"\x00\x00\x00?\x01", picture)[1:]
                    assert {7, 8, 5} <= {part[0] & 31 for part in fragments}
                    for part in fragments:
                        yield b"\x00\x00\x00\x01" + part
                else:
                    yield picture
                await sound.wanted.wait()
                sound.hear(frame)
                await delivered.wait()
            finally:
                closed()

        entity = NS(entry=owner, panel_pictures=pictures)
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        handler.select({81: "camera.x"}, 81)
        await asyncio.wait_for(handler.task, 3)
        data = [call.args[0] for call in handler.writer.write.call_args_list]
        assert any(row.startswith(b"%81 H ") for row in data)
        store.assert_called_once_with(handler.hass, "monitor")
        levels.async_load.assert_awaited_once()
        assert (b"SOUND 81 1 73\n" if split else b"SOUND 81 1 50\n") in data
        assert delivered.is_set() and any(output.write.call_args.args[0])
        assert len(output.write.call_args.args[0]) == 1280
        output.close.assert_called_once()
        closed.assert_called_once()
        source.assert_not_called()
        handler.entry.runtime_data.agent_info["device_id"] = "other"
        with pytest.raises(cam.CameraClosed):
            await handler._stream(81, "camera.x")
        closed.assert_called_once()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["decoder", "delivered", "cancelled"])
def test_running_shared_stream_never_reopens_a_source_on_stop(monkeypatch, reason):
    async def run():
        handler = view({})
        handler.report = {"packets_forwarded": int(reason == "delivered")}
        handler.hass.config.components.add("stream")
        entity = NS(
            camera_capabilities=NS(frontend_stream_types={"hls"}),
            stream=NS(outputs=lambda: {"hls": object()}),
            async_create_stream=AsyncMock(),
        )
        if reason == "decoder":
            handler.failed.set()
        failure = asyncio.CancelledError if reason == "cancelled" else TimeoutError
        play = AsyncMock(side_effect=failure)
        source = AsyncMock()
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        monkeypatch.setattr(cam.camera, "async_get_stream_source", source)
        monkeypatch.setattr(cam.panel_hls, "play", play)
        with pytest.raises(failure):
            await handler.stream(48, "camera.x")
        play.assert_awaited_once_with(handler, entity.stream, 48)
        entity.async_create_stream.assert_not_called()
        source.assert_not_called()

    asyncio.run(run())


def test_playlist_uses_shared_provider_without_sending_url(monkeypatch):
    async def run():
        handler = view({})
        handler.hass.config.components.add("stream")
        entity = NS(
            camera_capabilities=NS(frontend_stream_types={"hls"}),
            stream=None,
            async_create_stream=AsyncMock(return_value=object()),
        )
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        monkeypatch.setattr(
            cam.camera,
            "async_get_stream_source",
            AsyncMock(return_value="https://example.invalid/cam.m3u8?secret=hidden"),
        )
        play = AsyncMock()
        monkeypatch.setattr(cam.panel_hls, "play", play)
        await handler._stream(48, "camera.x")
        play.assert_awaited_once_with(
            handler, entity.async_create_stream.return_value, 48
        )
        handler.writer.write.assert_not_called()

    asyncio.run(run())


def test_stalled_shared_provider_tries_direct_once(monkeypatch):
    async def run():
        handler = view({})
        handler.report = {"packets_forwarded": 0}
        handler.hass.config.components.add("stream")
        output = NS(last_segment=None, part_recv=AsyncMock(return_value=False))
        stream = NS(
            outputs=lambda: {"hls": output},
            add_provider=Mock(return_value=output),
            start=AsyncMock(),
        )
        entity = NS(
            camera_capabilities=NS(frontend_stream_types={"hls"}), stream=stream
        )
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        source = "https://example.invalid/live.m3u8"
        monkeypatch.setattr(
            cam.camera, "async_get_stream_source", AsyncMock(return_value=source)
        )
        handler._forward = AsyncMock()
        await handler._stream(48, "camera.x")
        handler._forward.assert_awaited_once_with(
            48, "camera.x", source, resize=True
        )
        stream.start.assert_awaited_once()
        assert handler.report["transport"] == "direct"

    asyncio.run(run())


@pytest.mark.parametrize("shown", [False, True])
def test_new_provider_fallback_only_before_video(monkeypatch, shown):
    async def run():
        handler = view({})
        handler.report = {"packets_forwarded": 0}
        handler.hass.config.components.add("stream")
        entity = NS(
            camera_capabilities=NS(frontend_stream_types={"hls"}),
            stream=None,
            async_create_stream=AsyncMock(return_value=object()),
        )
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        source = "https://example.invalid/live.m3u8"
        monkeypatch.setattr(
            cam.camera, "async_get_stream_source", AsyncMock(return_value=source)
        )

        async def stalled(view, stream, index):
            view.report["packets_forwarded"] = int(shown)
            raise TimeoutError

        monkeypatch.setattr(cam.panel_hls, "play", stalled)
        handler._forward = AsyncMock()
        if shown:
            with pytest.raises(TimeoutError):
                await handler._stream(48, "camera.x")
            handler._forward.assert_not_called()
        else:
            await handler._stream(48, "camera.x")
            handler._forward.assert_awaited_once_with(48, "camera.x", source, resize=True)
        entity.async_create_stream.assert_awaited_once()

    asyncio.run(run())

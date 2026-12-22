"""Panel playback on a real HTTP upgrade and a generated H.264/AAC recording."""

import asyncio
from io import BytesIO
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import av
import pytest

from custom_components.bticino_c300x import panel_camera, panel_sound
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.panel_packets import packets
from custom_components.bticino_c300x.panel_sound import Samples, Speaker
from tests.test_identity_migration_registries import _hass


def test_reopening_the_monitor_restores_only_the_released_volume(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        api = SimpleNamespace(async_open_panel_audio=AsyncMock())

        async def window(key, muted, expected, *, adjust=False):
            entry = SimpleNamespace(
                entry_id=key, options={panel_camera.OPTION: {"muted": muted}},
                runtime_data=SimpleNamespace(api=api),
            )
            view = panel_camera.CameraView(hass, entry, Mock())
            seen = []

            async def expanded(_keys, index):
                sound = view.speaker
                sound.found()
                seen.append((sound.level, sound.enabled))
                if adjust and index == 48:
                    view.control("S 48 73 1")
                    view.control("S 48 42 0")
                    sound.status(True)
                    seen.append(view.writer.write.call_args.args[0])
                    seen.append((sound.level, sound.enabled))
                    view.control("S 48 0 0")
                    seen.append((sound.level, sound.enabled))
                    view.control("S 48 0 1")
                    sound.offer(Samples(b"ab"))
                    seen.append(sound.wanted.is_set())
                elif adjust:
                    view.control("S 49 1")
                    seen.append((sound.level, sound.enabled))
                    view.control("S 48 15 1")
                    view.control("S 49 101 1")
                    view.control("S 49 42 0")

            view._run = expanded
            await view.run({48: "camera.front"}, 48)
            if adjust:
                await view.run({49: "camera.side"}, 49)
            await view.close()
            assert seen == expected
            return entry

        try:
            front = await window("front", True, [
                (50, False), b"SOUND 48 1 73\n", (42, True), (0, True), False, (73, False), (73, True),
            ], adjust=True)
            await window("front", True, [(73, False)])
            await window("front", False, [(73, True)])
            await window("other", False, [(50, True)])
            await panel_sound.async_remove_volume(hass, front.entry_id)
            await window("front", False, [(50, True)])
            api.async_open_panel_audio.assert_not_called()
        finally:
            await hass.async_stop()

    asyncio.run(run())


@pytest.mark.parametrize("saved", [42, {"level": True}, {"level": 0}, {"level": 101}, OSError()])
def test_invalid_volume_keeps_default_without_writing(monkeypatch, saved):
    async def run():
        levels = AsyncMock()
        levels.async_load.side_effect = [saved]
        monkeypatch.setattr(panel_camera, "sound_store", lambda *_: levels)
        view = panel_camera.CameraView(None, SimpleNamespace(entry_id="front", options={}), Mock())
        await view._restore_volume()
        await view._restore_volume()
        assert view.level == 50
        view.remember(50)
        levels.async_save.assert_not_called()
        levels.async_load.assert_awaited_once()

    asyncio.run(run())


def recording():
    media = BytesIO()
    with av.open(media, "w", format="mp4") as output:
        video = output.add_stream("libx264", rate=25)
        video.width = video.height = 64
        audio = output.add_stream("aac", rate=48000)
        audio.layout = "mono"
        for i in range(25):
            picture = av.VideoFrame(64, 64, "yuv420p")
            picture.pts = i
            for packet in video.encode(picture):
                output.mux(packet)
            frame = av.AudioFrame(format="s16", layout="mono", samples=1920)
            frame.sample_rate = 48000
            frame.pts = i * 1920
            frame.planes[0].update(b"\x00\x20" * 1920)
            for packet in audio.encode(frame):
                output.mux(packet)
        for stream in (video, audio):
            for packet in stream.encode():
                output.mux(packet)
    return media.getvalue()


def test_camera_and_visit_demux_keep_video_and_resample_audio():
    with av.open(BytesIO(recording())) as source:
        chunks = list(packets(source, 48, Event(), False))
    samples = [(f, s) for f, s in chunks if isinstance(s, Samples)]
    assert len(samples) >= 20
    assert all(f.sample_rate == 16000 and f.time_base and len(s) == 1280 for f, s in samples)
    assert any(any(s) for _, s in samples)
    assert sum(data.startswith(b"%48 H ") for _, data in chunks) == 25


def test_speaker_mute_level_and_close_on_real_connection():
    async def run():
        received = asyncio.get_running_loop().create_future()

        async def handler(reader, writer):
            header = await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: c300x-audio\r\n\r\n")
            received.set_result((header, await reader.read()))
            writer.close()

        async with await asyncio.start_server(handler, "127.0.0.1", 0) as server, aiohttp.ClientSession() as session:
            api = C300XAgentApi(session, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "test")
            panel = Mock()
            started = asyncio.Event()
            panel.write.side_effect = lambda data: started.set() if data == b"SOUND 48 1 25\n" else None
            view = SimpleNamespace(writer=panel, muted=True, level=50)
            view.remember = Mock(side_effect=lambda level: setattr(view, "level", level))
            sound = Speaker(api, 48, view)
            sound.offer(Samples(b"ab"))
            sound.control("S 47 1")
            assert sound.task is None
            sound.control("S 48 25 1")
            view.remember.assert_called_once_with(25)
            sound.offer(Samples(b"\x00\x40" * 640))
            async with asyncio.timeout(3):
                await started.wait()
                sound.control("S 48 0")
                await sound.close()
                header, data = await received
            assert b"POST /api/v1/panel/audio HTTP/1.1" in header
            assert b"Authorization: " + b"Bearer test" in header
            assert data == b"\x00\x10" * 640

    asyncio.run(run())


def test_a_pause_in_the_sound_keeps_the_speaker_on():
    async def run():
        connections = []
        both = asyncio.Event()

        async def handler(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: c300x-audio\r\n\r\n")
            connections.append(await reader.read())
            writer.close()
            if len(connections) == 2:
                both.set()

        async with await asyncio.start_server(handler, "127.0.0.1", 0) as server, aiohttp.ClientSession() as session:
            api = C300XAgentApi(session, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "test")
            view = SimpleNamespace(writer=Mock(), muted=False, level=100)
            sound = Speaker(api, 48, view)
            sound.offer(Samples(b"\x00\x40" * 640))
            first = sound.task
            async with asyncio.timeout(6):
                # More than a second without samples, as between two HLS parts.
                await first
                assert sound.enabled and sound.task is None
                sound.offer(Samples(b"\x00\x20" * 640))
                assert sound.task is not None
                await sound.task
                await both.wait()
                assert sound.enabled and sound.task is None
            assert connections == [b"\x00\x40" * 640, b"\x00\x20" * 640]
            assert view.muted is False

    asyncio.run(run())

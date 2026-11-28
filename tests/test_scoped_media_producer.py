"""Source provenance for retained images of an already active fixed camera."""

import asyncio
import hashlib
import subprocess
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.camera import Camera
from homeassistant.core import HomeAssistant
from PIL import Image

from custom_components.bticino_c300x.camera_media.scoped_source import (
    ScopedSourceCamera,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.snapshots import StreamSnapshots


class _Camera(ScopedSourceCamera):
    def _source(self):
        return self.live_url


class _Provider:
    idle = False

    def __init__(self, init, data):
        self.segment = SimpleNamespace(sequence=0, init=init, parts=[SimpleNamespace(data=data, has_keyframe=True)])

    def get_segments(self):
        return (self.segment,)


class _Stream:
    def __init__(self, url, provider):
        self.source = url
        self.provider = provider
        self.retargets = 0

    def get_diagnostics(self):
        return {"update_source": self.retargets}

    def outputs(self):
        return {"hls": self.provider}


@pytest.fixture(scope="module")
def fragment():
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=96x64",
        "-frames:v", "1", "-c:v", "libx264", "-threads", "1",
        "-movflags", "empty_moov+frag_keyframe+default_base_moof", "-f", "mp4", "pipe:1",
    ], timeout=10)
    index = raw.index(b"moof") - 4
    return raw[:index], raw[index:]


@pytest.mark.parametrize(("path", "expected"), [
    ("/outdoor-units/21/video", {"unit_id": "21"}),
    ("/cameras/tvcc_21_2/video", {"source_id": "tvcc_21_2"}),
    ("/cameras/vde_camera_24/video", {"source_id": "vde_camera_24"}),
])
def test_active_scoped_hls_saves_only_its_decoded_pixels(tmp_path, fragment, path, expected, monkeypatch):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        entry = SimpleNamespace(entry_id="one", data={}, options={"snapshot_delay_seconds": 1})
        manager = StreamSnapshots(hass, entry)
        hass.data[DOMAIN] = {"stream_snapshots": {"one": manager}}
        saved = asyncio.Event()
        manager.notify = saved.set
        camera = _Camera()
        camera.platform = SimpleNamespace(config_entry=entry)
        camera.hass = hass
        camera.live_url = "rtsp://station.example:8554" + path
        stream = _Stream(camera.live_url, None)
        camera.stream = stream
        monkeypatch.setattr(Camera, "async_create_stream", AsyncMock(return_value=stream))
        try:
            assert await camera.stream_source() == stream.source
            assert not saved.is_set()
            assert await camera.async_create_stream() is stream
            stream.provider = _Provider(*fragment)
            await asyncio.wait_for(saved.wait(), 4)
            from custom_components.bticino_c300x.scoped_media_index import (
                scoped_media_items,
            )

            records = scoped_media_items(hass, "one")
            assert len(records) == 1
            record = records[0]
            assert {k: record[k] for k in ("unit_id", "source_id") if k in record} == expected
            assert record["kind"] == "image" and "visit_id" not in record
            assert manager.preview is None
            image = await hass.async_add_executor_job(manager.store.read, record["identity"]["name"], 14)
            assert record["identity"]["sha256"] == hashlib.sha256(image).hexdigest()
            with Image.open(BytesIO(image)) as decoded:
                assert decoded.size == (800, 480)
                r, g, b = decoded.getpixel((8, 8))
                assert r > 200 and max(g, b) < 30
            assert scoped_media_items(hass, "other") == []
            restored = StreamSnapshots(hass, entry)
            await restored.scoped_index.load()
            hass.data[DOMAIN]["stream_snapshots"]["one"] = restored
            assert scoped_media_items(hass, "one") == records
            restored.close()
            assert scoped_media_items(hass, "one") == []
        finally:
            await manager.async_shutdown()
            await hass.async_block_till_done()

    asyncio.run(run())


def test_reused_hls_reader_does_not_resave_an_old_keyframe(tmp_path, fragment, monkeypatch):
    from custom_components.bticino_c300x import scoped_stream_capture as capture

    async def run():
        hass = HomeAssistant(str(tmp_path))
        owner = StreamSnapshots(hass, SimpleNamespace(entry_id="one", data={}, options={}))
        owner.save = AsyncMock()
        owner.disk_job = AsyncMock()
        url = "rtsp://station.example:8554/cameras/tvcc_24/video"
        provider = _Provider(*fragment)
        waiting = asyncio.Event()

        async def part_recv():
            waiting.set()
            await asyncio.Future()

        provider.part_recv = part_recv
        stream = _Stream(url, provider)
        monkeypatch.setattr(capture, "snapshot_options", lambda _: SimpleNamespace(delay_seconds=0))
        owner.scoped_capture.watch(stream, url, lambda: True)
        await asyncio.wait_for(waiting.wait(), 1)
        await owner.async_shutdown()
        owner.disk_job.assert_not_awaited()
        owner.save.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["provider", "retarget", "removed", "disable"])
def test_session_change_during_decode_never_publishes_a_scoped_artifact(tmp_path, fragment, monkeypatch, change):
    from custom_components.bticino_c300x import scoped_stream_capture as capture

    async def run():
        hass = HomeAssistant(str(tmp_path))
        entry = SimpleNamespace(entry_id="one", data={}, options={})
        owner = StreamSnapshots(hass, entry)
        owner.save = AsyncMock()
        url = "rtsp://station.example:8554/outdoor-units/21/video"
        stream = _Stream(url, None)
        decoding, finish = asyncio.Event(), asyncio.Event()
        live = True
        monkeypatch.setattr(capture, "snapshot_options", lambda _: SimpleNamespace(
            timestamp=False, size=(96, 64), delay_seconds=0,
        ))

        async def decoded(*_args):
            decoding.set()
            await finish.wait()
            return b"formerly eligible"

        owner.disk_job = decoded
        owner.scoped_capture.watch(stream, url, lambda: live)
        stream.provider = _Provider(*fragment)
        await asyncio.wait_for(decoding.wait(), 1)
        if change == "provider":
            stream.provider = _Provider(*fragment)
        elif change == "retarget":
            # Even when the URL has already switched back to the original.
            stream.retargets += 2
        elif change == "removed":
            live = False
        else:
            owner.scoped_capture.cancel()
        finish.set()
        await asyncio.gather(*owner.scoped_capture.tasks, return_exceptions=True)
        owner.save.assert_not_awaited()
        assert not owner.scoped_index.records()
        await owner.async_shutdown()

    asyncio.run(run())

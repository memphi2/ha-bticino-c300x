"""Camera selection, isolation and playback with synthetic sources."""

import asyncio
import io
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from custom_components.bticino_c300x import panel_camera as cam
from custom_components.bticino_c300x import panel_packets
from custom_components.bticino_c300x.smart_home import selection


def test_camera_selection():
    assert selection({"favorites": ["camera.x"]}) == {"favorites": ["camera.x"]}
    for ids in (
        ["sensor.outside"],
        ["camera.x"] * 2,
        [f"camera.c{i}" for i in range(17)],
    ):
        with pytest.raises(ValueError):
            selection({"cameras": ids})
    for settings in (
        {"mode": "bad"},
        {"interval": 1},
        {"primary": "camera.x"},
        {"primary": "camera.x", "alternate": "camera.x"},
        {"url": "secret"},
    ):
        with pytest.raises(ValueError):
            cam.validate(settings)
    for source in ("file:///tmp/test", "pipe:1", "concat:http://example.com"):
        with pytest.raises(ValueError):
            next(cam.demux(source, 1, Event()))


def sample():
    buf = io.BytesIO()
    Image.new("RGB", (800, 400), (0, 10, 40)).save(buf, "PNG")
    return SimpleNamespace(content=buf.getvalue())


@pytest.mark.parametrize("expanded,size", [(False, (360, 180)), (True, (960, 480))])
def test_stills_are_sent_as_baseline_jpeg(expanded, size):
    content = io.BytesIO()
    Image.new("RGB", (1600, 800), (0, 10, 40)).save(content, "PNG")
    head, jpeg = cam.still(48, content.getvalue(), expanded).split(b"\n", 1)
    assert head == f"%48 P {size[0]} {size[1]} 0 {len(jpeg)}".encode()
    with Image.open(io.BytesIO(jpeg)) as image:
        assert image.format == "JPEG" and image.size == size
        assert image.mode == "RGB" and not image.info.get("progressive")
        red, green, blue = image.getpixel((size[0] // 2, size[1] // 2))
        assert abs(red) <= 3 and abs(green - 10) <= 3 and abs(blue - 40) <= 3
    # A fraction of the raw pixels crosses the station link.
    assert len(jpeg) < size[0] * size[1] // 20


@pytest.mark.parametrize("expanded", [False, True])
def test_the_panel_decodes_the_stills_ha_sends(expanded):
    import os
    import subprocess
    from pathlib import Path

    binary = (
        Path(os.environ.get("C300X_PANEL_CACHE", Path.home() / ".cache/c300x-panel"))
        / "build/9.6.1/host/c300x-panel-dev"
    )
    if not binary.is_file():
        pytest.skip("Build the host panel with make -C panel dev first")
    source = Image.new("RGB", (1600, 900), (220, 30, 20))
    source.paste((20, 40, 230), (800, 0, 1600, 900))
    content = io.BytesIO()
    source.save(content, "PNG")
    head, jpeg = cam.still(5, content.getvalue(), expanded).split(b"\n", 1)
    w, h = head.split()[2:4]

    def decode(data, width=w):
        return subprocess.run(
            [binary, "--still", width, h], input=data, capture_output=True, check=False
        )

    done = decode(jpeg)
    assert done.returncode == 0
    with (
        Image.open(io.BytesIO(done.stdout)) as panel,
        Image.open(io.BytesIO(jpeg)) as reference,
    ):
        assert panel.size == reference.size == (int(w), int(h))
        middle = panel.width // 2
        for x in (4, middle - 20, middle + 20, panel.width - 4):
            for y in (4, panel.height // 2, panel.height - 4):
                expected = reference.getpixel((x, y))
                actual = panel.getpixel((x, y))
                assert all(abs(a - b) <= 4 for a, b in zip(actual, expected, strict=True))
    # A cut-off picture or a size other than announced shows no image.
    assert decode(jpeg[: len(jpeg) // 2]).returncode == 1
    assert decode(jpeg, str(int(w) + 16)).returncode == 1
    assert decode(b"not a picture").returncode == 1


def view(settings):
    loop = asyncio.get_running_loop()
    hass = SimpleNamespace(
        config=SimpleNamespace(components=set()),
        states={"camera.x": SimpleNamespace(state="idle")},
        async_add_executor_job=lambda f, *args: loop.run_in_executor(None, f, *args),
    )
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
    handler = cam.CameraView(
        hass, SimpleNamespace(options={cam.OPTION: settings}), writer
    )
    handler.platform = Mock(return_value="generic")
    return handler


async def wait_for_write(handler):
    async with asyncio.timeout(2):
        while not handler.writer.write.called:  # noqa: ASYNC110 - polls a mock
            await asyncio.sleep(0.01)
    return handler.writer.write.call_args.args[0]


def test_preview_checks_the_current_registry_row_once(monkeypatch):
    row = SimpleNamespace(platform=cam.DOMAIN, translation_key="doorbell_camera")
    registry = SimpleNamespace(async_get=Mock(return_value=row))
    monkeypatch.setattr(cam.er, "async_get", lambda hass: registry)
    handler = cam.CameraView(None, SimpleNamespace(options={}), None)
    assert handler.preview_allowed("camera.x")
    registry.async_get.assert_called_once_with("camera.x")
    row.translation_key = "unit_camera"
    assert handler.preview_allowed("camera.x")
    row.translation_key = "other"
    assert not handler.preview_allowed("camera.x")


def test_preview_and_local_exclusion(monkeypatch):
    async def run():
        snapshot = AsyncMock(return_value=sample())
        source = AsyncMock(return_value=None)
        monkeypatch.setattr(cam.camera, "async_get_image", snapshot)
        monkeypatch.setattr(cam.camera, "async_get_stream_source", source)
        handler = view({})
        row = SimpleNamespace(platform="generic", translation_key="other")
        monkeypatch.setattr(cam.er, "async_get", lambda hass: SimpleNamespace(async_get=lambda key: row))
        handler.select({48: "camera.x"}, -1)
        await handler.task
        assert handler.writer.write.call_args.args[0].startswith(b"%48 P")
        snapshot.assert_awaited_once()
        snapshot.reset_mock()
        handler.writer.write.reset_mock()
        handler.settings = {"interval": 5}
        handler.platform.return_value = "bticino_c300x"
        # The station's own camera other than its doorbell camera.
        row.platform = cam.DOMAIN
        handler.select({48: "camera.x"}, -1)
        assert handler.task is None and not handler.jobs
        snapshot.assert_not_awaited()
        handler.select({48: "camera.x"}, 48)
        assert (await wait_for_write(handler)).startswith(b"%48 P")
        source.assert_not_awaited()
        await handler.close()
        assert not handler.jobs

    asyncio.run(run())


def test_stream_switch_and_cleanup(monkeypatch):
    async def run():
        closed = Event()

        def fake(source, index, stop, *, verify_ssl, resize):
            assert resize
            assert verify_ssl is True
            try:
                yield cam.packet(index, "H", 320, 192, b"data")
                stop.wait(1)
            finally:
                closed.set()

        monkeypatch.setattr(cam, "demux", fake)
        source = AsyncMock(return_value="rtsp://example.invalid/path")
        monkeypatch.setattr(cam.camera, "async_get_stream_source", source)
        handler = view({"primary": "camera.x", "alternate": "camera.low"})
        handler.select({48: "camera.x"}, 48)
        assert await wait_for_write(handler) == b"%48 H 320 192 0 4\ndata"
        source.assert_awaited_once_with(handler.hass, "camera.low")
        handler.select({0: "sensor.x"}, -1)
        await handler.close()
        assert closed.is_set()

    asyncio.run(run())


@pytest.mark.parametrize(
    "mode,expected", [("auto", b"%48 P"), ("stream", b"%48 E"), ("still", b"%48 P")]
)
def test_playback_policy(monkeypatch, mode, expected):
    async def run():
        snapshot = AsyncMock(return_value=sample())
        source = AsyncMock(side_effect=TimeoutError)
        monkeypatch.setattr(cam.camera, "async_get_image", snapshot)
        monkeypatch.setattr(cam.camera, "async_get_stream_source", source)
        handler = view({"mode": mode})
        handler.select({48: "camera.x"}, 48)
        assert (await wait_for_write(handler)).startswith(expected)
        assert snapshot.await_count == int(mode != "stream")
        assert source.await_count == int(mode != "still")
        await handler.close()

    asyncio.run(run())


def test_cached_doorbell_preview_before_live(monkeypatch):
    async def run():
        handler = view({})
        handler.platform.return_value = "bticino_c300x"
        row = SimpleNamespace(platform=cam.DOMAIN, translation_key="doorbell_camera")
        monkeypatch.setattr(
            cam.er, "async_get", lambda hass: SimpleNamespace(async_get=lambda key: row)
        )
        snapshot = AsyncMock(return_value=sample())
        monkeypatch.setattr(cam.camera, "async_get_image", snapshot)
        handler.stream = AsyncMock(side_effect=TimeoutError)
        handler.select({48: "camera.x"}, -1)
        await asyncio.wait_for(handler.task, 2)
        assert handler.writer.write.call_args.args[0].startswith(b"%48 P")
        snapshot.assert_awaited_once()
        handler.stream.assert_not_awaited()
        # The panel draws on the station's video plane: its own camera stays a still.
        handler.writer.write.reset_mock()
        handler.select({48: "camera.x"}, 48)
        assert (await wait_for_write(handler)).startswith(b"%48 P")
        assert snapshot.await_count == 2
        handler.stream.assert_not_awaited()
        await handler.close()
        row.translation_key = "other"
        handler.select({48: "camera.x"}, -1)
        assert handler.task is None

    asyncio.run(run())


def test_rtsp_requests_picture_and_sound(monkeypatch):
    opened = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(cam.av, "open", opened)
    with pytest.raises(TimeoutError):
        next(cam.demux("rtsp://example.invalid/live", 48, Event()))
    assert opened.call_args.kwargs["options"]["allowed_media_types"] == "video+audio"


def test_unchanged_thumbnail_skips_conversion(monkeypatch):
    content = sample().content
    digest, first = cam.changed_still(48, content, False, None)
    assert first.startswith(b"%48 P")
    render = Mock(wraps=cam.still)
    monkeypatch.setattr(cam, "still", render)
    assert cam.changed_still(48, content, False, digest) == (digest, None)
    render.assert_not_called()
    assert cam.changed_still(48, content, False, None)[1] == first


def test_image_entity_no_stream(monkeypatch):
    async def run():
        handler = view({"mode": "stream"})
        handler.hass.states["image.test"] = SimpleNamespace(state="ready")
        handler.stream = AsyncMock()
        fetch = AsyncMock(return_value=sample())
        monkeypatch.setattr(cam.ha_image, "async_get_image", fetch)
        for detail in (-1, 48):
            handler.writer.write.reset_mock()
            handler.select({48: "image.test"}, detail)
            assert (await wait_for_write(handler)).startswith(b"%48 P")
            await handler.close()
        assert fetch.await_count == 2
        handler.stream.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("queue", "decoder_queue"),
        ("short", "decoder_short"),
        ("stall", "decoder_stall"),
        ("eof", "decoder_eof"),
        ("unknown", "decoder_failed"),
        ("", "decoder_failed"),
    ],
)
def test_first_stream_stop_reason_survives_cleanup(code, expected):
    async def run():
        handler = view({"mode": "stream"})

        async def decoder(index, key):
            await handler.send(cam.packet(index, "H", 320, 240, b"demo"))
            handler.decoder_failed(code)

        handler.stream = decoder
        handler.select({48: "camera.x"}, 48)
        await asyncio.wait_for(handler.task, 2)
        handler.ended("navigation")
        await handler.close()
        assert handler.report["end"] == expected
        assert handler.report["packets_forwarded"] == 1
        assert "camera.x" not in repr(handler.report)

    asyncio.run(run())


@pytest.mark.parametrize("verify,expected", [(True, "1"), (False, "0"), (None, "1")])
def test_rtsps_uses_only_explicit_entity_tls_option(monkeypatch, verify, expected):
    async def run():
        handler = view({})
        handler.platform.return_value = "unifiprotect"
        monkeypatch.setattr(
            cam.camera,
            "async_get_stream_source",
            AsyncMock(return_value="rtsps://example.invalid/live"),
        )
        entity = SimpleNamespace(
            stream_options={} if verify is None else {"verify_ssl": verify}
        )
        monkeypatch.setattr(
            cam.camera, "get_camera_from_entity_id", Mock(return_value=entity)
        )
        opened = Mock(side_effect=TimeoutError)
        monkeypatch.setattr(cam.av, "open", opened)
        with pytest.raises(TimeoutError):
            await handler.stream(48, "camera.x")
        opened.assert_called_once()
        opts = opened.call_args.kwargs["options"]
        assert opts["tls_verify"] == expected and opts["allowed_media_types"] == "video+audio"

    asyncio.run(run())


@pytest.mark.parametrize("codec,types", [("H", (7, 8)), ("V", (64, 66, 68))])
def test_parameter_sets_from_rtsp(codec, types):
    prefix = b"\0\0\0\1"
    extra = b"".join(prefix + bytes([kind]) + b"x" for kind in types)
    picture = prefix + b"\x65frame"
    assert panel_packets._decoder_headers(codec, extra, picture) == extra
    assert panel_packets._decoder_headers(codec, extra, extra + picture) == b""
    assert panel_packets._decoder_headers(codec, None, picture) == b""
    assert panel_packets._decoder_headers(codec, b"\1avcc", picture) == b""


def test_unifi_overview_once_then_live_without_still_fallback(monkeypatch):
    async def run():
        handler = view({})
        handler.platform.return_value = "unifiprotect"
        row = SimpleNamespace(platform="unifiprotect")
        monkeypatch.setattr(cam.er, "async_get", lambda hass: SimpleNamespace(async_get=lambda key: row))
        snapshot = AsyncMock(return_value=sample())
        monkeypatch.setattr(cam.camera, "async_get_image", snapshot)
        handler.stream = AsyncMock(
            side_effect=cam.CameraClosed("unsupported_resolution")
        )
        handler.select({48: "camera.x"}, -1)
        await asyncio.wait_for(handler.task, 2)
        assert handler.writer.write.call_args.args[0].startswith(b"%48 P")
        handler.stream.assert_not_awaited()
        handler.select({48: "camera.x"}, 48)
        await asyncio.wait_for(handler.task, 2)
        snapshot.assert_awaited_once()
        handler.stream.assert_awaited_once_with(48, "camera.x")
        assert handler.writer.write.call_args.args[0] == b"%48 E 0 0 2 0\n"
        assert handler.report["end"] == "unsupported_resolution"
        await handler.close()

    asyncio.run(run())


@pytest.mark.parametrize("platform", ["generic", "unifiprotect"])
def test_same_device_does_not_prove_same_lens(monkeypatch, platform):
    async def run():
        handler = view({})
        handler.platform.return_value = platform
        rows = {}
        for key in ("camera.x", "camera.other_lens"):
            rows[key] = SimpleNamespace(
                entity_id=key, domain="camera", platform=platform,
                config_entry_id="entry", device_id="device", disabled_by=None,
            )
            handler.hass.states[key] = SimpleNamespace(
                state="idle",
                attributes={
                    "width": 3840 if key == "camera.x" else 704,
                    "height": 2160 if key == "camera.x" else 400,
                    "supported_features": cam.camera.CameraEntityFeature.STREAM,
                },
            )
        registry = SimpleNamespace(async_get=rows.get)
        monkeypatch.setattr(cam.er, "async_get", lambda hass: registry)
        monkeypatch.setattr(cam.er, "async_entries_for_device", lambda *_: list(rows.values()))
        monkeypatch.setattr(
            cam.camera, "get_camera_from_entity_id", lambda *_: SimpleNamespace(_is_package=False)
        )
        source = AsyncMock(side_effect=lambda hass, key: "rtsp://example.invalid/" + key)
        monkeypatch.setattr(cam.camera, "async_get_stream_source", source)

        async def oversized(index, key, url, *, resize=False):
            if key == "camera.x" and not resize:
                raise cam.CameraClosed("unsupported_resolution")

        handler._forward = AsyncMock(side_effect=oversized)
        await handler.stream(48, "camera.x")
        source.assert_awaited_once_with(handler.hass, "camera.x")
        handler._forward.assert_awaited_with(
            48, "camera.x", "rtsp://example.invalid/camera.x", resize=True
        )

        for settings in ({"mode": "stream"}, {"primary": "camera.y", "alternate": "camera.x"}):
            handler.settings = settings
            handler._forward.reset_mock()
            await handler.stream(48, "camera.x")
            handler._forward.assert_awaited_once_with(
                48, "camera.x", "rtsp://example.invalid/camera.x", resize=True
            )

    asyncio.run(run())


def test_protect_uses_active_tier_without_secondary_entities(monkeypatch):
    from enum import Enum

    class Tier(Enum):
        HIGH = 1
        MEDIUM = 2
        LOW = 3
        PACKAGE = 4

    async def run():
        handler = view({})
        handler.platform.return_value = "unifiprotect"
        source = "rtsps://camera.invalid/high"
        urls = {
            Tier.LOW: "rtsps://camera.invalid/low",
            Tier.MEDIUM: "rtsps://camera.invalid/medium",
        }
        streams = SimpleNamespace(
            get_active_stream_qualities=lambda: list(Tier),
            get_stream_url=lambda tier, *, srtp: urls[tier] if not srtp else None,
        )
        entity = SimpleNamespace(
            _quality=Tier.HIGH,
            _is_package=False,
            _disable_stream=False,
            _public=SimpleNamespace(id="cam"),
            data=SimpleNamespace(get_rtsps_streams=Mock(return_value=streams)),
        )
        monkeypatch.setattr(cam.camera, "get_camera_from_entity_id", lambda *_: entity)
        monkeypatch.setattr(
            cam.camera, "async_get_stream_source", AsyncMock(return_value=source)
        )
        handler._forward = AsyncMock(
            side_effect=[cam.CameraClosed("unsupported_resolution"), None]
        )
        await handler.stream(48, "camera.x")
        assert [c.args[2] for c in handler._forward.await_args_list] == [
            source,
            urls[Tier.LOW],
        ]
        entity.data.get_rtsps_streams.assert_called_once_with("cam")
        handler._forward = AsyncMock()
        await handler.stream(48, "camera.x")
        handler._forward.assert_awaited_once_with(48, "camera.x", source)
        handler._forward = AsyncMock(
            side_effect=[
                cam.CameraClosed("unsupported_resolution"),
                cam.CameraClosed("no_video_track"),
            ]
        )
        with pytest.raises(cam.CameraClosed) as failed:
            await handler.stream(48, "camera.x")
        assert failed.value.reason == "no_video_track"
        urls[Tier.LOW] = "rtsps://other.invalid/live"
        assert list(handler._protect_sources("camera.x", source)) == [urls[Tier.MEDIUM]]
        entity._is_package = True
        assert not list(handler._protect_sources("camera.x", source))
        entity._is_package = False
        entity._disable_stream = True
        assert not list(handler._protect_sources("camera.x", source))

    asyncio.run(run())


@pytest.mark.parametrize("platform", ["unifiprotect", "generic"])
def test_scale_live_4k_when_no_lower_tier(monkeypatch, platform):
    buffer = io.BytesIO()
    with cam.av.open(buffer, "w", format="mp4") as output:
        stream = output.add_stream("libx264", rate=10)
        stream.codec_context.width, stream.codec_context.height = 3840, 2160
        stream.codec_context.options = {"preset": "ultrafast", "threads": "2"}
        for color in ("red", "green", "blue"):
            image = Image.new("RGB", (3840, 2160), color)
            for pkt in stream.encode(cam.av.VideoFrame.from_image(image)):
                output.mux(pkt)
        for pkt in stream.encode():
            output.mux(pkt)
    real_open = cam.av.open
    data = buffer.getvalue()
    opened = Mock(side_effect=lambda *_a, **_kw: real_open(io.BytesIO(data)))
    monkeypatch.setattr(cam.av, "open", opened)
    # Each decoded picture reads the clock, and each one sent on its arrival.
    clock = iter((1, 1, 1.05, 1.2, 1.2))
    monkeypatch.setattr(cam, "monotonic", lambda: next(clock))
    monkeypatch.setattr(panel_packets, "monotonic", cam.monotonic)

    async def run():
        handler = view({})
        handler.platform.return_value = platform
        handler._protect_sources = Mock(return_value=[])
        handler.send = AsyncMock()
        monkeypatch.setattr(
            cam.camera,
            "async_get_stream_source",
            AsyncMock(return_value="rtsp://example.invalid/high"),
        )
        await handler.stream(48, "camera.x")
        assert opened.call_count == (2 if platform == "unifiprotect" else 1)
        assert handler.send.await_count == 2
        for call, channel in zip(handler.send.await_args_list, (0, 2), strict=True):
            header, jpeg = call.args[0].split(b"\n", 1)
            assert header == f"%48 J 704 400 17778 {len(jpeg)}".encode()
            with Image.open(io.BytesIO(jpeg)) as image:
                assert image.size == (704, 400)
                assert image.getpixel((10, 10))[channel] > 220

    asyncio.run(run())


def test_large_camera_boundaries():
    with pytest.raises(ValueError):
        panel_packets.dimensions(3840, 2160, None)
    for size in [(0, 0), (4096, 4096), (7680, 4320)]:
        with pytest.raises(ValueError):
            panel_packets.dimensions(*size, None, resize=True)


@pytest.mark.parametrize("detail", [-1, 48])
def test_image_provider_only_on_change_retry_or_recovery(monkeypatch, detail):
    async def run():
        handler = view({})
        handler.task = asyncio.current_task()
        state = SimpleNamespace(state="2026-01-01T12:00:00+00:00")
        handler.hass.states["image.test"] = state
        first = state.state
        second = "2026-01-01T12:01:00+00:00"
        reads = []

        async def fetch(*args, **kwargs):
            reads.append(state.state)
            if len(reads) == 2:
                raise TimeoutError
            return sample()

        ticks = iter([first, second, second, second, "unavailable", second, None])

        async def tick(seconds):
            assert seconds == (5 if detail >= 0 else 15)
            state.state = next(ticks)
            if state.state is None:
                raise asyncio.CancelledError

        monkeypatch.setattr(cam.ha_image, "async_get_image", fetch)
        monkeypatch.setattr(cam.asyncio, "sleep", tick)
        with pytest.raises(asyncio.CancelledError):
            await handler._run({48: "image.test"}, detail)
        assert reads == [first, second, second, second]

    asyncio.run(run())


def test_h265_reaches_the_panel_only_as_jpeg():
    """The station's panel decodes H.264 and JPEG; H.265 is decoded here."""
    import av

    frame = av.VideoFrame.from_image(Image.new("RGB", (640, 360), (200, 0, 0)))
    compressed = SimpleNamespace(
        size=10, is_keyframe=True, dts=0, pts=0, time_base=None,
        decode=lambda: [frame],
    )
    track = SimpleNamespace(
        codec_context=SimpleNamespace(name="hevc", width=640, height=360),
        display_aspect_ratio=None,
    )
    container = SimpleNamespace(
        streams=SimpleNamespace(video=[track]), demux=lambda t: iter([compressed])
    )
    _, data = next(panel_packets.packets(container, 48, Event(), True))
    head, jpeg = data.split(b"\n", 1)
    assert head.split()[1] == b"J" and jpeg.startswith(b"\xff\xd8")
    # A recording is not scaled, so an H.265 one is not played at all.
    with pytest.raises(cam.CameraClosed, match="unsupported_codec"):
        next(panel_packets.packets(container, 48, Event(), False))


def test_picture_timing_survives_the_bitstream_filter(monkeypatch):
    """Some PyAV releases empty the packet the filter took over: the timing
    sent on must be the one read before filtering."""
    from fractions import Fraction

    class Part(bytes):
        pts = dts = time_base = None

        @property
        def size(self):
            return len(self)

    class Filter:
        def __init__(self, name, track):
            assert name == "h264_mp4toannexb"

        def filter(self, compressed):
            data = Part(compressed.data)
            compressed.pts = compressed.dts = compressed.time_base = None
            return [data]

    monkeypatch.setattr(panel_packets.av, "BitStreamFilterContext", Filter)
    base = Fraction(1, 90000)
    pictures = [
        SimpleNamespace(
            data=b"\x00\x00\x00\x01\x65" + bytes([i]), size=6, is_keyframe=i == 0,
            pts=i * 9000, dts=i * 9000, time_base=base,
        )
        for i in range(3)
    ]
    track = SimpleNamespace(
        codec_context=SimpleNamespace(name="h264", width=320, height=192, extradata=None),
        display_aspect_ratio=None,
    )
    container = SimpleNamespace(
        streams=SimpleNamespace(video=[track]), demux=lambda t: iter(pictures)
    )
    parts = [part for part, _chunk in panel_packets.packets(container, 48, Event(), False)]
    assert [float(p.dts * p.time_base) for p in parts] == pytest.approx([0, 0.1, 0.2])
    assert [float(p.pts * p.time_base) for p in parts] == pytest.approx([0, 0.1, 0.2])

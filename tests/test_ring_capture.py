from __future__ import annotations

# ruff: noqa: E402
import asyncio
import contextlib
import json
import socket
import sys
import threading
import types
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from custom_components.bticino_c300x import ring_capture as ring_capture_module
from custom_components.bticino_c300x.audio_codec_cache import cached_audio_codec
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera_media.capture_binding import (
    RingCaptureBinding,
)
from custom_components.bticino_c300x.camera_media.rtsp_probe import (
    HomeAssistantError as RtspProbeHomeAssistantError,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_VIDEO_PORT,
    CONF_VIDEO_STREAM_PATH,
)
from custom_components.bticino_c300x.ring_capture import (
    _announcement_input_path,
    _async_announcement_input_path,
    _async_mkdir,
    _async_rtsp_options,
    _async_run_ffmpeg,
    _async_run_ffmpeg_command,
    _async_talkback_codec_is_pcmu,
    _async_wait_rtsp_ready,
    _capture_frame_offsets,
    _capture_media_dirs,
    _capture_metadata_path,
    _capture_output_path,
    _capture_stream_path,
    _capture_work_dir,
    _resolve_root,
    _rtsp_url_from_status,
    _safe_c300x_path,
    _validate_duration,
    async_capture_doorbell_ring_call,
    raise_if_ring_answer_blocked,
    raise_if_ring_capture_blocked,
    ring_capture_media_items,
    ring_capture_media_path,
    ring_capture_media_url,
)
from custom_components.bticino_c300x.ring_talkback import (
    _create_speex_encoder,
    _open_talkback_socket,
    _talkback_host_for_socket,
)

HomeAssistantError = ring_capture_module.HomeAssistantError


@dataclass
class _FakeConfig:
    root: Path
    media_dirs: dict[str, str] = field(init=False)

    def __post_init__(self) -> None:
        self.media_dirs = {"local": str(self.root / "media")}

    def path(self, *parts: str) -> str:
        return str(self.root.joinpath(*parts))


@dataclass
class _FakeHass:
    root: Path
    config: _FakeConfig = field(init=False)
    executor_jobs: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.config = _FakeConfig(self.root)

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        self.executor_jobs.append(getattr(func, "__name__", str(func)))
        return func(*args)


@dataclass
class _FakeApi:
    status: dict[str, Any]
    audio_codec_status: dict[str, Any] | Exception | None = None
    audio_codec_status_calls: int = 0

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        bridge = {"media_owner": "idle", "clients": 0}
        bridge.update(self.status.get("bridge", {}))
        return {**self.status, "bridge": bridge}

    async def async_audio_codec_status(self) -> dict[str, Any]:
        self.audio_codec_status_calls += 1
        if isinstance(self.audio_codec_status, Exception):
            raise self.audio_codec_status
        return self.audio_codec_status or {}


@dataclass
class _FakeRuntimeData:
    api: _FakeApi
    event_state: Any = field(
        default_factory=lambda: types.SimpleNamespace(audio_codec="speex")
    )


@dataclass
class _FakeEntry:
    runtime_data: _FakeRuntimeData
    data: dict[str, Any]
    options: dict[str, Any] = field(default_factory=dict)
    entry_id: str = "test-entry"


async def _never_called_talkback(*_args: Any, **_kwargs: Any) -> None:
    raise AssertionError("talkback must not run for capture without announcement")


async def _noop_talkback(*_args: Any, **_kwargs: Any) -> None:
    return None


async def _to_thread_inline(func, /, *args, **kwargs):  # noqa: ANN001
    return func(*args, **kwargs)


def test_capture_stream_path_prefers_audio_path_when_audio_is_requested() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({})),
        data={CONF_VIDEO_STREAM_PATH: "/configured"},
    )

    assert _capture_stream_path(
        entry,
        {
            "stream_path": "/video",
            "audio_stream_path": "/audio",
            "recorder_stream_path": "/recorder",
        },
        include_audio=True,
    ) == "/audio"
    assert _capture_stream_path(
        entry,
        {
            "stream_path": "/video",
            "audio_stream_path": "/audio",
            "recorder_stream_path": "/recorder",
        },
        include_audio=False,
    ) == "/recorder"
    assert _capture_stream_path(
        entry,
        {"stream_path": "/video", "audio_stream_path": "/audio"},
        include_audio=True,
    ) == "/audio"
    assert _capture_stream_path(entry, {"stream_path": "/video"}) == "/video"
    assert _capture_stream_path(entry, {}) == "/configured"


def test_rtsp_url_uses_entry_host_port_and_status_path() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({})),
        data={
            CONF_AGENT_HOST: "192.0.2.10",
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: "/configured",
        },
    )

    assert (
        _rtsp_url_from_status(
            entry,
            {"recorder_stream_path": "doorbell-recorder"},
            include_audio=False,
        )
        == "rtsp://192.0.2.10:6554/doorbell-recorder"
    )


def test_rtsp_url_brackets_ipv6_host() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({})),
        data={
            CONF_AGENT_HOST: "fe80::1%wlan0",
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: "/configured",
        },
    )

    assert (
        _rtsp_url_from_status(entry, {"recorder_stream_path": "/doorbell"})
        == "rtsp://[fe80::1%25wlan0]:6554/doorbell"
    )


def test_rtsp_url_rejects_missing_host_or_invalid_port() -> None:
    missing_host = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({})),
        data={CONF_VIDEO_PORT: 6554},
    )
    bad_port = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: "bad"},
    )

    with pytest.raises(HomeAssistantError, match="agent host is not configured"):
        _rtsp_url_from_status(missing_host, {"recorder_stream_path": "/doorbell"})
    with pytest.raises(HomeAssistantError, match="RTSP port is invalid"):
        _rtsp_url_from_status(bad_port, {"recorder_stream_path": "/doorbell"})


def test_talkback_socket_supports_ipv6_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int, int]] = []

    class _FakeSocket:
        def __init__(self, family: int, socktype: int, proto: int) -> None:
            calls.append((family, socktype, proto))
            self.closed = False

        def close(self) -> None:
            self.closed = True

    def _getaddrinfo(host: str, port: int, **kwargs: Any) -> list[tuple[Any, ...]]:
        assert host == "fe80::1%wlan0"
        assert port == 40004
        assert kwargs == {"type": socket.SOCK_DGRAM}
        return [
            (
                socket.AF_INET6,
                socket.SOCK_DGRAM,
                socket.IPPROTO_UDP,
                "",
                ("fe80::1", 40004, 0, 2),
            )
        ]

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_talkback.socket.getaddrinfo",
        _getaddrinfo,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_talkback.socket.socket",
        _FakeSocket,
    )

    sock, target = _open_talkback_socket("[fe80::1%25wlan0]")

    assert _talkback_host_for_socket("[fe80::1%25wlan0]") == "fe80::1%wlan0"
    assert calls == [(socket.AF_INET6, socket.SOCK_DGRAM, socket.IPPROTO_UDP)]
    assert target == ("fe80::1", 40004, 0, 2)
    sock.close()
    assert sock.closed is True


def test_capture_output_path_rejects_paths_outside_allowed_roots(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")

    assert _capture_output_path(
        hass,
        str(tmp_path / "config" / "media" / "c300x" / "clip.mp4"),
    ).name == "clip.mp4"
    for refused in (
        tmp_path / "config" / "www" / "bad.mp4",
        tmp_path / "config" / "www" / "c300x" / "clip.mp4",
        tmp_path / "config" / "c300x" / "clip.mp4",
    ):
        with pytest.raises(HomeAssistantError):
            _capture_output_path(hass, str(refused))
    with pytest.raises(HomeAssistantError):
        _capture_output_path(hass, "/media/c300x/clip.mkv")


def test_capture_output_path_defaults_to_ha_local_media_dir(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")

    target = _capture_output_path(hass, None)

    assert target.parent == tmp_path / "config" / "media" / "c300x"
    assert target.name.startswith("doorbell_")
    assert target.suffix == ".mp4"


def test_ring_capture_media_items_list_local_mp4s(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")
    local_dir = tmp_path / "config" / "media" / "c300x"
    local_dir.mkdir(parents=True)
    older = local_dir / "doorbell_20260719_100000.mp4"
    newer = local_dir / "doorbell_20260719_100001.mp4"
    ignored = local_dir / "latest.raw.wav"
    older.write_bytes(b"old")
    newer.write_bytes(b"newer")
    ignored.write_bytes(b"wav")

    items = ring_capture_media_items(hass)

    assert [item["id"] for item in items] == [newer.name, older.name]
    assert items[0]["title"] == "Ring capture 2026-07-19 10:00:01"
    assert ring_capture_media_path(hass, newer.name) == newer
    assert ring_capture_media_path(hass, "../bad.mp4") is None
    assert ring_capture_media_url(newer.name) == (
        "/api/bticino_c300x/ring-captures/doorbell_20260719_100001.mp4"
    )


def test_capture_media_dirs_include_configured_media_roots(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")
    custom_media = tmp_path / "custom-media"
    hass.config.media_dirs = {
        "local": str(custom_media),
        "archive": str(tmp_path / "archive"),
    }

    assert _capture_media_dirs(hass)[:3] == (
        custom_media / "c300x",
        tmp_path / "archive" / "c300x",
        tmp_path / "config" / "media" / "c300x",
    )


def test_capture_work_dir_defaults_below_the_media_root(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")

    assert _capture_work_dir(hass) == tmp_path / "config" / "media" / "c300x"


def test_capture_work_dir_accepts_directory_not_wav_file(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")
    wav_dir = tmp_path / "config" / "media" / "c300x" / "analysis"

    assert _capture_work_dir(hass, str(wav_dir)) == wav_dir
    with pytest.raises(HomeAssistantError):
        _capture_work_dir(hass, str(wav_dir / "clip.wav"))


def test_capture_duration_validation_rejects_invalid_values() -> None:
    assert _validate_duration("5") == 5
    for value in ("bad", 0, 16):
        with pytest.raises(HomeAssistantError):
            _validate_duration(value)


def test_announcement_path_allows_only_the_media_root(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path / "config")
    announcement = tmp_path / "config" / "media" / "c300x" / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")

    assert _announcement_input_path(hass, str(announcement)) == announcement
    with pytest.raises(HomeAssistantError):
        _announcement_input_path(hass, str(tmp_path / "announce.wav"))
    with pytest.raises(HomeAssistantError):
        _announcement_input_path(
            hass,
            str(tmp_path / "config" / "media" / "c300x" / "missing.wav"),
        )


@pytest.mark.parametrize(
    "folder", [("www", "c300x"), ("c300x",)], ids=["www", "config"]
)
def test_announcement_path_refuses_the_config_folders(
    tmp_path: Path, folder: tuple[str, ...]
) -> None:
    hass = _FakeHass(tmp_path / "config")
    announcement = tmp_path / "config" / Path(*folder) / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")

    with pytest.raises(HomeAssistantError, match="below /media/c300x"):
        _announcement_input_path(hass, str(announcement))
    with pytest.raises(HomeAssistantError, match="below /media/c300x"):
        _announcement_input_path(hass, "/www/c300x/announce.wav")


def test_announcement_path_async_fallback_without_executor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_root = tmp_path / "config"
    announcement = config_root / "media" / "c300x" / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")
    hass = types.SimpleNamespace(config=_FakeConfig(config_root))
    monkeypatch.setattr(asyncio, "to_thread", _to_thread_inline)

    assert (
        asyncio.run(_async_announcement_input_path(hass, str(announcement)))
        == announcement
    )


def test_safe_c300x_path_accepts_the_static_media_root_without_config() -> None:
    assert _safe_c300x_path(
        types.SimpleNamespace(),
        Path("/media/c300x/clip.mp4"),
        "output",
    ) == Path("/media/c300x/clip.mp4")
    with pytest.raises(HomeAssistantError):
        _safe_c300x_path(
            types.SimpleNamespace(), Path("/config/www/c300x/clip.mp4"), "output"
        )


def test_safe_c300x_path_reports_a_nul_byte_as_an_invalid_path() -> None:
    from homeassistant.exceptions import HomeAssistantError

    with pytest.raises(HomeAssistantError, match="Invalid C300X output path"):
        _safe_c300x_path(types.SimpleNamespace(), Path("/media/c300x/a\x00.mp4"), "output")


def test_resolve_root_returns_original_path_on_os_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = Path("/media/c300x")

    def _raise_os_error(self: Path, *, strict: bool = False) -> Path:
        raise OSError

    monkeypatch.setattr(Path, "resolve", _raise_os_error)

    assert _resolve_root(target) == target


def test_async_mkdir_uses_thread_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "analysis"
    monkeypatch.setattr(asyncio, "to_thread", _to_thread_inline)

    asyncio.run(_async_mkdir(types.SimpleNamespace(), target))

    assert target.is_dir()


def test_capture_resolves_announcement_path_in_executor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    announcement = tmp_path / "config" / "media" / "c300x" / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ready(_rtsp_url: str) -> None:
        return None

    async def _ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _talkback(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_run_ffmpeg",
        _ffmpeg,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _talkback,
    )

    asyncio.run(
        async_capture_doorbell_ring_call(
            hass,
            entry,
            output_path=str(target),
            announcement_path=str(announcement),
        )
    )

    assert "_announcement_input_path" in hass.executor_jobs


def test_rtsp_options_probe_uses_fake_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, int]] = []
    writes: list[bytes] = []

    class _Reader:
        async def read(self, _size: int) -> bytes:
            return b"RTSP/1.0 200 OK\r\nCSeq: 1\r\n\r\n"

    class _Writer:
        def write(self, payload: bytes) -> None:
            writes.append(payload)

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def _open_connection(host: str, port: int) -> tuple[_Reader, _Writer]:
        calls.append((host, port))
        return _Reader(), _Writer()

    monkeypatch.setattr(asyncio, "open_connection", _open_connection)

    asyncio.run(_async_rtsp_options("rtsp://192.0.2.10:6554/doorbell"))

    assert calls == [("192.0.2.10", 6554)]
    assert writes[0].startswith(b"OPTIONS rtsp://192.0.2.10:6554/doorbell RTSP/1.0")


@pytest.mark.parametrize(
    "response",
    [
        b"HTTP/1.1 200 OK\r\n\r\n",
        b"RTSP/1.0 503 Service Unavailable\r\n\r\n",
    ],
)
def test_rtsp_options_probe_rejects_bad_responses(
    monkeypatch: pytest.MonkeyPatch,
    response: bytes,
) -> None:
    class _Reader:
        async def read(self, _size: int) -> bytes:
            return response

    class _Writer:
        def write(self, _payload: bytes) -> None:
            return None

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def _open_connection(_host: str, _port: int) -> tuple[_Reader, _Writer]:
        return _Reader(), _Writer()

    monkeypatch.setattr(asyncio, "open_connection", _open_connection)

    with pytest.raises(RtspProbeHomeAssistantError):
        asyncio.run(_async_rtsp_options("rtsp://192.0.2.10:6554/doorbell"))


def test_rtsp_options_probe_rejects_invalid_rtsp_url() -> None:
    with pytest.raises(RtspProbeHomeAssistantError, match="Invalid C300X RTSP URL"):
        asyncio.run(_async_rtsp_options("http://192.0.2.10:6554/doorbell"))


def test_wait_rtsp_ready_returns_after_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def _probe(rtsp_url: str) -> None:
        calls.append(rtsp_url)

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_rtsp_options",
        _probe,
    )

    asyncio.run(_async_wait_rtsp_ready("rtsp://192.0.2.10:6554/doorbell"))

    assert calls == ["rtsp://192.0.2.10:6554/doorbell"]


def test_wait_rtsp_ready_raises_after_probe_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    async def _probe(_rtsp_url: str) -> None:
        nonlocal attempts
        attempts += 1
        raise OSError("not ready")

    async def _sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_rtsp_options",
        _probe,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._RTSP_READY_TIMEOUT_SECONDS",
        0.001,
    )
    monkeypatch.setattr(asyncio, "sleep", _sleep)

    with pytest.raises(HomeAssistantError, match="RTSP stream was not ready") as err:
        asyncio.run(_async_wait_rtsp_ready("rtsp://192.0.2.10:6554/doorbell"))

    assert attempts > 0
    assert isinstance(err.value.__cause__, OSError)


def test_capture_runs_ffmpeg_after_rtsp_ready(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[str, Any]] = []
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi({"recorder_stream_path": "/doorbell-recorder"})
        ),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ready(rtsp_url: str) -> None:
        calls.append(("ready", rtsp_url))

    async def _ffmpeg(
        rtsp_url: str,
        output: Path,
        *,
        work_dir: Path | None,
        duration_seconds: int,
        include_audio: bool,
    ) -> None:
        calls.append(
            (
                "ffmpeg",
                (
                    rtsp_url,
                    output,
                    work_dir,
                    duration_seconds,
                    include_audio,
                ),
            )
        )

    async def _talkback(
        _entry: Any,
        host: str,
        source: Path | None,
        _stop_event: Any,
        *,
        codec_pcmu: bool = False,
    ) -> None:
        calls.append(("talkback", (host, source, codec_pcmu)))

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_run_ffmpeg",
        _ffmpeg,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _talkback,
    )

    result = asyncio.run(
        async_capture_doorbell_ring_call(
            hass,
            entry,
            output_path=str(target),
            duration_seconds=4,
            include_audio=True,
        )
    )

    assert result["output_path"] == str(target)
    work_dir = Path(result["metadata_path"]).parent
    assert ("ready", "rtsp://192.0.2.10:6554/doorbell-recorder") in calls
    assert (
        "ffmpeg",
            (
                "rtsp://192.0.2.10:6554/doorbell-recorder",
                target,
                work_dir,
                4,
                True,
        ),
    ) in calls
    assert ("talkback", ("192.0.2.10", None, False)) in calls
    metadata_path = _capture_metadata_path(tmp_path / "config" / "media" / "c300x")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["capture_id"]
    assert metadata["output_path"] == str(target)
    assert metadata["metadata_path"] == str(metadata_path.resolve())
    assert metadata["raw_wav_path"] == str(
        work_dir / "latest.raw.wav"
    )
    # The recording's audio is not decoded a second time into another file.
    assert "processed_wav_path" not in metadata
    assert metadata["frames"] == [
        str(work_dir / "frame_01.jpg"),
        str(work_dir / "frame_02.jpg"),
        str(work_dir / "frame_03.jpg"),
    ]


def test_capture_blocks_when_rtsp_client_is_active(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi(
                {
                    "recorder_stream_path": "/doorbell-recorder",
                    "bridge": {"media_owner": "agent", "clients": 1},
                }
            )
        ),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ready(_rtsp_url: str) -> None:
        raise AssertionError("busy capture must not probe RTSP")

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )

    with pytest.raises(HomeAssistantError, match="ring capture busy"):
        asyncio.run(
            async_capture_doorbell_ring_call(
                hass,
                entry,
                output_path=str(target),
            )
        )


def test_capture_block_guard_reads_typed_mapping_status() -> None:
    status = MappingProxyType(
        {
            "bridge": MappingProxyType(
                {
                    "media_owner": "agent",
                    "clients": "1",
                }
            )
        }
    )

    with pytest.raises(HomeAssistantError, match="ring capture busy"):
        raise_if_ring_capture_blocked(status)


def test_capture_allows_shared_ring_preview_when_agent_reports_capacity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi(
                {
                    "recorder_stream_path": "/doorbell-recorder",
                    "bridge": {
                        "media_owner": "ring",
                        "ring_call_active": True,
                        "ring_media_active": True,
                        "clients": 1,
                        "max_clients": 2,
                        "ring_preview_sharing": True,
                    },
                }
            )
        ),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )
    calls: list[tuple[str, Any]] = []

    async def _ready(rtsp_url: str) -> None:
        calls.append(("ready", rtsp_url))

    async def _capture(rtsp_url: str, output: Path, **kwargs: Any) -> None:
        calls.append(("capture", rtsp_url, output, kwargs))

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_run_ffmpeg",
        _capture,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _noop_talkback,
    )

    asyncio.run(
        async_capture_doorbell_ring_call(
            hass,
            entry,
            output_path=str(target),
        )
    )

    assert ("ready", "rtsp://192.0.2.10:6554/doorbell-recorder") in calls


def _answered_ring(clients: int) -> dict[str, Any]:
    """An answered ring as the agent reports it: the previews stay, its preview flag is off."""
    return {
        "stream_path": "/doorbell-video",
        "audio_stream_path": "/doorbell",
        "recorder_stream_path": "/doorbell-recorder",
        "bridge": {
            "media_owner": "ring", "ring_call_active": True, "ring_media_active": True,
            "ring_answered": True, "ring_audio_active": True,
            "clients": clients, "max_clients": 3, "ring_preview_sharing": False,
        },
    }


@pytest.mark.parametrize(("clients", "own_answer", "include_audio", "recorded"), [
    (1, True, True, True),
    (2, True, True, True),
    (3, True, True, False),  # no client left
    (1, False, True, False),  # someone else's answered call
    (1, True, False, False),  # the picture path is not shared on an answered call
])
def test_capture_records_its_answered_call_beside_the_previews(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    clients: int, own_answer: bool, include_audio: bool, recorded: bool,
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi(_answered_ring(clients))),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )
    urls: list[str] = []

    async def _ready(rtsp_url: str) -> None:
        urls.append(rtsp_url)

    async def _capture(rtsp_url: str, output: Path, **kwargs: Any) -> None:
        urls.append(rtsp_url)

    module = "custom_components.bticino_c300x.ring_capture."
    monkeypatch.setattr(module + "_async_wait_rtsp_ready", _ready)
    monkeypatch.setattr(module + "_async_run_ffmpeg", _capture)
    monkeypatch.setattr(module + "_async_keep_talkback_alive_when_ready", _noop_talkback)
    run = async_capture_doorbell_ring_call(
        _FakeHass(tmp_path / "config"), entry, output_path=str(target),
        include_audio=include_audio, own_answer=own_answer,
    )
    if recorded:
        asyncio.run(run)
        # The sound path: the only one an answered call gives a further client.
        assert urls == ["rtsp://192.0.2.10:6554/doorbell"] * 2
    else:
        with pytest.raises(HomeAssistantError, match="ring capture busy"):
            asyncio.run(run)
        assert urls == []


@pytest.mark.parametrize(("clients", "sound", "talk_sessions", "refused"), [
    (0, True, 0, None), (1, True, 0, None), (2, True, 0, None),
    (3, True, 0, "rtsp_consumer_active"),
    (0, True, 1, "camera_session_active"), (1, True, 2, "camera_session_active"),
    (0, False, 0, None), (1, False, 0, "preview_client_blocks_answer"),
])
@pytest.mark.parametrize("entrance", [0, 1])
def test_answer_is_refused_before_the_call_is_touched(
    clients: int, sound: bool, talk_sessions: int, refused: str | None, entrance: int,
) -> None:
    """entrance: a preview of the ring's entrance, which the answer retires, takes no place of the call."""
    status = _answered_ring(clients + entrance)
    status["bridge"].update(
        ring_answered=False, ring_audio_active=False, ring_preview_sharing=True, ring_preview_clients=entrance,
    )
    if entrance and not sound and not talk_sessions:
        refused = "preview_client_blocks_answer"
    if refused is None:
        raise_if_ring_answer_blocked(status, sound=sound, talk_sessions=talk_sessions)
    else:
        with pytest.raises(HomeAssistantError, match=f"ring capture busy: {refused}$"):
            raise_if_ring_answer_blocked(status, sound=sound, talk_sessions=talk_sessions)


def test_video_only_capture_shares_ring_preview_without_talkback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi(
                {
                    "recorder_stream_path": "/doorbell-recorder",
                    "bridge": {
                        "media_owner": "ring",
                        "ring_call_active": True,
                        "ring_media_active": True,
                        "clients": 1,
                        "max_clients": 2,
                        "ring_preview_sharing": True,
                    },
                }
            )
        ),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )
    calls: list[tuple[str, Any]] = []

    async def _ready(rtsp_url: str) -> None:
        calls.append(("ready", rtsp_url))

    async def _capture(rtsp_url: str, output: Path, **kwargs: Any) -> None:
        calls.append(("capture", rtsp_url, output, kwargs))

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_run_ffmpeg",
        _capture,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _never_called_talkback,
    )

    asyncio.run(
        async_capture_doorbell_ring_call(
            hass,
            entry,
            output_path=str(target),
            include_audio=False,
        )
    )

    assert calls == [
        ("ready", "rtsp://192.0.2.10:6554/doorbell-recorder"),
        (
            "capture",
            "rtsp://192.0.2.10:6554/doorbell-recorder",
            target,
            {
                "work_dir": _capture_metadata_path(tmp_path / "config" / "media" / "c300x").resolve().parent,
                "duration_seconds": 5,
                "include_audio": False,
            },
        ),
    ]


def test_capture_ffmpeg_audio_uses_mp4_safe_normalized_aac(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []

    class _Process:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b'{"streams":[{"duration":"4"}]}', b""

    async def _create_subprocess_exec(*command: str, **_kwargs: Any) -> _Process:
        commands.append(list(command))
        if command[-1].endswith(".jpg"):
            Path(command[-1]).parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(Path(command[-1]).write_bytes, b"jpeg")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _create_subprocess_exec)

    asyncio.run(
        _async_run_ffmpeg(
            "rtsp://192.0.2.10:6554/doorbell",
            tmp_path / "clip.mp4",
            work_dir=tmp_path / "work",
            duration_seconds=4,
            include_audio=True,
        )
    )

    command = commands[0]
    audio_filter = command[command.index("-af") + 1]
    # The device audio is neither resampled to another rate nor spread over
    # two channels; only the codec changes, because MP4 needs AAC.
    assert audio_filter.startswith("aresample=async=1:first_pts=0")
    assert "48000" not in audio_filter
    assert "pan=" not in audio_filter
    assert "dynaudnorm=" not in audio_filter
    # The level comes from the agent; ffmpeg adds none.
    assert "alimiter" not in audio_filter
    assert "volume=" not in audio_filter
    mp4_audio = command[command.index("-af"):command.index("-movflags")]
    assert "-ac" not in mp4_audio and "-ar" not in mp4_audio
    assert mp4_audio[mp4_audio.index("-c:a") + 1] == "aac"
    assert mp4_audio[mp4_audio.index("-b:a") + 1] == "48k"
    assert str(tmp_path / "work" / "latest.raw.wav") in command
    assert not any("latest.processed.wav" in part for cmd in commands for part in cmd)
    assert len(commands) == 5
    assert commands[1][0] == "ffprobe"
    frame_commands = commands[2:]
    assert [cmd[-1] for cmd in frame_commands] == [
        str(tmp_path / "work" / "frame_01.jpg"),
        str(tmp_path / "work" / "frame_02.jpg"),
        str(tmp_path / "work" / "frame_03.jpg"),
    ]
    assert [cmd[cmd.index("-ss") + 1] for cmd in frame_commands] == [
        "1.000",
        "2.400",
        "3.800",
    ]


def test_capture_ffmpeg_audio_keeps_the_live_level(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []

    class _Process:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b'{"streams":[{"duration":"4"}]}', b""

    async def _create_subprocess_exec(*command: str, **_kwargs: Any) -> _Process:
        commands.append(list(command))
        if command[-1].endswith(".jpg"):
            Path(command[-1]).parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(Path(command[-1]).write_bytes, b"jpeg")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _create_subprocess_exec)

    asyncio.run(
        _async_run_ffmpeg(
            "rtsp://192.0.2.10:6554/doorbell",
            tmp_path / "clip.mp4",
            work_dir=tmp_path / "work",
            duration_seconds=4,
            include_audio=True,
        )
    )

    # The agent already applies door level and fine adjustment to the stream:
    # a second gain here would make recordings louder than the live audio.
    audio_filter = commands[0][commands[0].index("-af") + 1]
    assert audio_filter == "aresample=async=1:first_pts=0"


def test_capture_ffmpeg_video_only_disables_audio(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commands: list[list[str]] = []

    class _Process:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b'{"streams":[{"duration":"4"}]}', b""

    async def _create_subprocess_exec(*command: str, **_kwargs: Any) -> _Process:
        commands.append(list(command))
        if command[-1].endswith(".jpg"):
            Path(command[-1]).parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(Path(command[-1]).write_bytes, b"jpeg")
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _create_subprocess_exec)

    asyncio.run(
        _async_run_ffmpeg(
            "rtsp://192.0.2.10:6554/doorbell-video",
            tmp_path / "clip.mp4",
            work_dir=tmp_path / "work",
            duration_seconds=4,
            include_audio=False,
        )
    )

    assert "-an" in commands[0]
    input_options = commands[0][:commands[0].index("-i")]
    assert input_options.count("-fflags") == 1
    assert input_options[input_options.index("-fflags") + 1] == "+genpts"
    assert "nobuffer" not in input_options
    assert "low_delay" not in input_options
    assert input_options[input_options.index("-probesize") + 1] == "1048576"
    assert input_options[input_options.index("-analyzeduration") + 1] == "5000000"
    assert len(commands) == 5
    assert [cmd[-1] for cmd in commands[2:]] == [
        str(tmp_path / "work" / "frame_01.jpg"),
        str(tmp_path / "work" / "frame_02.jpg"),
        str(tmp_path / "work" / "frame_03.jpg"),
    ]


def test_capture_frame_offsets_handle_short_clips() -> None:
    assert _capture_frame_offsets(1) == (0.5, 0.65, 0.8)
    assert _capture_frame_offsets(2) == (1.0, 1.4, 1.8)


def test_ffmpeg_command_reports_missing_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _create_subprocess_exec(*_args: str, **_kwargs: Any) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _create_subprocess_exec)

    with pytest.raises(HomeAssistantError, match="ffmpeg is not installed"):
        asyncio.run(
            _async_run_ffmpeg_command(
                ["ffmpeg"],
                command_timeout=1,
                error_prefix="C300X capture failed",
            )
        )


def test_ffmpeg_command_reports_stderr_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Process:
        returncode = 1

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b"bad codec"

    async def _create_subprocess_exec(*_args: str, **_kwargs: Any) -> _Process:
        return _Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _create_subprocess_exec)

    with pytest.raises(HomeAssistantError, match="C300X capture failed: bad codec"):
        asyncio.run(
            _async_run_ffmpeg_command(
                ["ffmpeg"],
                command_timeout=1,
                error_prefix="C300X capture failed",
            )
        )


def test_ffmpeg_command_times_out_and_kills_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Process:
        def __init__(self) -> None:
            self.returncode = None
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            if not self.killed:
                await asyncio.sleep(60)
            return b"", b""

        def kill(self) -> None:
            self.killed = True

    process = _Process()

    async def _create_subprocess_exec(*_args: str, **_kwargs: Any) -> _Process:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _create_subprocess_exec)

    with pytest.raises(HomeAssistantError, match="C300X capture failed: timed out"):
        asyncio.run(
            _async_run_ffmpeg_command(
                ["ffmpeg"],
                command_timeout=0.01,
                error_prefix="C300X capture failed",
            )
        )

    assert process.killed is True


def test_cancelled_ffmpeg_command_reaps_child(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run() -> None:
        original_create = asyncio.create_subprocess_exec
        entered = asyncio.Event()
        children = []

        async def create(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
            process = await original_create(*args, **kwargs)
            children.append(process)
            entered.set()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
        capture = asyncio.create_task(_async_run_ffmpeg_command(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            command_timeout=65, error_prefix="synthetic capture",
        ))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            capture.cancel()
            with pytest.raises(asyncio.CancelledError):
                await capture
            assert children[0].returncode is not None
        finally:
            capture.cancel()
            await asyncio.gather(capture, return_exceptions=True)
            for child in children:
                if child.returncode is None:
                    child.kill()
                await child.communicate()

    asyncio.run(run())


def test_cancelled_ffmpeg_command_reaps_already_exited_child(monkeypatch) -> None:
    class Process:
        calls = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            self.calls += 1
            if self.calls == 1:
                raise asyncio.CancelledError
            return b"", b""

        def kill(self) -> None:
            raise ProcessLookupError

    process = Process()

    async def create(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_async_run_ffmpeg_command(
            ["ffmpeg"], command_timeout=10, error_prefix="capture",
        ))
    assert process.calls == 2


def test_announcement_speex_encoder_accepts_runtime_codec_alias() -> None:
    calls: list[str] = []

    class _CodecContext:
        @staticmethod
        def create(codec_name: str, _mode: str) -> object:
            calls.append(codec_name)
            if codec_name == "speex":
                return object()
            raise RuntimeError("missing")

    class _AvModule:
        CodecContext = _CodecContext

    assert _create_speex_encoder(_AvModule()) is not None
    assert calls == ["speex"]


def test_capture_plays_announcement_in_parallel(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[str, Any]] = []
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    announcement = tmp_path / "config" / "media" / "c300x" / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ready(rtsp_url: str) -> None:
        calls.append(("ready", rtsp_url))

    async def _ffmpeg(
        rtsp_url: str,
        output: Path,
        *,
        work_dir: Path | None,
        duration_seconds: int,
        include_audio: bool,
    ) -> None:
        calls.append(
            (
                "ffmpeg",
                (
                    rtsp_url,
                    output,
                    work_dir,
                    duration_seconds,
                    include_audio,
                ),
            )
        )

    async def _talkback(
        _entry: Any,
        host: str,
        source: Path | None,
        _stop_event: Any,
        *,
        codec_pcmu: bool = False,
    ) -> None:
        calls.append(("talkback", (host, source, codec_pcmu)))

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_run_ffmpeg",
        _ffmpeg,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _talkback,
    )

    asyncio.run(
        async_capture_doorbell_ring_call(
            hass,
            entry,
            output_path=str(target),
            duration_seconds=4,
            include_audio=True,
            announcement_path=str(announcement),
        )
    )

    assert ("talkback", ("192.0.2.10", announcement, False)) in calls


def test_capture_reports_announcement_that_ignores_stop_signal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    events: list[str] = []
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    announcement = tmp_path / "config" / "media" / "c300x" / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ready(_rtsp_url: str) -> None:
        return None

    async def _ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.sleep(0)
        events.append("capture_done")

    async def _talkback(*_args: Any, **_kwargs: Any) -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            events.append("talkback_cancelled")
            raise

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_wait_rtsp_ready",
        _ready,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_run_ffmpeg",
        _ffmpeg,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _talkback,
    )

    with pytest.raises(HomeAssistantError, match="announcement did not finish"):
        asyncio.run(
            async_capture_doorbell_ring_call(
                hass,
                entry,
                output_path=str(target),
                duration_seconds=1,
                announcement_path=str(announcement),
            )
        )

    assert events == ["capture_done", "talkback_cancelled"]


def _entry_with_codec(codec: str | None) -> Any:
    return types.SimpleNamespace(
        runtime_data=types.SimpleNamespace(
            event_state=types.SimpleNamespace(audio_codec=codec)
        )
    )


def test_cached_talkback_codec_survives_missing_runtime_state() -> None:
    assert cached_audio_codec(types.SimpleNamespace(runtime_data=object())) is None
    assert cached_audio_codec(object()) is None
    assert cached_audio_codec(_entry_with_codec("pcmu")) == "pcmu"
    assert cached_audio_codec(_entry_with_codec(None)) is None


def test_talkback_codec_is_pcmu_reads_native_status_before_cache() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi({"bridge": {"device_audio_codec": "pcmu"}}),
            event_state=types.SimpleNamespace(audio_codec=None),
        ),
        data={},
    )

    assert (
        asyncio.run(
            _async_talkback_codec_is_pcmu(
                entry,
                {"bridge": {"device_audio_codec": "pcmu"}},
            )
        )
        is True
    )
    assert entry.runtime_data.event_state.audio_codec == "pcmu"


def test_talkback_codec_is_pcmu_reuses_legacy_talkback_codec() -> None:
    api = _FakeApi(
        {"bridge": {"talkback_codec": "speex/8000"}},
        audio_codec_status=RuntimeError("maintenance denied"),
    )
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            api,
            event_state=types.SimpleNamespace(audio_codec=None),
        ),
        data={},
    )

    assert (
        asyncio.run(
            _async_talkback_codec_is_pcmu(
                entry,
                {"bridge": {"talkback_codec": "speex/8000"}},
            )
        )
        is False
    )
    assert api.audio_codec_status_calls == 0
    assert entry.runtime_data.event_state.audio_codec == "speex"


def test_talkback_codec_is_pcmu_refreshes_unknown_cache() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi(
                {"bridge": {"device_audio_codec": "unknown"}},
                audio_codec_status={"running_state": "pcmu"},
            ),
            event_state=types.SimpleNamespace(audio_codec=None),
        ),
        data={},
    )

    assert asyncio.run(_async_talkback_codec_is_pcmu(entry, {})) is True
    assert entry.runtime_data.event_state.audio_codec == "pcmu"


def test_talkback_codec_is_pcmu_rejects_unresolved_codec() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            _FakeApi(
                {"bridge": {"device_audio_codec": "unknown"}},
                audio_codec_status=RuntimeError("maintenance denied"),
            ),
            event_state=types.SimpleNamespace(audio_codec=None),
        ),
        data={},
    )

    with pytest.raises(HomeAssistantError, match="talkback codec is unknown"):
        asyncio.run(_async_talkback_codec_is_pcmu(entry, {}))


def test_a_symlinked_capture_outside_the_allowed_roots_is_skipped_not_fatal(tmp_path: Path) -> None:
    """A link in the capture directory must not break the listing or the player.

    The target is refused by the path check. That used to raise out of the
    media path lookup, which ended the HTTP view in an error and skipped the
    other directories, and the listing offered the link as a playable item.
    """

    hass = _FakeHass(tmp_path / "config")
    local_dir = tmp_path / "config" / "media" / "c300x"
    local_dir.mkdir(parents=True)
    good = local_dir / "doorbell_20260719_100000.mp4"
    good.write_bytes(b"clip")
    outside = tmp_path / "elsewhere" / "secret.mp4"
    outside.parent.mkdir()
    outside.write_bytes(b"not a capture")
    evil = local_dir / "doorbell_20260719_100001.mp4"
    evil.symlink_to(outside)

    assert [item["id"] for item in ring_capture_media_items(hass)] == [good.name]
    assert ring_capture_media_path(hass, evil.name) is None
    assert ring_capture_media_path(hass, good.name) == good


def _capture_fakes(monkeypatch: pytest.MonkeyPatch, ffmpeg) -> None:
    async def _ready(_rtsp_url: str) -> None:
        return None

    async def _talkback(*_args: Any, **_kwargs: Any) -> None:
        return None

    for name, value in (
        ("_async_wait_rtsp_ready", _ready),
        ("_async_run_ffmpeg", ffmpeg),
        ("_async_keep_talkback_alive_when_ready", _talkback),
    ):
        monkeypatch.setattr(f"custom_components.bticino_c300x.ring_capture.{name}", value)


def _capture_workspaces(tmp_path: Path) -> list[Path]:
    return [
        child
        for captures in tmp_path.rglob("captures")
        for child in captures.iterdir()
        if child.is_dir()
    ]


def test_a_failed_capture_removes_its_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A failed run used to leave its directory until the one hour expiry.

    With a retrying automation 64 of them fill the limit, and every later
    capture is then refused until the oldest expires.
    """

    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _failing_ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        raise HomeAssistantError("ffmpeg failed")

    _capture_fakes(monkeypatch, _failing_ffmpeg)

    for _ in range(3):
        with pytest.raises(HomeAssistantError, match="ffmpeg failed"):
            asyncio.run(async_capture_doorbell_ring_call(hass, entry, output_path=str(target)))

    assert _capture_workspaces(tmp_path) == []


def test_a_failed_capture_leaves_no_partial_clip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    def _write_partial(path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"partial")

    async def _half_written_ffmpeg(_url: Any, path: Path, **_kwargs: Any) -> None:
        await asyncio.to_thread(_write_partial, path)
        raise HomeAssistantError("ffmpeg failed")

    _capture_fakes(monkeypatch, _half_written_ffmpeg)

    with pytest.raises(HomeAssistantError, match="ffmpeg failed"):
        asyncio.run(async_capture_doorbell_ring_call(hass, entry, output_path=str(target)))

    assert not target.exists()


def test_a_failed_capture_keeps_the_previous_clip_it_never_touched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A fixed output path serves the latest clip: a run that fails before
    FFmpeg opens it must not take the earlier recording with it."""

    target = tmp_path / "config" / "media" / "c300x" / "latest.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"previous clip")
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _failing_ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        raise HomeAssistantError("C300X capture failed: input unreachable")

    _capture_fakes(monkeypatch, _failing_ffmpeg)

    with pytest.raises(HomeAssistantError, match="input unreachable"):
        asyncio.run(async_capture_doorbell_ring_call(hass, entry, output_path=str(target)))

    assert target.read_bytes() == b"previous clip"
    assert _capture_workspaces(tmp_path) == []


def test_a_capture_cancelled_before_it_starts_leaves_no_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The signature of the output is read in a thread; a cancellation (the
    ring guard, an unload) during that hop must not orphan the workspace."""

    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        return None

    _capture_fakes(monkeypatch, _ffmpeg)
    started = threading.Event()
    release = threading.Event()

    def _slow_signature(_path: Path) -> None:
        started.set()
        release.wait(5)

    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._output_signature", _slow_signature
    )

    async def _run() -> None:
        task = asyncio.create_task(
            async_capture_doorbell_ring_call(hass, entry, output_path=str(target))
        )
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        release.set()

    asyncio.run(_run())

    assert _capture_workspaces(tmp_path) == []


def _talkback_failure_entry(tmp_path: Path) -> tuple[Any, Any, Path]:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    return (
        _FakeHass(tmp_path / "config"),
        _FakeEntry(
            runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
            data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
        ),
        target,
    )


def test_a_talkback_failure_does_not_fail_a_finished_recording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    hass, entry, target = _talkback_failure_entry(tmp_path)

    async def _ffmpeg(_url: Any, path: Path, **_kwargs: Any) -> None:
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, b"clip")

    async def _failing_talkback(*_args: Any, **_kwargs: Any) -> None:
        raise HomeAssistantError("C300X talkback was not ready for announcement playback")

    _capture_fakes(monkeypatch, _ffmpeg)
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _failing_talkback,
    )

    metadata = asyncio.run(
        async_capture_doorbell_ring_call(hass, entry, output_path=str(target), include_audio=True)
    )

    assert metadata["output_path"] == str(target)
    assert target.read_bytes() == b"clip"
    assert "talkback keepalive ended with an error" in caplog.text


def test_an_announcement_failure_still_fails_the_capture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hass, entry, target = _talkback_failure_entry(tmp_path)
    announcement = target.parent / "announce.wav"
    announcement.parent.mkdir(parents=True)
    announcement.write_bytes(b"fake")

    async def _ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _failing_talkback(*_args: Any, **_kwargs: Any) -> None:
        raise HomeAssistantError("C300X announcement playback failed")

    _capture_fakes(monkeypatch, _ffmpeg)
    monkeypatch.setattr(
        "custom_components.bticino_c300x.ring_capture._async_keep_talkback_alive_when_ready",
        _failing_talkback,
    )

    with pytest.raises(HomeAssistantError, match="announcement playback failed"):
        asyncio.run(
            async_capture_doorbell_ring_call(
                hass, entry, output_path=str(target), include_audio=True,
                announcement_path=str(announcement),
            )
        )


@pytest.mark.parametrize("replaced", [False, True])
def test_targeted_recording_preserves_only_the_confirmed_press(monkeypatch, tmp_path, replaced):
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    api = _FakeApi({"audio_stream_path": "/doorbell"})
    runtime = _FakeRuntimeData(api)
    # The ring as Home Assistant saw it start; nothing switched the display.
    runtime.calls = C300XCallRegistry()  # type: ignore[attr-defined]
    runtime.calls.apply_event("doorbell_pressed", {
        "call_id": "00000001-1", "press_seq": 2, "unit": "20", "attribution": "caller_frame",
    })
    runtime.calls.open_evidence("00000001-1")
    entry = _FakeEntry(runtime, {CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554})
    press = 2

    async def calls():
        current = types.SimpleNamespace(
            call_id="00000001-1", unit="20", kind="ring", state="answered",
            attribution="caller_frame", press_seq=press, display_other=False,
        )
        return types.SimpleNamespace(current_call_id=current.call_id, calls=(current,))

    async def ffmpeg(*_args, **_kwargs):
        nonlocal press
        target.write_bytes(b"clip")
        if replaced:
            press += 1

    monkeypatch.setattr(api, "async_calls", calls, raising=False)
    _capture_fakes(monkeypatch, ffmpeg)
    args = {"output_path": str(target), "binding": RingCaptureBinding("00000001-1", "20", 2)}
    if replaced:
        with pytest.raises(HomeAssistantError):
            asyncio.run(async_capture_doorbell_ring_call(hass, entry, **args))
        assert not target.exists()
        assert _capture_workspaces(tmp_path) == []
    else:
        metadata = asyncio.run(async_capture_doorbell_ring_call(hass, entry, **args))
        assert (metadata["call_id"], metadata["unit_id"], metadata["press_seq"]) == ("00000001-1", "20", 2)


def test_a_finished_capture_keeps_its_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "config" / "media" / "c300x" / "clip.mp4"
    hass = _FakeHass(tmp_path / "config")
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(_FakeApi({"audio_stream_path": "/doorbell"})),
        data={CONF_AGENT_HOST: "192.0.2.10", CONF_VIDEO_PORT: 6554},
    )

    async def _ffmpeg(*_args: Any, **_kwargs: Any) -> None:
        return None

    _capture_fakes(monkeypatch, _ffmpeg)

    metadata = asyncio.run(async_capture_doorbell_ring_call(hass, entry, output_path=str(target)))

    workspaces = _capture_workspaces(tmp_path)
    assert [path.name for path in workspaces] == [metadata["capture_id"]]


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_capture_resolves_its_paths_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, bool] = {}

    def output_path(_hass: Any, _output_path: str | None) -> Path:
        seen["output"] = _on_event_loop()
        return tmp_path / "clip.mp4"

    def work_dir(_hass: Any, _wav_output_dir: str | None = None) -> Path:
        seen["work_dir"] = _on_event_loop()
        raise RuntimeError("stop after the path checks")

    monkeypatch.setattr(ring_capture_module, "_capture_output_path", output_path)
    monkeypatch.setattr(ring_capture_module, "_capture_work_dir", work_dir)
    entry = types.SimpleNamespace(runtime_data=types.SimpleNamespace())

    with pytest.raises(RuntimeError, match="stop after the path checks"):
        asyncio.run(async_capture_doorbell_ring_call(types.SimpleNamespace(), entry))
    assert seen == {"output": False, "work_dir": False}


@pytest.mark.parametrize(("clients", "sound", "refused"), [
    (0, True, None), (0, False, None), (1, True, "call_answered"), (1, False, "call_answered"),
])
def test_call_answered_by_someone_else_is_not_the_captures(clients: int, sound: bool, refused: str | None) -> None:
    status = _answered_ring(clients)
    if refused is None:
        raise_if_ring_answer_blocked(status, sound=sound, talk_sessions=0)
    else:
        with pytest.raises(HomeAssistantError, match=f"ring capture busy: {refused}$"):
            raise_if_ring_answer_blocked(status, sound=sound, talk_sessions=0)

"""HA-side C300X ring-call capture helpers."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import shutil
import threading
import time
import unicodedata
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

from homeassistant.exceptions import HomeAssistantError

from .call_sync import entry_call_registry
from .camera_media.capture_binding import RingCaptureBinding
from .camera_media.rtsp_policy import (
    RtspConsumer,
    RtspSessionOwner,
    decide_rtsp_admission,
    rtsp_resource_snapshot_from_status,
)
from .camera_media.rtsp_probe import async_probe_rtsp_url
from .camera_media.rtsp_url import (
    agent_host_for_socket as _agent_host_for_socket_value,
)
from .camera_media.rtsp_url import (
    agent_host_for_url as _agent_host_for_url_value,
)
from .camera_media.rtsp_url import (
    normalize_rtsp_path as _normalize_rtsp_path_value,
)
from .camera_media.state_machine import (
    MediaState,
    derive_media_state,
    media_state_input_from_video_status,
    status_reports_agent_idle,
)
from .capture_artifacts import (
    prepare_capture_directory,
    publish_capture_aliases,
    reserve_capture_output,
)
from .const import (
    CONF_AGENT_HOST,
    CONF_VIDEO_PORT,
    CONF_VIDEO_STREAM_PATH,
    DEFAULT_VIDEO_PORT,
    DEFAULT_VIDEO_STREAM_PATH,
    DOMAIN,
)
from .entry_config import entry_config_value
from .error_text import compact_error_text
from .json_io import async_write_json_file
from .ring_talkback import (
    async_keep_talkback_alive_when_ready as _async_keep_talkback_alive_when_ready,
)
from .value_parsing import optional_mapping

_LOGGER = logging.getLogger(__name__)
_RTSP_READY_TIMEOUT_SECONDS = 5.0
_CAPTURE_WORK_DIR = Path("/config/c300x")
RING_CAPTURE_PLAYBACK_MIME_TYPE = "video/mp4"
_CAPTURE_FRAME_COUNT = 3
_CAPTURE_FRAME_START_SECONDS = 1.0
_CAPTURE_FRAME_END_MARGIN_SECONDS = 0.2
_CAPTURE_PROBE_BYTES = 1024 * 1024
_CAPTURE_PROBE_MICROSECONDS = 5_000_000
DEFAULT_RING_CAPTURE_METADATA_GLOB = "/config/c300x/*.capture.json"


async def async_capture_doorbell_ring_call(
    hass: Any,
    entry: Any,
    *,
    output_path: str | None = None,
    wav_output_dir: str | None = None,
    duration_seconds: int = 5,
    include_audio: bool = True,
    announcement_path: str | None = None,
    capture_mode: str = "ring",
    binding: RingCaptureBinding | None = None,
    after_recording: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Record a short C300X doorbell RTSP clip on Home Assistant.

    ``after_recording`` runs once the clip is recorded and its call read,
    before the clip's unit is proven: the ring's owner hangs up there, so a
    slow agent read does not keep the station's call open.
    """

    duration = _validate_duration(duration_seconds)
    # Path.resolve() reads the filesystem: never on the event loop.
    target = await asyncio.to_thread(_capture_output_path, hass, output_path)
    with reserve_capture_output(target):
        return await _async_capture_to_output(
            hass, entry, target, wav_output_dir=wav_output_dir, duration=duration,
            include_audio=include_audio, announcement_path=announcement_path,
            capture_mode=capture_mode, binding=binding, after_recording=after_recording,
        )


async def _async_capture_to_output(
    hass: Any, entry: Any, target: Path, *, wav_output_dir: str | None,
    duration: int, include_audio: bool, announcement_path: str | None,
    capture_mode: str = "ring", binding: RingCaptureBinding | None = None,
    after_recording: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    if capture_mode not in {"ring", "on_demand"}:
        raise ValueError("Invalid C300X capture mode")
    on_demand = capture_mode == "on_demand"
    if on_demand and announcement_path is not None:
        raise HomeAssistantError("C300X announcements require ring capture mode")
    runtime = entry.runtime_data
    root = await asyncio.to_thread(_capture_work_dir, hass, wav_output_dir)
    announcement = await _async_announcement_input_path(hass, announcement_path)
    if on_demand:
        ensure_on_demand_capture_runtime(entry, runtime)
    status = await runtime.api.async_doorbell_video_status()
    if on_demand:
        ensure_on_demand_capture_runtime(entry, runtime)
        raise_if_on_demand_capture_blocked(entry, status)
    else:
        raise_if_ring_capture_blocked(status)
    rtsp_url = _rtsp_url_from_status(
        entry, status, include_audio=include_audio, capture_mode=capture_mode
    )

    await _async_wait_rtsp_ready(rtsp_url)
    await _async_mkdir(hass, target.parent)
    # FFmpeg opens the clip only once its input works, so a run that fails
    # earlier must leave the previous clip alone. What the file looked like
    # before tells the cleanup whether this run touched it. Taken before the
    # workspace exists, so a cancellation here leaves nothing behind.
    output_before = await asyncio.to_thread(_output_signature, target)
    codec_pcmu = (
        await _async_talkback_codec_is_pcmu(entry, status)
        if not on_demand and (include_audio or announcement is not None)
        else False
    )
    capture_id = uuid4().hex
    work_dir = await asyncio.to_thread(prepare_capture_directory, root, capture_id)
    bound_start = None
    if on_demand:
        # OPTIONS only checks the listener. Media begins with FFmpeg's PLAY;
        # recheck admission after readiness/filesystem awaits, before that PLAY.
        try:
            ensure_on_demand_capture_runtime(entry, runtime)
            status = await runtime.api.async_doorbell_video_status()
            ensure_on_demand_capture_runtime(entry, runtime)
            raise_if_on_demand_capture_blocked(entry, status)
        except BaseException:
            await asyncio.to_thread(shutil.rmtree, work_dir, True)
            raise
    elif binding is not None:
        try:
            bound_start = await binding.confirm(entry, runtime)
        except BaseException:
            await asyncio.to_thread(shutil.rmtree, work_dir, True)
            raise
    # The run directory stays only once its results are published; a run that
    # fails or is cancelled before that would otherwise sit until it expires and
    # count against the limit of workspaces.
    published = False
    captured_at = datetime.now(UTC).timestamp()
    # The ring this clip records: an unlock after its analysis opens only
    # the unit that rang, and only while the agent keeps that call.
    registry = entry_call_registry(entry)
    current = registry.current_call if registry is not None and not on_demand else None
    # An on-demand view can be the current call; it is no ring.
    call_id = current.call_id if current is not None and current.kind == "ring" else None
    capture_task = asyncio.create_task(
        _async_run_ffmpeg(
            rtsp_url,
            target,
            work_dir=work_dir,
            duration_seconds=duration,
            include_audio=include_audio,
        )
    )
    talkback_stop = threading.Event()
    talkback_task: asyncio.Task[None] | None = None
    if not on_demand and (include_audio or announcement is not None):
        talkback_task = asyncio.create_task(
            _async_keep_talkback_alive_when_ready(
                entry,
                _agent_host(entry),
                announcement,
                talkback_stop,
                codec_pcmu=codec_pcmu,
            )
        )
    try:
        await capture_task
        if talkback_task is not None:
            talkback_stop.set()
            try:
                if talkback_task.done():
                    await talkback_task
                else:
                    try:
                        await asyncio.wait_for(talkback_task, timeout=2.0)
                    except TimeoutError as err:
                        if announcement is not None:
                            raise HomeAssistantError(
                                "C300X announcement did not finish before capture ended"
                            ) from err
            except Exception as err:  # noqa: BLE001 - see below
                # The keepalive only holds the call's audio open for the
                # recording, which is complete. An announcement is what the
                # caller asked for, so its failure stays an error.
                if announcement is not None:
                    raise
                _LOGGER.warning("C300X talkback keepalive ended with an error: %s", err)
            if not talkback_task.done():
                talkback_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await talkback_task
        metadata = _capture_metadata_payload(
            capture_id=capture_id,
            target=target,
            work_dir=work_dir,
            rtsp_url=rtsp_url,
            status=status,
            duration_seconds=duration,
            include_audio=include_audio,
            announcement_used=announcement is not None,
            capture_mode=capture_mode,
        )
        metadata["entry_id"] = entry.entry_id
        metadata["captured_at"] = captured_at
        # The ring this clip recorded, for automations. Its unit, named by the
        # caller frame of the recorded press, also lists the clip in that
        # unit's history; no unit when the station did not name one.
        call = registry.call(call_id) if registry is not None else None
        press_seq = current.press_seq if current is not None else None
        bound = (call is not None and current is not None and press_seq is not None
                 and call.press_seq == press_seq and call.attribution == "caller_frame"
                 and (current.attribution != "caller_frame" or current.unit == call.unit))
        metadata["call_id"] = call_id if bound else None
        metadata["unit_id"] = call.unit if bound and call is not None else None
        metadata["press_seq"] = press_seq if bound else None
        bound_end = None
        if binding is not None:
            bound_end = await binding.confirm(entry, runtime)
            unit = bound_end.unit if bound_end.attribution == "caller_frame" else None
            if bound_start is not None and bound_start.attribution == "caller_frame" and bound_start.unit != unit:
                unit = None
            metadata.update(call_id=binding.call_id, unit_id=unit, press_seq=binding.press_seq)
        if after_recording is not None:
            await after_recording()
        await _async_prove_clip_unit(entry, registry, metadata, bound_end)
        await async_write_json_file(hass, _capture_metadata_path(work_dir), metadata)
        published = True
        await asyncio.to_thread(publish_capture_aliases, root, work_dir)
    finally:
        talkback_stop.set()
        if talkback_task is not None and not talkback_task.done():
            talkback_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await talkback_task
        elif talkback_task is not None and not talkback_task.cancelled():
            # Marks a failure of the task as seen, so that it is not reported
            # as "never retrieved" when the capture failed first.
            talkback_task.exception()
        if not published:
            await asyncio.to_thread(shutil.rmtree, work_dir, True)
            # FFmpeg writes the clip in place, so a failed run that got as far
            # as opening it leaves a partial or empty file that a player or
            # automation would pick up. A clip this run never touched stays.
            if await asyncio.to_thread(_output_signature, target) != output_before:
                await asyncio.to_thread(_unlink_quietly, target)
    return metadata


async def _async_prove_clip_unit(entry: Any, registry: Any, metadata: dict[str, Any], agent_call: Any) -> None:
    """Keep the clip's unit only as far as the ring's record proves it and the agent confirms it.

    Decided now that the clip is complete: a view frame since the ring began
    that showed something else drops the unit, and names why. The agent,
    which sees every frame (see agent_display), must say the same; its call
    as read right after the clip (``agent_call``, the binding's), else read
    now. A read that fails, or a call it no longer lists, keeps no unit.
    """

    from .agent_display import DISPLAY_SWITCHED, async_display_doubt, display_doubt
    from .call_evidence import proven_unit

    unit, call_id = metadata.get("unit_id"), metadata.get("call_id")
    if unit is None or registry is None or not isinstance(call_id, str):
        metadata["unit_id"] = None
        return
    proof = proven_unit(
        registry.call(call_id), registry.call_evidence(call_id), press_seq=metadata.get("press_seq"),
        read_at=None, decided_at=time.monotonic(),
    )
    if proof.unit != unit:
        metadata["unit_id"] = None
        if proof.switched:
            # The station showed another unit or a camera meanwhile, or the
            # record of what it showed is incomplete.
            metadata.update(unit_withheld="unit_unproven", unit_unproven_reason=DISPLAY_SWITCHED)
        return
    press_seq = metadata.get("press_seq")
    doubt = (display_doubt(agent_call, unit, press_seq) if agent_call is not None
             else await async_display_doubt(entry, call_id, unit, press_seq))
    if doubt is not None:
        # The agent saw another frame, or cannot say.
        metadata.update(unit_id=None, unit_withheld="unit_unproven", unit_unproven_reason=doubt)


def _output_signature(path: Path) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_ino, info.st_size, info.st_mtime_ns)


def _unlink_quietly(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _normalized_audio_codec(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    codec = value.strip().lower()
    if codec in {"pcmu", "speex"}:
        return codec
    if codec.startswith("pcmu/"):
        return "pcmu"
    if codec.startswith("speex/"):
        return "speex"
    return None


def _record_talkback_codec(entry: Any, codec: str) -> None:
    try:
        entry.runtime_data.event_state.audio_codec = codec
    except Exception:  # noqa: BLE001
        return


def _status_talkback_codec(status: Mapping[str, Any]) -> str | None:
    bridge = optional_mapping(status.get("bridge"))
    for value in (
        bridge.get("device_audio_codec"),
        status.get("device_audio_codec"),
        bridge.get("running_audio_codec"),
        status.get("running_audio_codec"),
        bridge.get("talkback_codec"),
        status.get("talkback_codec"),
    ):
        codec = _normalized_audio_codec(value)
        if codec is not None:
            return codec
    return None


def _cached_talkback_codec(entry: Any) -> str | None:
    try:
        return _normalized_audio_codec(entry.runtime_data.event_state.audio_codec)
    except Exception:  # noqa: BLE001
        return None


async def _async_talkback_codec_is_pcmu(
    entry: Any,
    status: Mapping[str, Any],
) -> bool:
    codec = _status_talkback_codec(status) or _cached_talkback_codec(entry)
    if codec is None:
        api = getattr(getattr(entry, "runtime_data", None), "api", None)
        status_fn = getattr(api, "async_audio_codec_status", None)
        if not callable(status_fn):
            raise HomeAssistantError("C300X talkback codec is unknown")
        try:
            refreshed = await status_fn()
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(
                f"C300X talkback codec is unknown: {compact_error_text(err)}"
            ) from err
        if isinstance(refreshed, Mapping):
            codec = _normalized_audio_codec(
                refreshed.get("running_state", refreshed.get("state"))
            )
    if codec is None:
        raise HomeAssistantError("C300X talkback codec is unknown")
    _record_talkback_codec(entry, codec)
    return codec == "pcmu"


def _capture_metadata_path(work_dir: Path) -> Path:
    """Return the local metadata path for one C300X ring capture."""

    return work_dir / "latest.capture.json"


def _capture_raw_audio_path(work_dir: Path) -> Path:
    return work_dir / "latest.raw.wav"


def _capture_frame_path(work_dir: Path, index: int) -> Path:
    return work_dir / f"frame_{index:02d}.jpg"


def _capture_metadata_payload(
    *,
    capture_id: str,
    target: Path,
    work_dir: Path,
    rtsp_url: str,
    status: Mapping[str, Any],
    duration_seconds: int,
    include_audio: bool,
    announcement_used: bool,
    capture_mode: str = "ring",
) -> dict[str, Any]:
    bridge_status = optional_mapping(status.get("bridge"))
    payload: dict[str, Any] = {
        "capture_id": capture_id,
        "created_at": datetime.now(UTC).isoformat(),
        "kind": "doorbell_ring_capture",
        "capture_mode": capture_mode,
        "output_path": str(target),
        "metadata_path": str(_capture_metadata_path(work_dir)),
        "duration_seconds": duration_seconds,
        "include_audio": include_audio,
        "announcement_used": announcement_used,
        "rtsp_path": urlsplit(rtsp_url).path,
        "video_owner": status.get("video_owner") or bridge_status.get("media_owner"),
        "media_state": status.get("media_state"),
        "ring_call_active": bool(
            status.get("ring_call_active") or bridge_status.get("ring_call_active")
        ),
        "ring_media_active": bool(
            status.get("ring_media_active") or bridge_status.get("ring_media_active")
        ),
        "frames": [
            str(_capture_frame_path(work_dir, index))
            for index in range(1, _CAPTURE_FRAME_COUNT + 1)
        ],
    }
    if include_audio:
        payload["raw_wav_path"] = str(_capture_raw_audio_path(work_dir))
    return payload


def raise_if_ring_capture_blocked(status: Mapping[str, Any]) -> None:
    """Reject capture when factual media state or RTSP policy blocks it."""

    media_decision = derive_media_state(media_state_input_from_video_status(status))
    decision = decide_rtsp_admission(
        RtspConsumer.CAPTURE,
        rtsp_resource_snapshot_from_status(status),
    )
    if decision.allowed and not media_decision.capture_blocked:
        return
    reason = (
        f"media_state_{media_decision.state.value}"
        if media_decision.capture_blocked
        else decision.reason
    )
    raise HomeAssistantError(f"C300X ring capture busy: {reason}")


def raise_if_ring_answer_would_block_capture(status: Mapping[str, Any]) -> None:
    """Reject a capture that has to answer the ring while a client watches it.

    A capture may share an unanswered ring preview. Once the call is answered
    it may not share the stream with another client, so the check after the
    answer would fail: the visitor would be answered and hung up on, with no
    clip. Say no before the call is touched.
    """

    snapshot = rtsp_resource_snapshot_from_status(status)
    if max(snapshot.rtsp_clients or 0, snapshot.local_sessions) > 0:
        raise HomeAssistantError("C300X ring capture busy: preview_client_blocks_answer")


def ensure_on_demand_capture_runtime(entry: Any, runtime: Any) -> None:
    """Reject continuation after unload or replacement of our reservation."""

    if (
        entry.runtime_data is not runtime
        or not runtime.resources.on_demand_capture_active
        or runtime.resources.on_demand_capture_task is not asyncio.current_task()
    ):
        raise HomeAssistantError("C300X on-demand capture was cancelled or the integration reloaded")


def raise_if_on_demand_capture_blocked(entry: Any, status: Mapping[str, Any]) -> None:
    """Require positively idle native media and no local session or offer."""

    resources = getattr(entry.runtime_data, "resources", None)
    session_count = getattr(resources, "media_session_count", None)
    local_sessions = session_count() if callable(session_count) else 0
    snapshot = rtsp_resource_snapshot_from_status(status, local_sessions=local_sessions)
    state = derive_media_state(
        media_state_input_from_video_status(status, local_sessions=local_sessions)
    )
    if (
        snapshot.owner is RtspSessionOwner.IDLE
        and snapshot.rtsp_clients == 0
        and not local_sessions
        and not any(getattr(resources, "media_stop_counts", {}).values())
        and status_reports_agent_idle(status)
        and state.state is MediaState.IDLE
        and decide_rtsp_admission(RtspConsumer.CAPTURE, snapshot).allowed
    ):
        return
    raise HomeAssistantError("C300X on-demand capture requires idle media with no other clients")


def _validate_duration(value: Any) -> int:
    try:
        duration = int(value)
    except (TypeError, ValueError) as err:
        raise HomeAssistantError("Invalid C300X capture duration") from err
    if duration < 1 or duration > 15:
        raise HomeAssistantError("C300X capture duration must be between 1 and 15 seconds")
    return duration


def _capture_output_path(hass: Any, output_path: str | None) -> Path:
    target = (
        Path(output_path).expanduser()
        if output_path
        else _default_capture_output_dir(hass)
        / f"doorbell_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex}.mp4"
    )
    resolved = _safe_c300x_path(hass, target, "capture output")
    if resolved.suffix.lower() != ".mp4":
        raise HomeAssistantError("C300X capture output must be an MP4 file")
    return resolved


def ring_capture_media_url(file_name: str) -> str:
    """Return the authenticated Home Assistant URL for a ring-capture MP4."""

    from urllib.parse import quote

    return f"/api/{DOMAIN}/ring-captures/{quote(file_name, safe='')}"


def ring_capture_media_items(hass: Any) -> list[dict[str, Any]]:
    """Return local ring-capture MP4s sorted newest first."""

    items_by_name: dict[str, dict[str, Any]] = {}
    for directory in _capture_media_dirs(hass):
        safe_dir = _safe_c300x_path(hass, directory, "ring capture media directory")
        if not safe_dir.is_dir():
            continue
        for candidate in safe_dir.glob("*.mp4"):
            # A link that leads out of the allowed roots is not a capture.
            try:
                path = _safe_c300x_path(hass, candidate, "ring capture media file")
            except HomeAssistantError:
                continue
            if not path.is_file():
                continue
            file_name = candidate.name
            if file_name in items_by_name:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            items_by_name[file_name] = {
                "id": file_name,
                "title": _ring_capture_title(file_name),
                "path": str(path),
                "modified_at": stat.st_mtime,
                "size": stat.st_size,
            }
    return sorted(
        items_by_name.values(),
        key=lambda item: (float(item["modified_at"]), str(item["id"])),
        reverse=True,
    )


def ring_capture_media_path(hass: Any, file_name: str) -> Path | None:
    """Return a safe local path for a listed ring-capture MP4."""

    try:
        safe_name = _ring_capture_file_name(file_name)
    except ValueError:
        return None
    for directory in _capture_media_dirs(hass):
        try:
            path = _safe_c300x_path(
                hass,
                directory / safe_name,
                "ring capture media file",
            )
        except HomeAssistantError:
            # Refused in this directory (a link out of the roots): try the next.
            continue
        if path.is_file():
            return path
    return None


def _default_capture_output_dir(hass: Any) -> Path:
    return _capture_media_dirs(hass)[0]


def _capture_media_dirs(hass: Any) -> tuple[Path, ...]:
    config = getattr(hass, "config", None)
    roots: list[Path] = []
    media_dirs = getattr(config, "media_dirs", None)
    if isinstance(media_dirs, Mapping):
        local_media_dir = _media_dir_path(media_dirs.get("local"))
        if local_media_dir is not None:
            roots.append(local_media_dir / "c300x")
        for media_dir in media_dirs.values():
            media_path = _media_dir_path(media_dir)
            if media_path is not None:
                roots.append(media_path / "c300x")
    if config is not None and hasattr(config, "path"):
        roots.append(Path(config.path("media", "c300x")))
    roots.append(Path("/media/c300x"))
    return _dedupe_paths(roots)


def _media_dir_path(value: Any) -> Path | None:
    if isinstance(value, str) and value:
        return Path(value)
    return None


def _dedupe_paths(paths: list[Path]) -> tuple[Path, ...]:
    result: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return tuple(result)


def _ring_capture_file_name(file_name: str) -> str:
    candidate = file_name.strip()
    if (
        not candidate
        or Path(candidate).name != candidate
        or "/" in candidate
        or "\\" in candidate
        or any(unicodedata.category(char) == "Cc" for char in candidate)
        or Path(candidate).suffix.lower() != ".mp4"
    ):
        raise ValueError("invalid ring capture file name")
    return candidate


def _ring_capture_title(file_name: str) -> str:
    stem = Path(file_name).stem
    if not stem.startswith("doorbell_"):
        return file_name
    try:
        timestamp = datetime.strptime(stem.removeprefix("doorbell_")[:15], "%Y%m%d_%H%M%S")
    except ValueError:
        return file_name
    return f"Ring capture {timestamp:%Y-%m-%d %H:%M:%S}"


def _capture_work_dir(hass: Any, wav_output_dir: str | None = None) -> Path:
    if wav_output_dir:
        resolved = _safe_c300x_path(
            hass,
            Path(wav_output_dir).expanduser(),
            "capture WAV output directory",
        )
        if resolved.suffix:
            raise HomeAssistantError(
                "C300X capture WAV output must be a directory, not a file"
            )
        return resolved
    config = getattr(hass, "config", None)
    target = (
        Path(config.path("c300x"))
        if config is not None and hasattr(config, "path")
        else _CAPTURE_WORK_DIR
    )
    return _safe_c300x_path(hass, target, "capture work directory")


def _announcement_input_path(hass: Any, announcement_path: str | None) -> Path | None:
    if not announcement_path:
        return None
    source = _safe_c300x_path(
        hass,
        Path(announcement_path).expanduser(),
        "announcement input",
    )
    if not source.is_file():
        raise HomeAssistantError("C300X announcement file does not exist")
    return source


async def _async_announcement_input_path(
    hass: Any,
    announcement_path: str | None,
) -> Path | None:
    if hasattr(hass, "async_add_executor_job"):
        return cast(
            Path | None,
            await hass.async_add_executor_job(
                _announcement_input_path,
                hass,
                announcement_path,
            ),
        )
    return await asyncio.to_thread(_announcement_input_path, hass, announcement_path)


def _safe_c300x_path(hass: Any, target: Path, path_kind: str) -> Path:
    target = _normalize_ha_www_alias(hass, target)
    if not target.is_absolute():
        raise HomeAssistantError(f"C300X {path_kind} path must be absolute")
    try:
        resolved = target.resolve(strict=False)
    except (OSError, ValueError) as err:
        # ValueError: an embedded NUL byte.
        raise HomeAssistantError(f"Invalid C300X {path_kind} path") from err

    allowed_roots = [Path("/media/c300x"), Path("/config/c300x")]
    config = getattr(hass, "config", None)
    if config is not None and hasattr(config, "path"):
        allowed_roots.append(Path(config.path("c300x")))
        allowed_roots.append(Path(config.path("media", "c300x")))
        allowed_roots.append(Path(config.path("www", "c300x")))
        media_dirs = getattr(config, "media_dirs", None)
        if isinstance(media_dirs, Mapping):
            allowed_roots.extend(
                media_dir / "c300x"
                for media_dir in (
                    _media_dir_path(value) for value in media_dirs.values()
                )
                if media_dir is not None
            )
    else:
        allowed_roots.append(Path("/config/www/c300x"))
    allowed = [_resolve_root(root) for root in allowed_roots]
    if not any(resolved == root or root in resolved.parents for root in allowed):
        raise HomeAssistantError(
            "C300X paths must be below /media/c300x, /config/c300x, or /config/www/c300x"
        )
    return resolved


def _normalize_ha_www_alias(hass: Any, target: Path) -> Path:
    if target.parts[:3] != ("/", "www", "c300x"):
        return target
    config = getattr(hass, "config", None)
    if config is None or not hasattr(config, "path"):
        return target
    return Path(config.path("www", "c300x")).joinpath(*target.parts[3:])


def _resolve_root(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except OSError:
        return path


def _rtsp_url_from_status(
    entry: Any,
    status: Mapping[str, Any],
    *,
    include_audio: bool = False,
    capture_mode: str = "ring",
) -> str:
    host = _agent_host_for_url(_agent_host(entry))
    try:
        port = int(entry_config_value(entry, CONF_VIDEO_PORT, DEFAULT_VIDEO_PORT))
    except (TypeError, ValueError) as err:
        raise HomeAssistantError("C300X RTSP port is invalid") from err
    path = _capture_stream_path(
        entry, status, include_audio=include_audio, capture_mode=capture_mode
    )
    return f"rtsp://{host}:{port}{path}"


def _agent_host(entry: Any) -> str:
    host = str(entry_config_value(entry, CONF_AGENT_HOST, "") or "").strip()
    if not host:
        raise HomeAssistantError("C300X agent host is not configured")
    return host


def _agent_host_for_socket(host: str) -> str:
    return _agent_host_for_socket_value(host)


def _agent_host_for_url(host: str) -> str:
    return _agent_host_for_url_value(host)


def _capture_stream_path(
    entry: Any,
    status: Mapping[str, Any],
    *,
    include_audio: bool = False,
    capture_mode: str = "ring",
) -> str:
    if capture_mode == "on_demand":
        # Recorder is ring-only. Missing paths must not silently capture a
        # different media route or discard a requested audio track.
        key = "audio_stream_path" if include_audio else "stream_path"
        value = status.get(key)
        if not isinstance(value, str) or not value.strip():
            raise HomeAssistantError(f"C300X on-demand capture requires {key}")
        return _normalize_rtsp_path(value)
    keys = (
        ("audio_stream_path", "recorder_stream_path", "stream_path")
        if include_audio
        else ("recorder_stream_path", "stream_path", "audio_stream_path")
    )
    for key in keys:
        value = status.get(key)
        if isinstance(value, str) and value.strip():
            return _normalize_rtsp_path(value)
    return _normalize_rtsp_path(
        entry_config_value(entry, CONF_VIDEO_STREAM_PATH, DEFAULT_VIDEO_STREAM_PATH)
    )


def _normalize_rtsp_path(value: Any) -> str:
    return _normalize_rtsp_path_value(value, default_path=DEFAULT_VIDEO_STREAM_PATH)


async def _async_wait_rtsp_ready(rtsp_url: str) -> None:
    deadline = asyncio.get_running_loop().time() + _RTSP_READY_TIMEOUT_SECONDS
    last_error: Exception | None = None
    while asyncio.get_running_loop().time() < deadline:
        try:
            await _async_rtsp_options(rtsp_url)
            return
        except Exception as err:  # noqa: BLE001
            last_error = err
            await asyncio.sleep(0.2)
    raise HomeAssistantError("C300X RTSP stream was not ready for capture") from last_error


async def _async_rtsp_options(rtsp_url: str) -> None:
    await async_probe_rtsp_url(
        rtsp_url,
        method="OPTIONS",
        timeout_seconds=1.0,
        read_size=128,
        user_agent="HomeAssistant-C300X",
        reject_status_from=500,
    )


async def _async_mkdir(hass: Any, path: Path) -> None:
    if hasattr(hass, "async_add_executor_job"):
        await hass.async_add_executor_job(lambda: path.mkdir(parents=True, exist_ok=True))
        return
    await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)


async def _async_run_ffmpeg(
    rtsp_url: str,
    target: Path,
    *,
    work_dir: Path | None = None,
    duration_seconds: int,
    include_audio: bool,
) -> None:
    audio_dir = work_dir or target.parent
    raw_audio_target = _capture_raw_audio_path(audio_dir)
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-fflags",
        "+genpts",
        "-rtsp_transport",
        "tcp",
        "-timeout",
        "5000000",
        # A ring can be joined before its next SPS/PPS. Keep the analysed
        # packets and bound discovery independently of the short recording.
        "-probesize",
        str(_CAPTURE_PROBE_BYTES),
        "-analyzeduration",
        str(_CAPTURE_PROBE_MICROSECONDS),
        "-t",
        str(duration_seconds),
        "-i",
        rtsp_url,
        "-map",
        "0:v:0",
        "-c:v",
        "copy",
    ]
    if include_audio:
        # The device audio keeps its own sample rate and channel count; the
        # resampler only keeps it in step with the video. MP4 needs AAC, which
        # browsers play at the device's 8 kHz mono as well. The level is the
        # live one: the agent applies door level and fine adjustment to the
        # stream itself.
        audio_filter = "aresample=async=1:first_pts=0"
        command.extend(
            [
                "-map",
                "0:a:0?",
                "-af",
                audio_filter,
                "-c:a",
                "aac",
                "-b:a",
                "48k",
            ]
        )
    else:
        command.append("-an")
    command.extend(["-movflags", "+faststart", str(target)])
    if include_audio:
        command.extend(
            [
                "-map",
                "0:a:0?",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(raw_audio_target),
            ]
        )
    await _async_run_ffmpeg_command(
        command,
        command_timeout=duration_seconds + 10,
        error_prefix="C300X capture failed",
    )
    await _async_extract_capture_frames(
        target,
        audio_dir,
        duration_seconds=duration_seconds,
    )


def _capture_frame_offsets(duration_seconds: float) -> tuple[float, float, float]:
    """Return stable still-frame offsets for the captured MP4."""

    duration = max(0.001, float(duration_seconds))
    first = (
        _CAPTURE_FRAME_START_SECONDS
        if duration > _CAPTURE_FRAME_START_SECONDS
        else duration / 2
    )
    last = max(first, duration - _CAPTURE_FRAME_END_MARGIN_SECONDS)
    middle = first + ((last - first) / 2)
    return (first, middle, last)


async def _async_extract_capture_frames(
    source: Path,
    output_dir: Path,
    *,
    duration_seconds: int,
) -> None:
    """Extract analysis still frames from a captured MP4."""

    output = await _async_run_ffmpeg_command(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=duration", "-of", "json", str(source)],
        command_timeout=10, error_prefix="C300X video duration probe failed", capture_stdout=True,
    )
    try:
        actual_duration = float(json.loads(output)["streams"][0]["duration"])
    except (ValueError, KeyError, IndexError, TypeError) as err:
        raise HomeAssistantError("C300X capture has no usable video duration") from err
    if not math.isfinite(actual_duration) or actual_duration <= 0:
        raise HomeAssistantError("C300X capture has no usable video duration")
    for index, offset in enumerate(_capture_frame_offsets(min(duration_seconds, actual_duration)), start=1):
        target = _capture_frame_path(output_dir, index)
        await _async_run_ffmpeg_command(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-ss",
                f"{offset:.3f}",
                "-vf",
                "scale=out_range=full",
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(target),
            ],
            command_timeout=10,
            error_prefix="C300X frame extraction failed",
        )
        if not await asyncio.to_thread(_is_nonempty_file, target):
            raise HomeAssistantError("C300X frame extraction produced no image")


def _is_nonempty_file(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


async def _async_run_ffmpeg_command(
    command: list[str],
    *,
    command_timeout: int,
    error_prefix: str,
    capture_stdout: bool = False,
) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE if capture_stdout else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as err:
        raise HomeAssistantError(f"{command[0]} is not installed on Home Assistant") from err
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=command_timeout
        )
    except (TimeoutError, asyncio.CancelledError) as err:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.communicate()
        if isinstance(err, TimeoutError):
            raise HomeAssistantError(f"{error_prefix}: timed out") from err
        raise
    if process.returncode != 0:
        message = stderr.decode("utf-8", "replace").strip()
        raise HomeAssistantError(f"{error_prefix}{': ' + message if message else ''}")
    return stdout or b""

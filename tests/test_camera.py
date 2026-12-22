from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest
from homeassistant.components.camera import _async_get_image as ha_async_get_image
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import camera as camera_module
from custom_components.bticino_c300x import (
    entity,
    media_watchdog,
    video,
)
from custom_components.bticino_c300x.agent_report import _agent_diagnostics_status
from custom_components.bticino_c300x.camera import (
    STILL_IMAGE_BYTES,
    STILL_IMAGE_CONTENT_TYPE,
    C300XDoorbellCamera,
    _ProviderWebRTCSession,
    _ProviderWebRTCStreamContext,
    async_setup_entry,
)
from custom_components.bticino_c300x.camera_media import webrtc_debug
from custom_components.bticino_c300x.camera_media.ha_compat import CameraEntityFeature
from custom_components.bticino_c300x.camera_media.home_call import (
    TALKBACK_CODEC,
    TALKBACK_RTP_PAYLOAD_TYPE,
    HomeCallCameraMixin,
)
from custom_components.bticino_c300x.camera_media.state_machine import MediaState
from custom_components.bticino_c300x.data import (
    C300XRuntimeDiagnostics,
    C300XRuntimeResources,
)
from custom_components.bticino_c300x.media_timeline import C300XMediaTimeline
from custom_components.bticino_c300x.video import resolve_doorbell_camera_entity_id

dispatcher_signals: list[tuple[str, str]] = []


@pytest.fixture(autouse=True)
def camera_ha_boundary(monkeypatch):
    """Keep the camera real while replacing its HA event/state boundary locally."""
    monkeypatch.setattr(C300XDoorbellCamera, "async_write_ha_state", lambda self: None)
    monkeypatch.setattr(camera_module, "async_dispatcher_connect", lambda *_: lambda: None)
    monkeypatch.setattr(entity, "async_dispatcher_connect", lambda *_: lambda: None)


def _record_task(tasks, coro):
    task = asyncio.create_task(coro)
    tasks.append(task)
    return task


def _stub_rtsp_ready(
    camera: C300XDoorbellCamera,
    ready_urls: list[str] | None = None,
) -> None:
    async def _wait_for_rtsp_ready(stream_url: str, **_kwargs: Any) -> None:
        if ready_urls is not None:
            ready_urls.append(stream_url)

    camera._rtsp_orchestrator.async_wait_for_rtsp_ready = _wait_for_rtsp_ready  # type: ignore[method-assign]


@dataclass
class _FakeEventState:
    video_stream_path: str | None = None
    video_available: bool = False
    smartphone_forwarding_mode: str | None = None


class _FakeApi:
    def __init__(self) -> None:
        self.activate_calls: list[bool] = []
        self.stop_calls = 0
        self.hangup_calls = 0
        self.home_call_start_calls: list[int | None] = []
        self.home_call_stop_calls = 0
        self.home_call_status_calls = 0
        self.doorstation_audio_level_calls: list[tuple[int, int]] = []
        self.reload_gui_calls = 0

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        return {
            "available": True,
            "window_available": True,
            "stream_path": "/doorbell-video",
            "audio_stream_path": "/doorbell",
            "recorder_stream_path": "/doorbell-recorder",
            "bridge": {
                "running": True,
                "audio_codec": "PCMU/8000",
                "talkback_supported": True,
                "talkback_running": True,
                "talkback_payload_type": 97,
                "talkback_codec": "speex/8000",
            },
        }

    async def async_activate_doorbell_video(self, audio: bool = True) -> dict[str, Any]:
        self.activate_calls.append(audio)
        return {"ok": True, "audio": audio}

    async def async_set_doorstation_audio_level(
        self,
        door_level_db: int,
        fine_gain_db: int,
        hum_filter: str,
        hum_notch: dict[str, int] | None,
    ) -> dict[str, Any]:
        self.doorstation_audio_level_calls.append((door_level_db, fine_gain_db))
        return {"ok": True}

    async def async_stop_doorbell_video(self) -> dict[str, Any]:
        self.stop_calls += 1
        return {"ok": True}

    async def async_hangup_doorbell_call(self) -> dict[str, Any]:
        self.hangup_calls += 1
        return {"ok": True}

    async def async_home_call_status(self) -> dict[str, Any]:
        self.home_call_status_calls += 1
        return {
            "available": True,
            "running": True,
            "active": True,
            "answered": True,
            "rtp_proxy": True,
            "target_audio_port": 62012,
            "rtp_packets": 0,
            "rtcp_packets": 0,
        }

    async def async_start_home_call(
        self,
        duration_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.home_call_start_calls.append(duration_seconds)
        return {"ok": True}

    async def async_stop_home_call(self) -> dict[str, Any]:
        self.home_call_stop_calls += 1
        return {"ok": True}

    async def async_reload_gui(self) -> dict[str, Any]:
        self.reload_gui_calls += 1
        return {"ok": True}


@dataclass
class _FakeRuntimeData:
    event_state: Any = field(default_factory=_FakeEventState)
    api: Any = field(default_factory=_FakeApi)
    connection_state: Any = field(
        default_factory=lambda: SimpleNamespace(available=True),
    )
    capabilities: dict[str, Any] = field(
        default_factory=lambda: {"doorbell_video": {"supported": True}},
    )
    agent_cpu_watchdog: Any = field(default_factory=media_watchdog.AgentCpuWatchdog)
    resources: C300XRuntimeResources = field(default_factory=C300XRuntimeResources)

    media_timeline: Any = field(default_factory=C300XMediaTimeline)
    diagnostics: C300XRuntimeDiagnostics = field(
        default_factory=C300XRuntimeDiagnostics
    )


def _webrtc_message_value(message: Any, key: str) -> Any:
    if isinstance(message, dict):
        return message.get(key)
    if hasattr(message, "as_dict"):
        return message.as_dict().get(key)
    return getattr(message, key, None)


class _FakeWebRTCProvider:
    domain = "go2rtc"

    def __init__(self) -> None:
        self.support_sources: list[str] = []
        self.offer_sources: list[str] = []
        self.offers: list[tuple[str, str]] = []
        self.candidates: list[tuple[str, Any]] = []
        self.closed: list[str] = []

    async def async_handle_async_webrtc_offer(
        self,
        camera: C300XDoorbellCamera,
        offer_sdp: str,
        session_id: str,
        send_message: Any,
    ) -> None:
        self.offer_sources.append(await camera.stream_source())
        self.offers.append((session_id, offer_sdp))
        send_message({"type": "answer", "sdp": "v=0\r\n"})

    async def async_on_webrtc_candidate(
        self,
        session_id: str,
        candidate: Any,
    ) -> None:
        self.candidates.append((session_id, candidate))

    def async_close_session(self, session_id: str) -> None:
        self.closed.append(session_id)


class _FakeGo2RtcWsClient:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    async def close(self) -> None:
        self._events.append("ws-close")


def _install_fake_webrtc_provider(
    monkeypatch: pytest.MonkeyPatch,
    provider: _FakeWebRTCProvider | None,
) -> None:
    async def _provider(hass: Any, stream_source: str) -> Any:
        if provider is not None:
            provider.support_sources.append(stream_source)
        return provider

    monkeypatch.setattr(
        camera_module,
        "_async_get_supported_webrtc_provider",
        _provider,
    )


def test_resolve_doorbell_camera_entity_id_handles_missing_registry(monkeypatch) -> None:
    monkeypatch.setattr(video.er, "async_get", lambda _hass: None)
    assert (
        resolve_doorbell_camera_entity_id(
            SimpleNamespace(),
            SimpleNamespace(entry_id="entry-1"),
        )
        is None
    )


@dataclass
class _FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    runtime_data: _FakeRuntimeData = field(default_factory=_FakeRuntimeData)

    def __post_init__(self) -> None:
        # A set-up 3.1 entry: the config flow stored the station id.
        self.data.setdefault("station_id", "c300x-0123456789ab")

    def async_on_unload(self, _cancel: Any) -> None:
        return None


def test_doorbell_camera_sets_visible_entity_icon() -> None:
    assert C300XDoorbellCamera(_FakeEntry()).icon == "mdi:cctv"


def test_failed_probe_does_not_block_next_call_or_manual_retry() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())
    idle = camera._derive_media_decision({"media_owner": "idle", "bridge": {}})
    assert idle.state is not MediaState.ERROR
    ring = camera._derive_media_decision({
        "media_owner": "ring", "bridge": {"ring_call_active": True},
    })
    assert ring.state is MediaState.RING_PENDING


def test_camera_setup_entry_adds_entity_only_when_capability_is_supported(monkeypatch) -> None:
    from custom_components.bticino_c300x import camera_units
    from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
    from custom_components.bticino_c300x.call_registry import C300XCallRegistry
    from custom_components.bticino_c300x.const import (
        CONF_OUTDOOR_UNITS,
        CONF_STATION_ID,
    )
    from custom_components.bticino_c300x.entity import station_device_fields
    from custom_components.bticino_c300x.unit_entity import DeviceInfo

    units = {"default_unit": "20", "units": [
        {"id": "20", "where": "20", "default": True}, {"id": "21", "where": "21"},
    ]}

    def track(_hass, entry, add_entities, build):
        registry = entry.runtime_data.calls
        add_entities([entity for unit in registry.units.values() for entity in build(unit)])

    monkeypatch.setattr(camera_units, "async_track_outdoor_units", track)

    async def _run() -> None:
        entries = {}
        for supported in (False, True):
            entry = _FakeEntry(data={CONF_STATION_ID: "c300x-0123456789ab", CONF_OUTDOOR_UNITS: units})
            entry.runtime_data.capabilities = {"doorbell_video": {"supported": supported}}
            entry.runtime_data.calls = C300XCallRegistry()
            entry.runtime_data.calls.set_units(normalize_outdoor_units(units))
            added: list[Any] = []
            await async_setup_entry(SimpleNamespace(data={}), entry, added.extend)  # type: ignore[arg-type]
            entries[supported] = added

        assert entries[False] == []
        media, front, other = entries[True]
        assert isinstance(media, C300XDoorbellCamera)
        assert [front.unit_id, other.unit_id] == ["20", "21"]
        assert media.device_info == DeviceInfo(**station_device_fields(entry))
        assert front.device_info == DeviceInfo(identifiers={("bticino_c300x", "c300x-0123456789ab:unit:20")})
        assert media.unique_id == "c300x-0123456789ab_doorbell_camera"

        # The indoor station does not need an outdoor inventory to exist.
        empty = _FakeEntry(data={CONF_STATION_ID: "c300x-0123456789ab"})
        empty.runtime_data.capabilities = {"doorbell_video": {"supported": True}}
        empty.runtime_data.calls = C300XCallRegistry()
        added = []
        await async_setup_entry(SimpleNamespace(data={}), empty, added.extend)  # type: ignore[arg-type]
        assert [entity.unique_id for entity in added] == [media.unique_id]

    asyncio.run(_run())


def test_doorbell_camera_advertises_native_webrtc_frontend_stream() -> None:
    # HA derives native WebRTC capability from an overridden async offer handler
    # (the removed _attr_frontend_stream_type attribute no longer exists in HA).
    assert "async_handle_async_webrtc_offer" in C300XDoorbellCamera.__dict__


def test_doorbell_camera_advertises_stream_feature_for_ha_frontend() -> None:
    assert C300XDoorbellCamera(_FakeEntry()).supported_features == CameraEntityFeature.STREAM


def test_doorbell_camera_does_not_use_background_stream_for_stills() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    assert camera.use_stream_for_stills is False


def test_doorbell_camera_exposes_stream_source_without_changing_native_webrtc_type() -> None:
    assert "stream_source" in C300XDoorbellCamera.__dict__
    assert "async_handle_async_webrtc_offer" in C300XDoorbellCamera.__dict__


def test_doorbell_camera_suppresses_entity_picture_for_icon_display() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    assert camera.entity_picture is None


def test_doorbell_camera_returns_local_still_without_device_warmup() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    assert "async_camera_image" in C300XDoorbellCamera.__dict__
    assert "camera_image" in C300XDoorbellCamera.__dict__
    assert camera.content_type == STILL_IMAGE_CONTENT_TYPE
    assert camera.camera_image() == STILL_IMAGE_BYTES
    assert asyncio.run(camera.async_camera_image()) == STILL_IMAGE_BYTES
    assert STILL_IMAGE_BYTES.startswith(b"<svg ")
    assert entry.runtime_data.api.activate_calls == []


def test_doorbell_camera_proxy_still_uses_local_fallback() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    image = asyncio.run(ha_async_get_image(camera, timeout=1))

    assert image.content_type == STILL_IMAGE_CONTENT_TYPE
    assert image.content == STILL_IMAGE_BYTES
    assert entry.runtime_data.api.activate_calls == []


def test_doorbell_camera_uses_cached_snapshot_without_device_io(monkeypatch) -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)
    camera.entity_id = "camera.doorbell"
    camera.hass = SimpleNamespace(data={})
    manager = SimpleNamespace(preview=b"cached-jpeg")
    monkeypatch.setattr(camera_module, "get_snapshots", lambda *_: manager)

    assert camera.camera_image() == b"cached-jpeg"
    assert asyncio.run(camera.async_camera_image()) == b"cached-jpeg"
    assert camera.content_type == "image/jpeg"
    assert camera.entity_picture.startswith("/api/camera_proxy/camera.doorbell")
    manager.preview = None
    assert camera.camera_image() == STILL_IMAGE_BYTES
    assert camera.content_type == STILL_IMAGE_CONTENT_TYPE
    assert camera.entity_picture is None
    assert entry.runtime_data.api.activate_calls == []


@pytest.fixture
def snapshot_camera(monkeypatch):
    """Exercise camera transitions without starting manager acquisition tasks."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)
    camera.hass = SimpleNamespace(data={})
    calls = []
    manager = SimpleNamespace(
        saves=lambda owner: True,
        latest=None,
        preview=None,
        capture_requested=lambda key: calls.append(("start", key)),
        capture_ended=lambda key: calls.append(("end", key)),
    )
    camera.hass.data = {"bticino_c300x": {"stream_snapshots": {entry.entry_id: manager}}}
    return camera, manager, calls


@pytest.mark.parametrize("start", ["status", "event"])
@pytest.mark.parametrize("end", ["status", "event", "closed", "clear", "home_call"])
def test_snapshot_capture_follows_video_window_edges(snapshot_camera, start, end) -> None:
    camera, _manager, calls = snapshot_camera
    status = {"available": True, "window_available": True, "media_owner": "home_call"}
    event = SimpleNamespace(data={
        "entry_id": camera._entry.entry_id,
        "event_type": "doorbell_view_requested",
        "video_window_available": True,
        "video_available": True,
        "media_owner": "home_call",
    })
    if start == "status":
        camera._apply_status(status)
    else:
        camera._handle_agent_event(event)
    assert len(calls) == 1
    key = calls[0][1]
    assert calls[0][0] == "start"
    assert UUID(key).version == 4
    assert camera._snapshot_capture_key == key
    assert "snapshot_session" not in camera.extra_state_attributes
    assert key not in repr(camera.extra_state_attributes)

    # Status/event duplicates share one identity, even when ownership changes.
    camera._apply_status({**status, "media_owner": "ring"})
    camera._handle_agent_event(event)
    assert calls == [("start", key)]
    if end == "status":
        camera._apply_status({"window_available": False})
    elif end == "event":
        camera._handle_agent_event(SimpleNamespace(data={
            **event.data, "video_window_available": False,
        }))
    elif end == "closed":
        camera._handle_agent_event(SimpleNamespace(data={
            "entry_id": camera._entry.entry_id, "event_type": "doorbell_media_closed",
        }))
    elif end == "clear":
        camera._clear_video_window()
    else:
        camera._apply_home_call_ended({})
    assert calls == [("start", key), ("end", key)]
    assert camera._snapshot_capture_key is None
    assert camera._video_window_available is False
    camera._clear_video_window()
    camera._apply_status({"window_available": False})
    assert len(calls) == 2
    camera._apply_status(status)
    next_key = calls[-1][1]
    assert calls[-1][0] == "start"
    assert UUID(next_key).version == 4
    assert next_key != key
    api = camera._runtime_data.api
    assert api.activate_calls == []
    assert api.home_call_start_calls == []
    assert api.stop_calls == api.home_call_stop_calls == api.hangup_calls == 0


def test_snapshot_capture_ignores_nonvideo_events_and_still_requests(snapshot_camera) -> None:
    camera, manager, calls = snapshot_camera
    camera._apply_status({"available": True, "window_available": False})
    for event_key in ["doorbell_pressed", "doorbell_view_requested", "home_call_answered"]:
        camera._handle_agent_event(SimpleNamespace(data={
            "entry_id": camera._entry.entry_id, "event_type": event_key,
            "video_available": True,
        }))
    camera._handle_agent_event(SimpleNamespace(data={
        "entry_id": "other-entry", "event_type": "doorbell_view_requested",
        "video_window_available": True,
    }))
    camera._apply_home_call_status({"active": True, "running": True, "answered": True})
    for preview in [None, b"cached-jpeg"]:
        manager.preview = preview
        assert camera.camera_image() == (preview or STILL_IMAGE_BYTES)
        assert asyncio.run(camera.async_camera_image()) == (preview or STILL_IMAGE_BYTES)
    assert calls == []
    assert camera._snapshot_capture_key is None
    assert camera._runtime_data.api.activate_calls == []
    assert camera._runtime_data.api.home_call_start_calls == []


def test_snapshot_capture_home_call_end_preserves_unrelated_video(snapshot_camera) -> None:
    camera, _manager, calls = snapshot_camera
    camera._apply_status({"window_available": True, "media_owner": "ring"})
    camera._apply_home_call_ended({})
    assert camera._video_window_available is True
    assert len(calls) == 1
    assert calls[0][0] == "start"


def test_snapshot_capture_removal_ends_before_cleanup_and_rejects_late_status(snapshot_camera, monkeypatch) -> None:
    camera, _manager, calls = snapshot_camera

    async def scenario() -> None:
        camera._apply_status({"window_available": True})
        key = calls[0][1]
        close = camera._background_tasks.close

        async def close_with_late_status() -> None:
            assert calls == [("start", key), ("end", key)]
            await close()
            camera._apply_status({"window_available": True})
            camera._handle_agent_event(SimpleNamespace(data={
                "entry_id": camera._entry.entry_id, "event_type": "doorbell_view_requested",
                "video_window_available": True,
            }))

        monkeypatch.setattr(camera._background_tasks, "close", close_with_late_status)
        await camera.async_will_remove_from_hass()
        assert calls == [("start", key), ("end", key)]
        assert camera._snapshot_capture_key is None
        assert camera._runtime_data.api.activate_calls == []
        # Preserve the existing removal stop, without adding any new API write.
        assert camera._runtime_data.api.stop_calls == 1

    asyncio.run(scenario())


def test_snapshot_capture_identity_is_unique_across_camera_instances(snapshot_camera) -> None:
    camera, _manager, calls = snapshot_camera
    replacement = C300XDoorbellCamera(camera._entry)
    replacement.hass = camera.hass
    camera._apply_status({"window_available": True})
    replacement._apply_status({"window_available": True})
    assert len(calls) == 2
    assert calls[0][1] != calls[1][1]


def test_doorbell_camera_exposes_native_webrtc_offer_handler() -> None:
    assert "async_handle_async_webrtc_offer" in C300XDoorbellCamera.__dict__
    # The Home Call offer is the camera's own entry point, kept with the Home Call.
    assert C300XDoorbellCamera.async_handle_home_call_webrtc_offer is (
        HomeCallCameraMixin.async_handle_home_call_webrtc_offer
    )
    assert "async_on_webrtc_candidate" in C300XDoorbellCamera.__dict__


def test_picture_support_follows_existing_video_status_without_reload() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    for bridge, expected in [
        ({}, False), ({"picture_controls_supported": True}, True),
        ({"picture_controls_supported": False}, False), ({"picture_controls_supported": 1}, False),
    ]:
        camera._apply_status({"window_available": False, "bridge": bridge})
        assert camera.extra_state_attributes["picture_controls_supported"] is expected
        assert camera.extra_state_attributes["picture_controls_scope"] == ("ring" if expected else None)
    for supported, scope, expected_scope in [
        (True, "ring_and_on_demand", "ring_and_on_demand"),
        (True, True, "ring"), (True, "future", "ring"),
        (1, "ring_and_on_demand", None), (False, "ring_and_on_demand", None),
    ]:
        camera._apply_status({"bridge": {"picture_controls_supported": supported, "picture_controls_scope": scope}})
        assert camera.extra_state_attributes["picture_controls_scope"] == expected_scope


def test_doorbell_camera_exposes_only_user_facing_media_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.bticino_c300x import reply_support

    monkeypatch.setattr(reply_support, "_ENCODABLE", {True: True, False: False})
    entry = _FakeEntry()
    entry.runtime_data.device_user_status = {
        "homeassistant_user_present": True,
        "account_label": "Home Assistant Test",
    }
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera._video_window_available = True
    camera._video_owner = "ring"
    camera._external_media_active = True
    camera._external_owner = "external_client"
    camera._last_video_block_reason = "external_session_active"
    camera._bridge_status = {
        "rtsp_port": 6554,
        "audio_stream_path": "/doorbell",
        "recorder_stream_path": "/doorbell-recorder",
        "talkback_supported": True,
        "talkback_running": True,
        "talkback_payload_type": TALKBACK_RTP_PAYLOAD_TYPE,
        "talkback_codec": TALKBACK_CODEC,
    }

    attrs = camera.extra_state_attributes

    assert attrs == {
        "stream_snapshots": False,
        "snapshot_delay_seconds": 3,
        "snapshot_retention_days": 14,
        "snapshot_latest": None,
        "snapshot_captured_at": None,
        "snapshot_description": None,
        "media_state": "unknown",
        "media_primary_action": "refresh",
        "video_window_available": True,
        "video_owner": "ring",
        "external_media_active": True,
        "external_owner": "external_client",
        "last_video_block_reason": "external_session_active",
        "picture_controls_supported": False,
        "picture_controls_scope": None,
            "talkback_supported": True,
            # The station of this status runs Speex, which this Home Assistant cannot encode.
            "quick_reply_supported": False,
            "media_user": {
                "account": "homeassistant",
                "label": "Home Assistant Test",
            },
        # No call (and no outdoor units known): the card follows nothing.
        "call_id": None,
        "call_state": None,
        "call_unit": None,
        "call_unit_name": None,
        "default_unit": None,
        "call_kind": None,
        "call_attribution": None,
        "call_media_unit_confirmed": False,
        "door_entity_id": None,
        # No running view: no card joins one.
        "view_unit": None,
        "view_station_joins": False,
        "view_joined": False,
    }


def test_doorbell_camera_has_no_card_gain_attribute() -> None:
    entry = _FakeEntry()
    entry.options["door_audio_level_db"] = 12
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    # The agent applies the level; the card plays the stream as it comes.
    attributes = camera.extra_state_attributes
    assert not any("audio_gain" in key or "audio_level" in key for key in attributes)


def test_doorbell_camera_refresh_applies_bridge_audio_metadata() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    asyncio.run(camera.async_update())
    attrs = camera.extra_state_attributes

    assert attrs["video_window_available"] is True
    assert attrs["talkback_supported"] is True
    assert camera._attr_is_streaming is True
    assert camera._audio_stream_path == "/doorbell"


def test_doorbell_camera_refresh_failure_marks_entity_unavailable() -> None:
    class _FailingApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            raise RuntimeError("offline")

    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=_FailingApi()))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    asyncio.run(camera.async_update())

    assert camera.available is False


def test_doorbell_camera_webrtc_offer_reports_missing_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    sent_messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, None)

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-1",
            sent_messages.append,
        )
    )

    assert [message.as_dict() for message in sent_messages] == [
        {
            "type": "error",
            "code": "bticino_webrtc_unavailable",
            "message": (
                "No Home Assistant WebRTC provider is available for the C300X RTSP stream"
            ),
        }
    ]


def test_doorbell_camera_provider_offer_error_closes_local_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offer_sources.append(await camera.stream_source())
            self.offers.append((session_id, offer_sdp))
            send_message(camera_module.WebRTCError("go2rtc_offer_failed", "boom"))

    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _ErrorWebRTCProvider()
    sent_messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-error",
            sent_messages.append,
        )
    )

    assert camera._webrtc_session_ids() == []
    assert camera._webrtc_sessions.candidates == {}
    assert provider.closed == ["session-error"]
    assert api.stop_calls == 1
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "go2rtc_offer_failed"
    ]


def test_doorbell_camera_provider_offer_error_debug_logging_is_debug_only(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offer_sources.append(await camera.stream_source())
            self.offers.append((session_id, offer_sdp))
            send_message(camera_module.WebRTCError("go2rtc_offer_failed", "boom"))

    async def _run_once() -> None:
        api = _FakeApi()
        entry = _FakeEntry(
            data={"agent_host": "127.0.0.1"},
            runtime_data=_FakeRuntimeData(api=api),
        )
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        camera.hass = SimpleNamespace()
        provider = _ErrorWebRTCProvider()
        _install_fake_webrtc_provider(monkeypatch, provider)
        _stub_rtsp_ready(camera)
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-debug-error",
            lambda _message: None,
        )

    caplog.set_level(logging.INFO, logger="custom_components.bticino_c300x.camera")
    asyncio.run(_run_once())
    assert "C300X WebRTC debug" not in caplog.text

    caplog.clear()
    caplog.set_level(logging.DEBUG, logger="custom_components.bticino_c300x.camera")
    asyncio.run(_run_once())
    assert "C300X WebRTC debug: event=provider_message_error" in caplog.text
    assert "error_code=go2rtc_offer_failed" in caplog.text
    assert "rtsp://127.0.0.1" not in caplog.text


def test_doorbell_camera_webrtc_debug_details_are_sanitized() -> None:
    assert webrtc_debug.debug_safe_details(
        {
            "candidate": "candidate-secret",
            "error_message": "boom",
            "rtsp_url": "rtsp://127.0.0.1:6554/doorbell",
            "sdp": "v=0",
            "token": "secret-token",
            "rtsp_path": "/doorbell#backchannel=1",
            "clients": 2,
        }
    ) == {
        "error_message": "boom",
        "rtsp_path": "/doorbell#backchannel=1",
        "clients": 2,
    }
    assert webrtc_debug.debug_status_details(
        {
            "media_owner": "ring",
            "external_media_active": False,
            "last_error": "ondemand_sip_setup_failed",
            "stream_path": "/private",
            "bridge": {
                "clients": 2,
                "max_clients": 4,
                "media_owner": "ring",
                "stop_in_progress": True,
                "ring_answered": True,
                "token": "ignored",
            },
        }
    ) == {
        "status_media_owner": "ring",
        "status_external_media_active": False,
        "status_last_error": "ondemand_sip_setup_failed",
        "bridge_clients": 2,
        "bridge_max_clients": 4,
        "bridge_media_owner": "ring",
        "bridge_stop_in_progress": True,
        "bridge_ring_answered": True,
    }


def test_doorbell_camera_go2rtc_debug_details_are_sanitized(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _StreamsApi:
        async def list(self) -> dict[str, Any]:
            return {
                "camera.bticino": {
                    "producers": [
                        {"url": "rtsp://192.0.2.60:6554/doorbell"},
                    ],
                    "consumers": [object(), object()],
                },
                "other": SimpleNamespace(
                    producers=[
                        SimpleNamespace(url="rtsp://198.51.100.1:6554/other"),
                    ],
                    consumers=[object()],
                ),
            }

    provider = _FakeWebRTCProvider()
    provider._sessions = {"session-abcdef": object()}  # type: ignore[attr-defined]
    provider._rest_client = SimpleNamespace(  # type: ignore[attr-defined]
        streams=_StreamsApi(),
    )
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    assert camera._go2rtc_provider_debug_details(provider)["go2rtc_ws_sessions"] == 1

    caplog.set_level(logging.INFO, logger="custom_components.bticino_c300x.camera")
    asyncio.run(
        camera._async_log_go2rtc_debug(
            provider,
            "provider_go2rtc_test",
            session_id="session-debug",
            owner="doorbell",
        )
    )
    assert "provider_go2rtc_test" not in caplog.text

    caplog.clear()
    caplog.set_level(logging.DEBUG, logger="custom_components.bticino_c300x.camera")
    asyncio.run(
        camera._async_log_go2rtc_debug(
            provider,
            "provider_go2rtc_test",
            session_id="session-debug",
            owner="doorbell",
        )
    )

    assert "C300X WebRTC debug: event=provider_go2rtc_test" in caplog.text
    assert "go2rtc_c300x_consumers=2" in caplog.text
    assert "go2rtc_c300x_producers=1" in caplog.text
    assert "go2rtc_c300x_paths=/doorbell" in caplog.text
    assert "go2rtc_c300x_stream_ids=camera.bticino" in caplog.text
    assert "rtsp://192.0.2.60" not in caplog.text


def test_doorbell_camera_go2rtc_debug_details_cover_edge_shapes() -> None:
    class _FailingStreamsApi:
        async def list(self) -> dict[str, Any]:
            raise RuntimeError("boom")

    class _ListStreamsApi:
        async def list(self) -> list[str]:
            return ["not-a-mapping"]

    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    assert asyncio.run(
        camera._async_go2rtc_stream_debug_details(SimpleNamespace())
    ) == {"go2rtc_stream_inventory": "unavailable"}
    assert asyncio.run(
        camera._async_go2rtc_stream_debug_details(
            SimpleNamespace(_rest_client=SimpleNamespace(streams=_FailingStreamsApi()))
        )
    ) == {"go2rtc_stream_inventory_error": "RuntimeError"}
    assert asyncio.run(
        camera._async_go2rtc_stream_debug_details(
            SimpleNamespace(_rest_client=SimpleNamespace(streams=_ListStreamsApi()))
        )
    ) == {"go2rtc_stream_inventory": "list"}
    assert camera._go2rtc_stream_is_c300x(
        "plain-stream",
        SimpleNamespace(producers=[SimpleNamespace(url="rtsp://192.0.2.10/other")]),
    ) is False
    assert camera._debug_rtsp_path("not-a-url") == ""


def test_doorbell_camera_webrtc_message_field_reads_safe_shapes() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    assert camera._webrtc_message_field({"type": "answer"}, "type") == "answer"
    assert camera._webrtc_message_field(
        SimpleNamespace(as_dict=lambda: {"message": "boom"}),
        "message",
    ) == "boom"

    def _raise_as_dict() -> dict[str, Any]:
        raise RuntimeError("broken")

    assert camera._webrtc_message_field(
        SimpleNamespace(as_dict=_raise_as_dict, code="fallback"),
        "code",
    ) == "fallback"
    assert camera._webrtc_message_field(SimpleNamespace(), "missing") is None


def test_doorbell_camera_provider_rtsp_drain_debug_logs_status(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BusyApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {
                "available": True,
                "media_owner": "ring",
                "last_error": "media_start_failed",
                "bridge": {
                    "clients": 2,
                    "max_clients": 4,
                    "media_owner": "ring",
                    "running": True,
                    "stop_in_progress": True,
                    "ring_answered": True,
                },
            }

    monkeypatch.setattr(
        camera_module,
        "WEBRTC_PROVIDER_CLOSE_DRAIN_TIMEOUT_SECONDS",
        0,
    )
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=_BusyApi()))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    caplog.set_level(logging.DEBUG, logger="custom_components.bticino_c300x.camera")

    asyncio.run(camera._async_wait_for_provider_rtsp_clients_to_drain())

    assert "C300X WebRTC debug: event=provider_rtsp_drain" in caplog.text
    assert "C300X WebRTC debug: event=provider_rtsp_drain_timeout" in caplog.text
    assert "bridge_clients=2" in caplog.text
    assert "bridge_stop_in_progress=True" in caplog.text
    assert "status_last_error=media_start_failed" in caplog.text


def test_doorbell_camera_provider_exception_before_stream_source_keeps_media(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _EarlyErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offers.append((session_id, offer_sdp))
            raise HomeAssistantError("provider failed before source setup")

    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _EarlyErrorWebRTCProvider()
    sent_messages: list[Any] = []

    async def _provider_without_source(
        _hass: Any,
        _stream_source: str,
    ) -> Any:
        return provider

    monkeypatch.setattr(
        camera_module,
        "_async_get_supported_webrtc_provider",
        _provider_without_source,
    )
    _stub_rtsp_ready(camera)

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-early-error",
            sent_messages.append,
        )
    )

    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["session-early-error"]
    assert provider.offer_sources == []
    assert api.stop_calls == 0
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "bticino_webrtc_unavailable"
    ]


def test_doorbell_camera_provider_exception_after_stream_source_stops_on_demand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _LateErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offer_sources.append(await camera.stream_source())
            self.offers.append((session_id, offer_sdp))
            raise HomeAssistantError("provider failed after source setup")

    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _LateErrorWebRTCProvider()
    sent_messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-late-error",
            sent_messages.append,
        )
    )

    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["session-late-error"]
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell"]
    assert api.stop_calls == 1
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "bticino_webrtc_unavailable"
    ]


def test_doorbell_camera_home_call_provider_offer_error_stops_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offer_sources.append(await camera.stream_source())
            self.offers.append((session_id, offer_sdp))
            send_message(camera_module.WebRTCError("go2rtc_offer_failed", "boom"))

    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _ErrorWebRTCProvider()
    sent_messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    asyncio.run(
        camera.async_handle_home_call_webrtc_offer(
            "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendrecv\r\n",
            "session-home-error",
            sent_messages.append,
            duration_seconds=30,
        )
    )

    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["session-home-error"]
    assert api.home_call_start_calls == [30]
    assert api.home_call_stop_calls == 1
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "go2rtc_offer_failed"
    ]


def test_doorbell_camera_home_call_provider_offer_error_before_stream_stops_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _EarlyErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offers.append((session_id, offer_sdp))
            send_message(camera_module.WebRTCError("go2rtc_offer_failed", "boom"))

    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _EarlyErrorWebRTCProvider()
    sent_messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, provider)

    asyncio.run(
        camera.async_handle_home_call_webrtc_offer(
            "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendrecv\r\n",
            "session-home-early-error",
            sent_messages.append,
            duration_seconds=30,
        )
    )

    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["session-home-early-error"]
    assert provider.offer_sources == []
    assert api.home_call_start_calls == [30]
    assert api.home_call_stop_calls == 1
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "go2rtc_offer_failed"
    ]


def test_doorbell_camera_buffers_provider_ice_candidate_before_offer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    candidate = SimpleNamespace(candidate="candidate:1 1 udp 1 192.0.2.10 9 typ host")

    async def _run() -> None:
        await camera.async_on_webrtc_candidate("session-1", candidate)
        assert provider.candidates == []
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-1",
            lambda _message: None,
        )

    asyncio.run(_run())

    assert provider.candidates == [("session-1", candidate)]
    assert camera._webrtc_sessions.candidates == {}


def _ice_candidate_address(message: Any) -> str | None:
    candidate = getattr(message, "candidate", None)
    line = getattr(candidate, "candidate", None)
    if not isinstance(line, str):
        return None
    parts = line.split()
    return parts[4] if len(parts) > 4 else None


def test_ice_policy_drops_outbound_ipv6_global_candidate_from_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _CandidateEmittingProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            send_message({"type": "answer", "sdp": "v=0\r\n"})
            for line in (
                "candidate:1 1 udp 1 192.0.2.5 9 typ host",
                "candidate:2 1 udp 1 2003:abcd::1 9 typ host",
                "candidate:3 1 udp 9 2003:abcd::1 9 typ relay raddr 1.2.3.4 rport 9",
            ):
                send_message(SimpleNamespace(candidate=SimpleNamespace(candidate=line)))

    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        options={"webrtc_ice_policy": "prefer_ipv4_ula"},
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    _install_fake_webrtc_provider(monkeypatch, _CandidateEmittingProvider())
    _stub_rtsp_ready(camera)

    forwarded: list[Any] = []

    async def _run() -> None:
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-1",
            forwarded.append,
        )

    asyncio.run(_run())

    # Answer + IPv4 host + IPv6 relay reach the browser; IPv6 global host dropped.
    assert [_ice_candidate_address(m) for m in forwarded] == [
        None,
        "192.0.2.5",
        "2003:abcd::1",
    ]


def test_ice_policy_drops_candidates_embedded_in_provider_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _AnswerCandidateProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            send_message(
                {
                    "type": "answer",
                    "answer": (
                        "v=0\r\n"
                        "a=candidate:1 1 udp 1 192.0.2.5 9 typ host\r\n"
                        "a=candidate:2 1 udp 1 2003:abcd::1 9 typ host\r\n"
                        "a=candidate:3 1 udp 9 2003:abcd::1 9 typ relay raddr 1.2.3.4 rport 9\r\n"
                    ),
                }
            )

    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        options={"webrtc_ice_policy": "prefer_ipv4_ula"},
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    _install_fake_webrtc_provider(monkeypatch, _AnswerCandidateProvider())
    _stub_rtsp_ready(camera)

    forwarded: list[Any] = []

    async def _run() -> None:
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-1",
            forwarded.append,
        )

    asyncio.run(_run())

    answer = _webrtc_message_value(forwarded[0], "answer")
    assert "192.0.2.5" in answer
    assert "typ relay" in answer
    assert "2003:abcd::1 9 typ host" not in answer


def test_ice_policy_all_forwards_every_outbound_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _CandidateEmittingProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            send_message({"type": "answer", "sdp": "v=0\r\n"})
            send_message(
                SimpleNamespace(
                    candidate=SimpleNamespace(
                        candidate="candidate:2 1 udp 1 2003:abcd::1 9 typ host"
                    )
                )
            )

    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        options={"webrtc_ice_policy": "all"},
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    _install_fake_webrtc_provider(monkeypatch, _CandidateEmittingProvider())
    _stub_rtsp_ready(camera)

    forwarded: list[Any] = []

    async def _run() -> None:
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-1",
            forwarded.append,
        )

    asyncio.run(_run())

    assert [_ice_candidate_address(m) for m in forwarded] == [None, "2003:abcd::1"]


def test_doorbell_camera_closing_provider_sessions_controls_media_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    async def _run() -> None:
        offer = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        await camera.async_handle_async_webrtc_offer(offer, "session-1", lambda _: None)
        await camera.async_handle_async_webrtc_offer(offer, "session-2", lambda _: None)
        assert camera._webrtc_session_ids() == ["session-1", "session-2"]
        await camera._async_close_webrtc_session("session-1")
        assert api.stop_calls == 0
        await camera._async_close_webrtc_session("session-2")

    asyncio.run(_run())

    assert provider.closed == ["session-1", "session-2"]
    assert api.stop_calls == 1


def test_doorbell_camera_prepare_stop_waits_for_provider_rtsp_clients_to_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _DrainingApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.clients = [2, 1, 0]

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            clients = self.clients.pop(0)
            events.append(f"status:{clients}")
            status["bridge"] = {**status["bridge"], "clients": clients}
            return status

    class _RecordingProvider(_FakeWebRTCProvider):
        def async_close_session(self, session_id: str) -> None:
            events.append(f"close:{session_id}")
            super().async_close_session(session_id)

    monkeypatch.setattr(
        camera_module,
        "WEBRTC_PROVIDER_CLOSE_DRAIN_INTERVAL_SECONDS",
        0,
    )

    api = _DrainingApi()
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _RecordingProvider()
    camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
    )

    asyncio.run(camera.async_prepare_doorbell_video_stop())

    assert events == [
        "close:doorbell-session",
        "status:2",
        "status:1",
        "status:0",
    ]
    assert provider.closed == ["doorbell-session"]
    assert api.stop_calls == 0


def test_doorbell_camera_ha_webrtc_close_does_not_stop_agent_media() -> None:
    async def _run() -> tuple[_FakeApi, _FakeWebRTCProvider, list[asyncio.Task[None]]]:
        api = _FakeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
            provider=provider,
            owner="doorbell",
            send_message=lambda _message: None,
            wants_audio=True,
            wants_backchannel=False,
            resource_id="doorbell:entry-1:audio",
            ready=True,
        )

        camera.close_webrtc_session("doorbell-session")
        await asyncio.gather(*tasks)
        return api, provider, tasks

    api, provider, tasks = asyncio.run(_run())

    assert len(tasks) == 1
    assert provider.closed == ["doorbell-session"]
    assert api.stop_calls == 0


def test_doorbell_camera_ha_webrtc_close_stops_home_call_media() -> None:
    async def _run() -> tuple[_FakeApi, _FakeWebRTCProvider, list[asyncio.Task[None]]]:
        api = _FakeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["home-call-session"] = _ProviderWebRTCSession(
            provider=provider,
            owner="home_call",
            send_message=lambda _message: None,
            wants_audio=True,
            wants_backchannel=False,
            resource_id="home_call:entry-1",
            ready=True,
        )

        camera.close_webrtc_session("home-call-session")
        await asyncio.gather(*tasks)
        return api, provider, tasks

    api, provider, tasks = asyncio.run(_run())

    # Home Call has no RTSP-drain backstop, so a closing subscription must stop
    # the device call instead of letting it run to the duration timeout.
    assert len(tasks) == 1
    assert provider.closed == ["home-call-session"]
    assert api.home_call_stop_calls == 1
    assert api.stop_calls == 0


@pytest.mark.parametrize("wrapped", [False, True])
def test_doorbell_camera_awaits_go2rtc_ws_close_before_returning(wrapped) -> None:
    async def _run() -> tuple[
        _FakeApi,
        _FakeWebRTCProvider,
        list[str],
        list[asyncio.Task[None]],
    ]:
        api = _FakeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        events: list[str] = []
        started, release = asyncio.Event(), asyncio.Event()

        class Socket(_FakeGo2RtcWsClient):
            async def close(self):
                started.set()
                await release.wait()
                await super().close()

        socket = Socket(events)
        provider._sessions = {  # type: ignore[attr-defined]
            "doorbell-session": (
                SimpleNamespace(ws_client=socket, camera=camera) if wrapped else socket
            )
        }
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
            provider=provider,
            owner="doorbell",
            send_message=lambda _message: None,
            wants_audio=True,
            wants_backchannel=False,
            resource_id="doorbell:entry-1:audio",
            ready=True,
        )

        camera.close_webrtc_session("doorbell-session")
        await asyncio.wait_for(started.wait(), 1)
        assert not tasks[0].done()
        assert not events
        release.set()
        await asyncio.gather(*tasks)
        return api, provider, events, tasks

    api, provider, events, tasks = asyncio.run(_run())

    assert len(tasks) == 1
    assert provider.closed == []
    assert cast(Any, provider)._sessions == {}
    assert events == ["ws-close"]
    assert api.stop_calls == 0


def test_doorbell_camera_home_call_offer_without_audio_is_rejected() -> None:
    api = _FakeApi()
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    sent_messages: list[Any] = []

    asyncio.run(
        camera.async_handle_home_call_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            "session-home-no-audio",
            sent_messages.append,
            duration_seconds=30,
        )
    )

    assert _webrtc_message_value(sent_messages[0], "type") == "error"
    assert _webrtc_message_value(sent_messages[0], "code") == "bticino_webrtc_offer_failed"
    assert api.home_call_start_calls == []
    assert camera._webrtc_session_ids() == []


def test_doorbell_camera_remove_clears_callbacks_and_stops_media() -> None:
    api = _FakeApi()
    runtime_data = _FakeRuntimeData(api=api)
    runtime_data.resources.prepare_doorbell_video_stop = object()
    runtime_data.resources.prepare_home_call_stop = object()
    entry = _FakeEntry(runtime_data=runtime_data)
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
    )

    asyncio.run(camera.async_will_remove_from_hass())

    assert runtime_data.resources.prepare_doorbell_video_stop is None
    assert runtime_data.resources.prepare_home_call_stop is None
    assert provider.closed == ["doorbell-session"]
    assert api.stop_calls == 2
    assert camera._webrtc_session_ids() == []


def test_remove_cancels_reconcile_without_touching_replacement_runtime() -> None:
    async def run():
        started, cancelled = asyncio.Event(), asyncio.Event()

        class BlockingApi(_FakeApi):
            async def async_doorbell_video_status(self):
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()

        old = _FakeRuntimeData(api=BlockingApi())
        entry = _FakeEntry(runtime_data=old)
        camera = C300XDoorbellCamera(entry)
        tasks = []
        camera.hass = SimpleNamespace(async_create_task=lambda coro: _record_task(tasks, coro))
        camera._webrtc_sessions.active["s"] = _ready_doorbell_session()
        camera._handle_system_metrics_changed(entry.entry_id)
        await started.wait()
        replacement = _FakeRuntimeData()
        callback = object()
        replacement.resources.prepare_doorbell_video_stop = callback
        replacement.resources.prepare_home_call_stop = callback
        entry.runtime_data = replacement
        await camera.async_will_remove_from_hass()
        assert cancelled.is_set()
        assert all(task.cancelled() for task in tasks)
        assert not camera._background_tasks._tasks
        assert not camera._webrtc_session_ids()
        assert old.api.stop_calls == replacement.api.stop_calls == 0
        assert replacement.resources.prepare_doorbell_video_stop is callback
        assert replacement.resources.prepare_home_call_stop is callback
        assert replacement.diagnostics.agent_media_facts == {}
        task_count = len(tasks)
        camera._handle_system_metrics_changed(entry.entry_id)
        camera._handle_agent_event(SimpleNamespace(data={"entry_id": entry.entry_id, "event_type": "doorbell_media_closed"}))
        camera.close_webrtc_session("late")
        await camera.async_on_webrtc_candidate("late", {})
        assert len(tasks) == task_count
        assert not camera._webrtc_sessions.candidates

    asyncio.run(run())


@pytest.mark.parametrize("wrapped", [False, True])
def test_remove_finishes_an_interrupted_provider_websocket_close(wrapped) -> None:
    async def run():
        started = asyncio.Event()
        closes = []

        class Socket:
            async def close(self):
                closes.append("close")
                if len(closes) == 1:
                    started.set()
                    await asyncio.Future()

        entry = _FakeEntry()
        camera = C300XDoorbellCamera(entry)
        tasks = []
        camera.hass = SimpleNamespace(async_create_task=lambda coro: _record_task(tasks, coro))
        provider = _FakeWebRTCProvider()
        socket = Socket()
        provider._sessions = {
            "s": SimpleNamespace(ws_client=socket, camera=camera) if wrapped else socket
        }
        session = _ready_doorbell_session()
        session.provider = provider
        camera._webrtc_sessions.active["s"] = session
        camera.close_webrtc_session("s")
        await asyncio.wait_for(started.wait(), 1)
        assert camera._webrtc_session_ids() == []
        assert provider._sessions == {}
        await camera.async_will_remove_from_hass()
        assert tasks[0].cancelled()
        assert closes == ["close", "close"]
        assert not camera._webrtc_session_ids()
        assert not provider._sessions
        assert entry.runtime_data.api.stop_calls == 2

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["provider_lookup", "provider_offer"])
@pytest.mark.parametrize("replace_runtime", [False, True])
@pytest.mark.parametrize("owner", ["doorbell", "home_call"])
def test_window_close_cancels_only_its_inflight_offer(monkeypatch, stage, replace_runtime, owner):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()
        tasks = []

        class BlockingProvider(_FakeWebRTCProvider):
            async def async_handle_async_webrtc_offer(self, camera, offer, session_id, send):
                self.offer_sources.append(await camera.stream_source())
                if stage == "provider_offer":
                    started.set()
                    await release.wait()
                send({"type": "answer", "sdp": "v=0\r\n"})

        entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
        old = entry.runtime_data
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace(async_create_task=lambda coro: _record_task(tasks, coro))
        provider = BlockingProvider()
        _stub_rtsp_ready(camera)

        async def lookup(*_):
            if stage == "provider_lookup":
                started.set()
                await release.wait()
            return provider

        monkeypatch.setattr(camera_module, "_async_get_supported_webrtc_provider", lookup)
        messages = []
        handler = (camera.async_handle_home_call_webrtc_offer if owner == "home_call"
                   else camera.async_handle_async_webrtc_offer)
        sdp = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=recvonly\r\n"
        await camera.async_on_webrtc_candidate("closing", "candidate")
        offer = asyncio.create_task(handler(sdp, "closing", messages.append))
        try:
            await asyncio.wait_for(started.wait(), 1)
            if replace_runtime:
                entry.runtime_data = _FakeRuntimeData()
            camera.close_webrtc_session("closing")
            camera.close_webrtc_session("closing")
            await asyncio.wait_for(asyncio.gather(*tasks), 1)
            release.set()
            assert offer.cancelled()
            assert not camera._webrtc_session_ids()
            assert not camera._webrtc_sessions.candidates
            assert not camera._webrtc_sessions.offers
            assert messages == []
            if replace_runtime:
                assert old.api.stop_calls == entry.runtime_data.api.stop_calls == 0
                assert old.api.home_call_stop_calls == entry.runtime_data.api.home_call_stop_calls == 0
            else:
                await handler(sdp, "reopened", messages.append)
                assert camera._webrtc_session_ids() == ["reopened"]
                camera.close_webrtc_session("closing")
                await asyncio.gather(*tasks)
                assert camera._webrtc_session_ids() == ["reopened"]
        finally:
            offer.cancel()
            await asyncio.gather(offer, return_exceptions=True)
            await camera.async_will_remove_from_hass()

    asyncio.run(run())


@pytest.mark.parametrize("stage", ["provider_lookup", "provider_offer"])
@pytest.mark.parametrize("replace_runtime", [False, True])
def test_remove_cancels_inflight_webrtc_offer(monkeypatch, stage, replace_runtime):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        class BlockingProvider(_FakeWebRTCProvider):
            async def async_handle_async_webrtc_offer(self, camera, offer, session_id, send):
                self.offer_sources.append(await camera.stream_source())
                started.set()
                await release.wait()
                send({"type": "answer", "sdp": "v=0\r\n"})

        entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
        old = entry.runtime_data
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace(async_create_task=asyncio.create_task)
        provider = BlockingProvider()
        _stub_rtsp_ready(camera)

        async def lookup(*_):
            if stage == "provider_lookup":
                started.set()
                await release.wait()
            return provider

        monkeypatch.setattr(camera_module, "_async_get_supported_webrtc_provider", lookup)
        messages = []
        sdp = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=sendrecv\r\n"
        await camera.async_on_webrtc_candidate("inflight", "candidate")
        offer = asyncio.create_task(camera.async_handle_async_webrtc_offer(
            sdp, "inflight", messages.append,
        ))
        try:
            await asyncio.wait_for(started.wait(), 1)
            if replace_runtime:
                entry.runtime_data = _FakeRuntimeData()
            await asyncio.wait_for(camera.async_will_remove_from_hass(), 1)
            assert offer.done()
            assert offer.cancelled()
            release.set()
            await asyncio.sleep(0)
            assert not camera._webrtc_session_ids()
            assert not camera._webrtc_sessions.candidates
            assert not camera._background_tasks._tasks
            assert messages == []
            assert provider.closed == (["inflight"] if stage == "provider_offer" else [])
            if replace_runtime:
                assert old.api.stop_calls == entry.runtime_data.api.stop_calls == 0
            await camera.async_handle_async_webrtc_offer(sdp, "late", messages.append)
            assert _webrtc_message_value(messages[0], "type") == "error"
            assert not camera._webrtc_session_ids()
        finally:
            offer.cancel()
            await asyncio.gather(offer, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("replace_runtime", [False, True])
def test_remove_cleans_up_inflight_home_call_start(replace_runtime, monkeypatch):
    async def run():
        started = asyncio.Event()

        class BlockingApi(_FakeApi):
            async def async_start_home_call(self, duration_seconds=None):
                self.home_call_start_calls.append(duration_seconds)
                started.set()
                await asyncio.Future()

        old = _FakeRuntimeData(api=BlockingApi())
        entry = _FakeEntry(runtime_data=old)
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace()
        async def provider(*_args):
            return _FakeWebRTCProvider()
        monkeypatch.setattr(camera_module, "_async_get_supported_webrtc_provider", provider)
        messages = []
        offer = asyncio.create_task(camera.async_handle_home_call_webrtc_offer(
            "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=sendrecv\r\n",
            "home-start", messages.append, duration_seconds=30,
        ))
        try:
            await asyncio.wait_for(started.wait(), 1)
            if replace_runtime:
                entry.runtime_data = _FakeRuntimeData()
            await asyncio.wait_for(camera.async_will_remove_from_hass(), 1)
            assert offer.cancelled()
            assert old.api.home_call_stop_calls == (0 if replace_runtime else 1)
            assert not camera._webrtc_session_ids()
            assert not camera._background_tasks._tasks
            assert messages == []
        finally:
            offer.cancel()
            await asyncio.gather(offer, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("trigger", ["snapshot", "metrics"])
def test_home_call_reconciliation_waits_for_native_start(monkeypatch, trigger):
    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        class Api(_FakeApi):
            running = False

            async def async_start_home_call(self, duration_seconds=None):
                started.set()
                await release.wait()
                self.running = True
                return await super().async_start_home_call(duration_seconds)

            async def async_home_call_status(self):
                status = await super().async_home_call_status()
                return {**status, "running": self.running, "active": self.running,
                        "answered": self.running, "rtp_proxy": self.running}

        api = Api()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace()
        provider = _FakeWebRTCProvider()
        _install_fake_webrtc_provider(monkeypatch, provider)
        _stub_rtsp_ready(camera)
        offer = asyncio.create_task(camera.async_handle_home_call_webrtc_offer(
            "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=recvonly\r\n",
            "starting", lambda _: None,
        ))
        tasks = [offer]
        try:
            await asyncio.wait_for(started.wait(), 1)
            reconcile = asyncio.create_task(
                camera._async_close_finished_home_call_sessions() if trigger == "snapshot"
                else camera._async_reconcile_local_sessions()
            )
            tasks.append(reconcile)
            await asyncio.sleep(0)
            assert api.home_call_status_calls == 0
            assert not reconcile.done()
            assert "starting" in camera._webrtc_sessions.active
            release.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 1)
            assert camera._webrtc_sessions.active["starting"].ready
            assert provider.closed == []
            assert api.home_call_stop_calls == 0
            await camera._async_close_webrtc_session("starting")
            assert provider.closed == ["starting"]
            assert api.home_call_stop_calls == 1
        finally:
            release.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(run())


def test_home_call_start_waits_for_pending_idle_reconciliation(monkeypatch):
    async def run():
        status_started, release, lookup = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Api(_FakeApi):
            async def async_home_call_status(self):
                if not status_started.is_set():
                    status_started.set()
                    await release.wait()
                    return {"available": True, "running": False, "active": False}
                return await super().async_home_call_status()

        api = Api()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace()
        provider = _FakeWebRTCProvider()

        async def find_provider(*_):
            lookup.set()
            return provider

        monkeypatch.setattr(camera_module, "_async_get_supported_webrtc_provider", find_provider)
        _stub_rtsp_ready(camera)
        camera._webrtc_sessions.active["old"] = _ProviderWebRTCSession(
            provider=provider, owner="home_call", send_message=lambda _: None,
            wants_audio=True, wants_backchannel=False,
            resource_id="home_call:entry-1", ready=True,
        )
        reconcile = asyncio.create_task(camera._async_close_finished_home_call_sessions())
        tasks = [reconcile]
        try:
            await asyncio.wait_for(status_started.wait(), 1)
            offer = asyncio.create_task(camera.async_handle_home_call_webrtc_offer(
                "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=recvonly\r\n",
                "new", lambda _: None,
            ))
            tasks.append(offer)
            await asyncio.wait_for(lookup.wait(), 1)
            assert api.home_call_start_calls == []
            release.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 1)
            assert camera._webrtc_session_ids() == ["new"]
            assert camera._webrtc_sessions.active["new"].ready
            assert provider.closed == ["old"]
            assert api.home_call_stop_calls == 0
            await camera._async_close_webrtc_session("new")
            assert api.home_call_stop_calls == 1
        finally:
            release.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("owner", ["doorbell", "home_call"])
def test_cancelled_offer_cleans_up_without_entity_removal(monkeypatch, owner):
    async def run():
        started = asyncio.Event()

        class BlockingProvider(_FakeWebRTCProvider):
            async def async_handle_async_webrtc_offer(self, camera, offer, session_id, send):
                self.offer_sources.append(await camera.stream_source())
                started.set()
                await asyncio.Future()

        entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace()
        provider = BlockingProvider()
        _install_fake_webrtc_provider(monkeypatch, provider)
        _stub_rtsp_ready(camera)
        messages = []
        handler = (
            camera.async_handle_home_call_webrtc_offer if owner == "home_call"
            else camera.async_handle_async_webrtc_offer
        )
        offer = asyncio.create_task(handler(
            "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=sendrecv\r\n",
            "cancelled", messages.append,
        ))
        try:
            await asyncio.wait_for(started.wait(), 1)
        finally:
            offer.cancel()
            await asyncio.gather(offer, return_exceptions=True)
        assert offer.cancelled()
        assert not camera._background_tasks._tasks
        assert not camera._webrtc_session_ids()
        assert provider.closed == ["cancelled"]
        assert messages == []
        if owner == "home_call":
            assert entry.runtime_data.api.home_call_stop_calls == 1
        else:
            assert entry.runtime_data.api.stop_calls == 1

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["cancel", "ha_error", "exception"])
def test_failed_second_home_call_preserves_existing_session(monkeypatch, failure):
    async def run():
        started = asyncio.Event()

        class Provider(_FakeWebRTCProvider):
            async def async_handle_async_webrtc_offer(self, camera, offer, session_id, send):
                self.offer_sources.append(await camera.stream_source())
                if session_id == "second":
                    started.set()
                    if failure == "cancel":
                        await asyncio.Future()
                    if failure == "ha_error":
                        raise HomeAssistantError("failed")
                    raise RuntimeError("failed")
                send({"type": "answer", "sdp": "v=0\r\n"})

        entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace()
        provider = Provider()
        _install_fake_webrtc_provider(monkeypatch, provider)
        _stub_rtsp_ready(camera)
        sdp = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=recvonly\r\n"
        await camera.async_handle_home_call_webrtc_offer(sdp, "first", lambda _: None)
        offer = asyncio.create_task(camera.async_handle_home_call_webrtc_offer(
            sdp, "second", lambda _: None,
        ))
        try:
            await asyncio.wait_for(started.wait(), 1)
        finally:
            if failure == "cancel":
                offer.cancel()
            await asyncio.gather(offer, return_exceptions=True)
        assert camera._webrtc_session_ids() == ["first"]
        assert entry.runtime_data.api.home_call_stop_calls == 0
        await camera._async_close_webrtc_session("first")
        assert entry.runtime_data.api.home_call_stop_calls == 1

    asyncio.run(run())


def test_repeated_watchdog_samples_do_not_spawn_duplicate_camera_cleanup() -> None:
    async def run():
        entry = _FakeEntry()
        camera = C300XDoorbellCamera(entry)
        entry.runtime_data.agent_cpu_watchdog.tripped = True
        gate = asyncio.Event()
        tasks, closes = [], []
        camera.hass = SimpleNamespace(async_create_task=lambda coro: _record_task(tasks, coro))
        camera._webrtc_sessions.active["s"] = _ready_doorbell_session()

        async def close(session_id, **kwargs):
            closes.append(kwargs)
            await gate.wait()
            camera._webrtc_sessions.active.pop(session_id)

        camera._async_close_webrtc_session = close
        for _ in range(3):
            media_watchdog.handle_agent_cpu_metrics_changed(camera, entry.entry_id)
        assert len(tasks) == 1
        gate.set()
        await asyncio.gather(*tasks)
        assert len(closes) == 1
        assert closes[0]["stop_media"] is False
        assert entry.runtime_data.api.reload_gui_calls == 0
        await camera._background_tasks.close()

    asyncio.run(run())


def test_doorbell_camera_remove_hangs_up_active_ring_call() -> None:
    api = _FakeApi()
    runtime_data = _FakeRuntimeData(api=api)
    entry = _FakeEntry(runtime_data=runtime_data)
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    camera._webrtc_sessions.active["ring-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
        ring_call=True,
    )

    asyncio.run(camera.async_will_remove_from_hass())

    assert api.hangup_calls == 1
    assert camera._webrtc_session_ids() == []


def test_doorbell_camera_failed_offer_without_registered_session_stops_owned_media() -> None:
    api = _FakeApi()
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    stream_context = _ProviderWebRTCStreamContext(
        owner="doorbell",
        session_id="missing-session",
        wants_audio=True,
        wants_backchannel=False,
        media_started=True,
        resource_id="doorbell:entry-1:audio",
    )

    asyncio.run(
        camera._async_cleanup_failed_provider_offer(
            "missing-session",
            owner="doorbell",
            stream_context=stream_context,
        )
    )

    assert api.stop_calls == 1


def test_doorbell_camera_closing_last_webrtc_session_drains_provider_before_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _DrainingApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.clients = [2, 1, 0]

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            clients = self.clients.pop(0)
            events.append(f"status:{clients}")
            status["bridge"] = {**status["bridge"], "clients": clients}
            return status

        async def async_stop_doorbell_video(self) -> dict[str, Any]:
            events.append("stop")
            return await super().async_stop_doorbell_video()

    class _RecordingProvider(_FakeWebRTCProvider):
        def async_close_session(self, session_id: str) -> None:
            events.append(f"close:{session_id}")
            super().async_close_session(session_id)

    monkeypatch.setattr(
        camera_module,
        "WEBRTC_PROVIDER_CLOSE_DRAIN_INTERVAL_SECONDS",
        0,
    )

    api = _DrainingApi()
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _RecordingProvider()
    camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
    )

    asyncio.run(camera._async_close_webrtc_session("doorbell-session"))

    assert events == [
        "close:doorbell-session",
        "status:2",
        "status:1",
        "status:0",
        "stop",
    ]
    assert provider.closed == ["doorbell-session"]
    assert api.stop_calls == 1


def test_doorbell_camera_closing_last_resource_session_ignores_unrelated_stale_session() -> None:
    api = _FakeApi()
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
    )
    camera._webrtc_sessions.active["stale-home-call-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="home_call",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="home_call:entry-1",
        ready=False,
    )

    asyncio.run(camera._async_close_webrtc_session("doorbell-session"))

    assert provider.closed == ["doorbell-session"]
    assert api.stop_calls == 1
    assert api.home_call_stop_calls == 0
    assert camera._webrtc_session_ids() == ["stale-home-call-session"]


def test_doorbell_camera_provider_offer_uses_backchannel_for_talkback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    offer = (
        "v=0\r\n"
        "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=recvonly\r\n"
        "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
        "a=sendrecv\r\n"
    )

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            offer,
            "session-talkback",
            lambda _message: None,
        )
    )

    assert camera._webrtc_sessions.active["session-talkback"].wants_audio is True
    assert camera._webrtc_sessions.active["session-talkback"].wants_backchannel is True
    assert provider.offer_sources == [
        "rtsp://127.0.0.1:6554/doorbell"
    ]
    assert provider.support_sources == ["rtsp://127.0.0.1:6554/doorbell"]


def test_doorbell_camera_provider_offer_omits_backchannel_without_microphone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    offer = (
        "v=0\r\n"
        "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=recvonly\r\n"
        "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
        "a=recvonly\r\n"
    )

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            offer,
            "session-listen",
            lambda _message: None,
        )
    )

    session = camera._webrtc_sessions.active["session-listen"]
    assert session.wants_audio is True
    assert session.wants_backchannel is False
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell"]
    assert provider.support_sources == ["rtsp://127.0.0.1:6554/doorbell"]


@pytest.mark.parametrize("close_before_microphone", [True, False])
def test_native_camera_microphone_reconnect_and_repeated_close(
    monkeypatch, close_before_microphone,
) -> None:
    """HA replaces the listening session on the first microphone activation."""
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    tasks = []
    camera.hass = SimpleNamespace(
        async_create_task=lambda coro, **_: _record_task(tasks, coro),
    )
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)
    messages = []
    listen_offer = (
        "v=0\r\n"
        "m=audio 9 UDP/TLS/RTP/SAVPF 111 0 8\r\n"
        "a=recvonly\r\n"
        "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=recvonly\r\n"
    )
    microphone_offer = listen_offer.replace(
        "a=recvonly", "a=sendrecv", 1,
    )

    async def run() -> None:
        for index in range(2):
            listen_id = f"native-listen-{index}"
            microphone_id = f"native-microphone-{index}"
            await camera.async_handle_async_webrtc_offer(
                listen_offer, listen_id, messages.append,
            )
            assert not camera._webrtc_sessions.active[listen_id].wants_backchannel
            camera.close_webrtc_session(listen_id)
            if close_before_microphone:
                await asyncio.gather(*tasks)
                assert camera._webrtc_session_ids() == []
            await camera.async_handle_async_webrtc_offer(
                microphone_offer, microphone_id, messages.append,
            )
            assert camera._webrtc_sessions.active[microphone_id].wants_backchannel
            await asyncio.gather(*tasks)
            assert camera._webrtc_session_ids() == [microphone_id]
            await camera.async_on_webrtc_candidate(microphone_id, "candidate")
            camera.close_webrtc_session(microphone_id)
            await asyncio.gather(*tasks)
            assert camera._webrtc_session_ids() == []
        await camera._background_tasks.close()

    asyncio.run(run())
    # Listen and talk offers open one source, and the running go2rtc producer
    # still reports it: go2rtc 1.9.14/1.9.15 cut `#...` off a running RTSP
    # producer's URL, and HA re-adds the stream (a second agent connection)
    # when no producer reports stream_source exactly. go2rtc asks for the
    # backchannel without a fragment (Backchannel defaults to true).
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell"] * 4
    assert all(source == source.partition("#")[0] for source in provider.offer_sources)
    assert provider.closed == [
        "native-listen-0", "native-microphone-0",
        "native-listen-1", "native-microphone-1",
    ]
    assert provider.candidates == [
        ("native-microphone-0", "candidate"),
        ("native-microphone-1", "candidate"),
    ]
    assert len(messages) == 4
    assert all(_webrtc_message_value(message, "type") == "answer" for message in messages)
    # RTSP disconnect handles on-demand stop; no late API stop may kill its replacement.
    assert entry.runtime_data.api.stop_calls == 0
    assert entry.runtime_data.api.hangup_calls == 0


def test_doorbell_camera_initial_refresh_sets_idle_stream_action() -> None:
    class _IdleApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {
                "available": True,
                "window_available": False,
                "media_owner": "idle",
                "stream_path": "/doorbell-video",
                "audio_stream_path": "/doorbell",
                "recorder_stream_path": "/doorbell-recorder",
                "bridge": {
                    "clients": 0,
                    "media_owner": "idle",
                    "running": True,
                    "audio_codec": "PCMU/8000",
                    "talkback_supported": True,
                    "talkback_running": True,
                    "talkback_payload_type": 97,
                    "talkback_codec": "speex/8000",
                },
            }

    class _FakeBus:
        def async_listen(self, *_args: Any):
            return lambda: None

    class _FakeHass:
        bus = _FakeBus()
        data: dict[str, Any] = {}

    entry = _FakeEntry()
    entry.runtime_data.api = _IdleApi()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = _FakeHass()  # type: ignore[assignment]
    camera.async_on_remove = lambda _remove: None  # type: ignore[method-assign]
    camera.async_write_ha_state = lambda: None  # type: ignore[method-assign]

    asyncio.run(camera.async_added_to_hass())

    assert camera._last_media_state is MediaState.IDLE
    assert camera._last_media_decision.primary_action == "start_stream"
    assert camera.extra_state_attributes["media_primary_action"] == "start_stream"


def test_doorbell_camera_publishes_live_media_facts_for_diagnostics() -> None:
    """The agent pushes diagnostics only on writes, so nothing refreshes the
    media half of that snapshot when a call ends and the agent-diagnostics
    sensor latches the finished call. The camera's live bridge view -- the same
    one the card renders -- is mirrored to runtime_data to keep it honest."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._bridge_status = {
        "media_owner": "agent",
        "call_active": True,
        "media_active": True,
        "clients": 1,
    }

    camera._refresh_derived_media_state()

    assert entry.runtime_data.diagnostics.agent_media_facts["video_call_active"] is True
    assert entry.runtime_data.diagnostics.agent_media_facts["video_clients"] == 1

    camera._clear_video_window()

    assert (
        entry.runtime_data.diagnostics.agent_media_facts["video_call_active"] is False
    )
    assert (
        entry.runtime_data.diagnostics.agent_media_facts["video_bridge_media_active"]
        is False
    )
    assert (
        entry.runtime_data.diagnostics.agent_media_facts["video_media_owner"] == "idle"
    )
    assert entry.runtime_data.diagnostics.agent_media_facts["video_clients"] == 0


def test_doorbell_camera_publishes_ring_media_facts_from_event_bridge() -> None:
    """Push-event bridges carry fewer keys than the status endpoint; the owner
    has to fill the gaps so an omitted key cannot keep a finished call alive."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._apply_event_media_facts(
        {
            "media_owner": "ring",
            "bridge": {
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
                "clients": 1,
            },
        }
    )

    camera._refresh_derived_media_state()

    facts = entry.runtime_data.diagnostics.agent_media_facts
    assert facts["ring_call_active"] is True
    assert facts["ring_media_active"] is True
    # Not carried by the event payload: inferred from the owner, never latched.
    assert facts["video_call_active"] is False
    assert facts["home_call_active"] is False


def test_on_demand_view_event_does_not_keep_the_closed_window_flags() -> None:
    """The view event's bridge has no call_active/media_active. Merged over the
    previous closed window's False values, they turned HA's own live view into
    "rtsp_busy" (close other viewers) until the next status read."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._bridge_status = {"talkback_supported": True}
    camera._clear_video_window()
    # The doorbell_view_requested payload's media part, as event_payload.c sends it.
    camera._apply_event_media_facts({
        "media_owner": "agent",
        "external_media_active": False,
        "bridge": {
            "media_owner": "agent",
            "external_media_active": False,
            "external_owner": None,
            "ring_call_active": False,
            "ring_media_active": False,
            "unanswered_ring_call": False,
            "clients": 1,
            "max_clients": 1,
        },
    })
    camera._refresh_derived_media_state()

    facts = entry.runtime_data.diagnostics.agent_media_facts
    assert facts["video_bridge_media_active"] is True
    assert _agent_diagnostics_status(facts) == "doorbell_media_active"
    assert "call_active" not in camera._bridge_status
    assert camera._bridge_status["talkback_supported"] is True


def test_doorbell_camera_closed_event_clears_stale_ring_facts() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]
    camera._video_owner = "ring"
    camera._video_window_available = True
    camera._attr_is_streaming = True
    camera._bridge_status = {
        "media_owner": "ring",
        "media_active": True,
        "ring_call_active": True,
        "ring_media_active": True,
        "ring_audio_active": True,
        "ring_answer_requested": True,
        "ring_answered": True,
        "ring_hangup_requested": True,
        "unanswered_ring_call": True,
        "call_active": True,
        "clients": 1,
    }

    camera._clear_video_window()

    assert camera._last_media_state is MediaState.IDLE
    assert camera._last_media_decision.primary_action == "start_stream"
    assert camera._bridge_status["ring_audio_active"] is False
    assert camera._bridge_status["ring_answered"] is False
    assert camera._bridge_status["unanswered_ring_call"] is False
    assert camera._bridge_status["clients"] == 0


def test_doorbell_camera_registers_explicit_stop_hook() -> None:
    class _Bus:
        def async_listen(self, *_args: Any, **_kwargs: Any) -> Any:
            return lambda: None

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace(bus=_Bus(), data={})
    camera.async_on_remove = lambda _remove: None  # type: ignore[method-assign]
    camera.async_write_ha_state = lambda: None  # type: ignore[method-assign]

    asyncio.run(camera.async_added_to_hass())

    assert entry.runtime_data.resources.prepare_doorbell_video_stop is not None


def test_doorbell_camera_webrtc_stream_url_does_not_pre_warm_video_call_path() -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    source = camera._build_stream_url(audio=False)

    assert source == "rtsp://127.0.0.1:6554/doorbell-video"
    assert entry.runtime_data.api.activate_calls == []


@pytest.mark.parametrize("ring", [False, True])
def test_notification_hls_then_webrtc_shares_the_camera(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, ring: bool,
) -> None:
    caplog.set_level("DEBUG", logger=camera_module.__name__)

    class _NotificationApi(_FakeApi):
        clients = int(ring)  # A wall tablet is already watching the ring.

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            owner = "ring" if ring else "agent" if self.clients else "idle"
            status["bridge"].update(
                media_owner=owner, clients=self.clients, max_clients=3 if self.clients else 1,
                media_active=bool(self.clients), ring_preview_sharing=bool(self.clients),
                ring_call_active=ring, ring_media_active=ring, unanswered_ring_call=ring,
                audio_enabled=not ring,
            )
            return status

    api = _NotificationApi()
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"}, runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace(async_create_task=asyncio.create_task)
    monkeypatch.setattr(camera, "async_write_ha_state", lambda: None)
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)
    expected = "rtsp://127.0.0.1:6554/doorbell" + ("-video" if ring else "")

    async def run() -> None:
        assert await camera.stream_source() == expected
        api.clients += 1
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n"
            "m=audio 9 UDP/TLS/RTP/SAVPF 0\r\na=recvonly\r\n",
            "notification", lambda _message: None,
        )

    asyncio.run(run())
    assert provider.offer_sources == provider.support_sources == [expected]
    source_log, = [line for line in caplog.messages if "event=provider_stream_source " in line]
    assert "media_started=False" in source_log
    assert api.activate_calls == ([] if ring else [True])
    assert not api.stop_calls and not api.hangup_calls


def test_failed_webrtc_offer_joining_hls_leaves_the_hls_stream_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _HlsApi(_FakeApi):
        clients = 0

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["bridge"].update(
                media_owner="agent" if self.clients else "idle", clients=self.clients,
                max_clients=3 if self.clients else 1, media_active=bool(self.clients),
                ring_preview_sharing=bool(self.clients), audio_enabled=True,
            )
            return status

    class _ErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self, camera: C300XDoorbellCamera, offer_sdp: str, session_id: str, send_message: Any,
        ) -> None:
            self.offer_sources.append(await camera.stream_source())
            send_message(camera_module.WebRTCError("go2rtc_offer_failed", "boom"))

    api = _HlsApi()
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"}, runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace(async_create_task=asyncio.create_task)
    monkeypatch.setattr(camera, "async_write_ha_state", lambda: None)
    provider = _ErrorWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)
    sent_messages: list[Any] = []

    async def run() -> None:
        assert await camera.stream_source() == "rtsp://127.0.0.1:6554/doorbell"  # HLS
        api.clients += 1
        await camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n",
            "session-joined-error", sent_messages.append,
        )

    asyncio.run(run())
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell"]
    assert api.activate_calls == [True]
    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["session-joined-error"]
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "go2rtc_offer_failed"
    ]
    # The joiner did not start the view, so it does not end the HLS viewer's stream.
    assert api.stop_calls == 0


def test_doorbell_camera_stream_source_works_with_smartphone_forwarding() -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    entry.runtime_data.event_state.smartphone_forwarding_mode = "enabled"
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> str:
        return await camera.stream_source()

    source = asyncio.run(_run())

    assert source == "rtsp://127.0.0.1:6554/doorbell"
    assert entry.runtime_data.api.activate_calls == [True]
    assert entry.runtime_data.event_state.smartphone_forwarding_mode == "enabled"


def test_doorbell_camera_audio_stream_source_uses_audio_video_path() -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> str:
        return await camera._async_prepare_rtsp_stream(audio=True)

    source = asyncio.run(_run())

    assert source == "rtsp://127.0.0.1:6554/doorbell"
    assert entry.runtime_data.api.activate_calls == [True]


def test_doorbell_camera_provider_video_only_offer_uses_on_demand_audio_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _IdleApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            if self.activate_calls:
                status["bridge"].update(
                    picture_controls_supported=True,
                    picture_controls_scope="ring_and_on_demand",
                )
                return status
            status["media_owner"] = "idle"
            status["window_available"] = False
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "idle",
                "clients": 0,
                "max_clients": 1,
            }
            return status

    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=_IdleApi()),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    published = []
    monkeypatch.setattr(camera, "async_write_ha_state",
                        lambda: published.append(camera.extra_state_attributes))
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    offer = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n"

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            offer,
            "entity-video-only",
            lambda _message: None,
        )
    )

    session = camera._webrtc_sessions.active["entity-video-only"]
    assert session.wants_audio is False
    assert session.wants_backchannel is False
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell"]
    assert provider.support_sources == ["rtsp://127.0.0.1:6554/doorbell"]
    assert entry.runtime_data.api.activate_calls == [True]
    assert published[-1]["picture_controls_scope"] == "ring_and_on_demand"


def test_doorbell_camera_uses_active_ring_media_without_on_demand_activation() -> None:
    class _RingApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "ring"
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
            }
            return status

    api = _RingApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> str:
        return await camera._async_prepare_rtsp_stream(audio=True)

    source = asyncio.run(_run())

    assert source == "rtsp://127.0.0.1:6554/doorbell-video"
    assert api.activate_calls == []


def test_doorbell_camera_waits_for_ring_call_after_external_event(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(camera_module, "RING_CALL_WAIT_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(camera_module, "RING_CALL_WAIT_TIMEOUT_SECONDS", 0.1)

    class _DelayedRingApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.status_calls = 0

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            self.status_calls += 1
            status = await super().async_doorbell_video_status()
            if self.status_calls == 1:
                status["external_media_active"] = True
                status["bridge"] = {
                    **status["bridge"],
                    "external_media_active": True,
                    "external_owner": "external_media",
                }
                return status
            status["media_owner"] = "ring"
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": False,
            }
            return status

    api = _DelayedRingApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> str:
        return await camera._async_prepare_rtsp_stream(audio=True)

    source = asyncio.run(_run())

    assert source == "rtsp://127.0.0.1:6554/doorbell-video"
    assert api.status_calls == 2
    assert api.activate_calls == []


def test_doorbell_camera_on_demand_clears_finished_home_call_without_local_session() -> None:
    class _IdleAfterHomeCallApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            active = bool(self.activate_calls)
            status["media_owner"] = "agent" if active else "idle"
            status["window_available"] = active
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "agent" if active else "idle",
                "home_call_running": False,
                "home_call_active": False,
                "home_call_answered": False,
                "clients": 0,
            }
            return status

        async def async_home_call_status(self) -> dict[str, Any]:
            self.home_call_status_calls += 1
            return {
                "available": True,
                "running": False,
                "active": False,
                "answered": False,
                "rtp_proxy": False,
                "target_audio_port": 0,
                "rtp_packets": 9,
                "rtcp_packets": 2,
            }

    api = _IdleAfterHomeCallApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera._video_owner = "home_call"
    camera._bridge_status = {
        "media_owner": "home_call",
        "home_call_running": True,
        "home_call_active": True,
        "home_call_answered": True,
    }
    _stub_rtsp_ready(camera)

    stream_url = asyncio.run(camera._async_prepare_rtsp_stream(audio=False))

    assert stream_url == "rtsp://127.0.0.1:6554/doorbell-video"
    assert api.home_call_status_calls == 1
    assert api.activate_calls == [False]
    assert camera.extra_state_attributes["video_owner"] == "agent"
    assert camera._bridge_status["home_call_active"] is False


def test_doorbell_camera_on_demand_blocks_active_home_call_without_local_session() -> None:
    class _ActiveHomeCallApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "home_call"
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "home_call",
                "home_call_running": True,
                "home_call_active": True,
                "home_call_answered": True,
                "clients": 0,
            }
            return status

    api = _ActiveHomeCallApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera._video_owner = "home_call"
    camera._bridge_status = {
        "media_owner": "home_call",
        "home_call_running": True,
        "home_call_active": True,
        "home_call_answered": True,
    }
    _stub_rtsp_ready(camera)

    with pytest.raises(HomeAssistantError, match="home_call_active"):
        asyncio.run(camera._async_prepare_rtsp_stream(audio=False))

    assert api.home_call_status_calls == 1
    assert api.activate_calls == []
    assert camera.extra_state_attributes["last_video_block_reason"] == "home_call_active"


def test_doorbell_camera_refresh_video_status_or_none_suppresses_errors() -> None:
    class _FailingApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            raise RuntimeError("offline")

    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=_FailingApi()))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    status = asyncio.run(camera._async_refresh_video_status_or_none())

    assert status is None


def test_doorbell_camera_ring_webrtc_offers_share_one_rtsp_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_messages: list[Any] = []
    ready_urls: list[str] = []
    peers: list[Any] = []

    class _SharedRingApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.answered = False

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "ring"
            status["window_available"] = True
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
                "ring_audio_active": self.answered,
                "ring_answer_requested": self.answered,
                "ring_answered": self.answered,
                "unanswered_ring_call": not self.answered,
                "clients": 1 if self.answered else 0,
                "max_clients": 4,
                "ring_preview_sharing": True,
            }
            return status

    class _FakeHass:
        def async_create_task(self, coro: Any) -> asyncio.Task:
            return asyncio.create_task(coro)

    class _RelayTrack:
        def __init__(self, track: Any) -> None:
            self.kind = track.kind
            self._track = track
            self.stopped = False

        def stop(self) -> None:
            self.stopped = True

    class _MediaRelay:
        def subscribe(self, track: Any) -> _RelayTrack:
            return _RelayTrack(track)

    class _VideoTrack:
        kind = "video"

        async def next_timestamp(self) -> tuple[int, str]:
            return 1, "1/90000"

        def stop(self) -> None:
            return None

    class _AudioTrack:
        kind = "audio"

        def stop(self) -> None:
            return None

    class _Peer:
        connectionState = "new"
        iceGatheringState = "complete"

        def __init__(self, configuration: Any) -> None:
            self.configuration = configuration
            self.remoteDescription = None
            self.localDescription = SimpleNamespace(sdp="v=0\r\n", type="answer")
            self.tracks: list[Any] = []
            self.handlers: dict[str, Any] = {}
            self.closed = False
            peers.append(self)

        def on(self, event: str) -> Any:
            def _decorator(func: Any) -> Any:
                self.handlers[event] = func
                return func

            return _decorator

        def addTrack(self, track: Any) -> None:  # noqa: N802
            self.tracks.append(track)

        def getTransceivers(self) -> list[Any]:  # noqa: N802
            return []

        async def setRemoteDescription(self, description: Any) -> None:  # noqa: N802
            self.remoteDescription = description

        async def createAnswer(self) -> Any:  # noqa: N802
            return SimpleNamespace(sdp="v=0\r\n", type="answer")

        async def setLocalDescription(self, answer: Any) -> None:  # noqa: N802
            self.localDescription = answer

        async def close(self) -> None:
            self.closed = True

    api = _SharedRingApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = _FakeHass()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera, ready_urls)

    preview_offer = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n"
    answered_offer = (
        "v=0\r\n"
        "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=recvonly\r\n"
        "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
        "a=sendrecv\r\n"
    )

    async def _run() -> None:
        for browser_index in range(4):
            await camera.async_handle_async_webrtc_offer(
                preview_offer,
                f"ring-preview-browser-{browser_index}",
                sent_messages.append,
            )
        api.answered = True
        await camera.async_handle_async_webrtc_offer(
            answered_offer,
            "ring-answer-browser",
            sent_messages.append,
        )

    asyncio.run(_run())

    preview_session_ids = [
        f"ring-preview-browser-{browser_index}" for browser_index in range(4)
    ]
    answer_session = camera._webrtc_sessions.active["ring-answer-browser"]
    assert list(camera._webrtc_sessions.active) == [
        *preview_session_ids,
        "ring-answer-browser",
    ]
    assert answer_session.resource_id == "ring:entry-1"
    assert answer_session.wants_audio is True
    assert answer_session.ready is True
    assert camera._active_local_media_sessions() == 1
    assert provider.closed == []
    assert provider.offer_sources[-1] == "rtsp://127.0.0.1:6554/doorbell"
    assert provider.support_sources[-1] == "rtsp://127.0.0.1:6554/doorbell"
    assert len(provider.offers) == 5
    assert [session_id for session_id, _offer in provider.offers[:4]] == preview_session_ids
    closed_messages = [
        message
        for message in sent_messages
        if _webrtc_message_value(message, "type") == "closed"
    ]
    assert closed_messages == []
    assert api.activate_calls == []
    assert ready_urls == [
        *(["rtsp://127.0.0.1:6554/doorbell-video"] * 4),
        "rtsp://127.0.0.1:6554/doorbell",
    ]
    assert not any(
        _webrtc_message_value(message, "type") == "error"
        for message in sent_messages
    )


def test_ring_answer_audio_keeps_passive_preview_registered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _RingApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.answered = False

        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "ring"
            status["window_available"] = True
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
                "ring_audio_active": self.answered,
                "ring_answer_requested": self.answered,
                "ring_answered": self.answered,
                "unanswered_ring_call": not self.answered,
                "clients": 0,
                "max_clients": 2,
                "ring_preview_sharing": True,
            }
            return status

    class _RecordingProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            events.append(f"offer-start:{session_id}")
            await super().async_handle_async_webrtc_offer(
                camera,
                offer_sdp,
                session_id,
                send_message,
            )

        def async_close_session(self, session_id: str) -> None:
            events.append(f"close:{session_id}")
            super().async_close_session(session_id)

    api = _RingApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _RecordingProvider()
    messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    preview_offer = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n"
    answered_offer = (
        "v=0\r\n"
        "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=recvonly\r\n"
        "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
        "a=sendrecv\r\n"
    )

    async def _run() -> None:
        await camera.async_handle_async_webrtc_offer(
            preview_offer,
            "ring-preview-browser",
            messages.append,
        )
        api.answered = True
        await camera.async_handle_async_webrtc_offer(
            answered_offer,
            "ring-answer-browser",
            messages.append,
        )

    asyncio.run(_run())

    assert events == [
        "offer-start:ring-preview-browser",
        "offer-start:ring-answer-browser",
    ]
    assert list(camera._webrtc_sessions.active) == [
        "ring-preview-browser",
        "ring-answer-browser",
    ]
    assert provider.closed == []
    assert provider.offer_sources[-1] == "rtsp://127.0.0.1:6554/doorbell"
    assert api.hangup_calls == 0
    assert api.stop_calls == 0
    closed_messages = [
        message
        for message in messages
        if _webrtc_message_value(message, "type") == "closed"
    ]
    assert closed_messages == []


def test_ring_preview_provider_exception_after_stream_source_keeps_ring_media(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _RingApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "ring"
            status["window_available"] = True
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
                "ring_audio_active": False,
                "ring_answer_requested": False,
                "ring_answered": False,
                "unanswered_ring_call": True,
                "clients": 0,
                "max_clients": 4,
                "ring_preview_sharing": True,
            }
            return status

    class _LateErrorWebRTCProvider(_FakeWebRTCProvider):
        async def async_handle_async_webrtc_offer(
            self,
            camera: C300XDoorbellCamera,
            offer_sdp: str,
            session_id: str,
            send_message: Any,
        ) -> None:
            self.offer_sources.append(await camera.stream_source())
            self.offers.append((session_id, offer_sdp))
            raise HomeAssistantError("provider failed after source setup")

    api = _RingApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _LateErrorWebRTCProvider()
    sent_messages: list[Any] = []
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n",
            "ring-preview-error",
            sent_messages.append,
        )
    )

    assert camera._webrtc_session_ids() == []
    assert provider.closed == ["ring-preview-error"]
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell-video"]
    assert api.stop_calls == 0
    assert api.hangup_calls == 0
    assert [_webrtc_message_value(message, "code") for message in sent_messages] == [
        "bticino_webrtc_unavailable"
    ]


def test_ring_call_answer_without_microphone_omits_rtsp_backchannel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _AnsweredRingApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "ring"
            status["window_available"] = True
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
                "ring_audio_active": True,
                "ring_answered": True,
                "clients": 0,
                "max_clients": 4,
            }
            return status

    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=_AnsweredRingApi()),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera)

    offer = (
        "v=0\r\n"
        "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
        "a=recvonly\r\n"
        "m=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
        "a=recvonly\r\n"
    )

    asyncio.run(
        camera.async_handle_async_webrtc_offer(
            offer,
            "ring-listen-browser",
            lambda _message: None,
        )
    )

    session = camera._webrtc_sessions.active["ring-listen-browser"]
    assert session.resource_id == "ring:entry-1"
    assert session.ring_call is True
    assert session.wants_audio is True
    assert session.wants_backchannel is False
    assert provider.offer_sources == ["rtsp://127.0.0.1:6554/doorbell"]
    assert provider.support_sources == ["rtsp://127.0.0.1:6554/doorbell"]


def test_doorbell_camera_blocks_doorbell_rtsp_while_home_call_is_active() -> None:
    class _HomeCallApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            status = await super().async_doorbell_video_status()
            status["media_owner"] = "home_call"
            status["bridge"] = {
                **status["bridge"],
                "media_owner": "home_call",
                "home_call_running": True,
                "home_call_active": True,
                "home_call_answered": True,
            }
            return status

    api = _HomeCallApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> str:
        return await camera._async_prepare_rtsp_stream(audio=True)

    with pytest.raises(HomeAssistantError, match="home_call_active"):
        asyncio.run(_run())

    assert api.activate_calls == []
    assert camera.extra_state_attributes["last_video_block_reason"] == "home_call_active"


def test_doorbell_camera_serializes_parallel_rtsp_warmups() -> None:
    class _DelayedApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.active_activate_calls = 0
            self.max_active_activate_calls = 0

        async def async_activate_doorbell_video(
            self,
            audio: bool = True,
        ) -> dict[str, Any]:
            self.active_activate_calls += 1
            self.max_active_activate_calls = max(
                self.max_active_activate_calls,
                self.active_activate_calls,
            )
            try:
                await asyncio.sleep(0.02)
                return await super().async_activate_doorbell_video(audio=audio)
            finally:
                self.active_activate_calls -= 1

    api = _DelayedApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> None:
        await asyncio.gather(
            camera._async_prepare_rtsp_stream(audio=True),
            camera._async_prepare_rtsp_stream(audio=True),
        )

    asyncio.run(_run())

    assert api.activate_calls == [True, True]
    assert api.max_active_activate_calls == 1


@pytest.mark.parametrize("arrival", ["lock", "drain"])
@pytest.mark.parametrize("owner,resource", [("home_call", "home_call:entry-1"), ("doorbell", "doorbell:entry-1:audio")])
def test_old_close_preserves_new_resource_owner(arrival, owner, resource):
    async def run():
        entry = _FakeEntry()
        camera = C300XDoorbellCamera(entry)
        camera.hass = SimpleNamespace()
        provider = _FakeWebRTCProvider()
        def session():
            return _ProviderWebRTCSession(provider=provider, owner=owner,
                send_message=lambda _: None, wants_audio=True, wants_backchannel=False,
                resource_id=resource, ready=True)
        async def drain():
            if arrival == "drain":
                camera._webrtc_sessions.active["new"] = session()
        camera._async_wait_for_provider_rtsp_clients_to_drain = drain
        camera._webrtc_sessions.active["old"] = session()
        await camera._rtsp_prepare_lock.acquire()
        closing = asyncio.create_task(camera._async_close_webrtc_session("old"))
        await asyncio.sleep(0)
        assert "old" not in camera._webrtc_sessions.active
        if arrival == "lock":
            camera._webrtc_sessions.active["new"] = session()
        camera._rtsp_prepare_lock.release()
        await closing
        assert "new" in camera._webrtc_sessions.active
        assert entry.runtime_data.api.home_call_stop_calls == 0
        assert entry.runtime_data.api.stop_calls == 0
    asyncio.run(run())


def test_doorbell_camera_serializes_stop_against_parallel_rtsp_warmup() -> None:
    class _DelayedApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self.active_calls = 0
            self.max_active_calls = 0

        async def async_activate_doorbell_video(
            self,
            audio: bool = True,
        ) -> dict[str, Any]:
            self.active_calls += 1
            self.max_active_calls = max(self.max_active_calls, self.active_calls)
            try:
                await asyncio.sleep(0.02)
                return await super().async_activate_doorbell_video(audio=audio)
            finally:
                self.active_calls -= 1

        async def async_stop_doorbell_video(self) -> dict[str, Any]:
            self.active_calls += 1
            self.max_active_calls = max(self.max_active_calls, self.active_calls)
            try:
                await asyncio.sleep(0.02)
                return await super().async_stop_doorbell_video()
            finally:
                self.active_calls -= 1

    api = _DelayedApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)
    provider = _FakeWebRTCProvider()
    camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
    )

    async def _run() -> None:
        await asyncio.gather(
            camera._async_prepare_rtsp_stream(audio=True),
            camera._async_close_webrtc_session("doorbell-session"),
        )

    asyncio.run(_run())

    assert api.max_active_calls == 1
    assert api.activate_calls == [True]
    assert api.stop_calls == 1


def test_doorbell_camera_home_call_webrtc_offer_starts_audio_only_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_messages: list[Any] = []
    ready_urls: list[str] = []
    peers: list[Any] = []

    class _FakeHass:
        def async_create_task(self, coro: Any) -> asyncio.Task:
            return asyncio.create_task(coro)

        async def async_add_executor_job(self, func: Any) -> Any:
            return func()

    class _Peer:
        connectionState = "new"
        iceGatheringState = "complete"

        def __init__(self, configuration: Any) -> None:
            self.configuration = configuration
            self.remoteDescription = None
            self.localDescription = SimpleNamespace(
                sdp="v=0\r\na=candidate:1 1 udp 1 192.0.2.10 9 typ host\r\n"
            )
            self.tracks: list[Any] = []
            self.handlers: dict[str, Any] = {}
            self.closed = False
            peers.append(self)

        def on(self, event: str) -> Any:
            def _decorator(func: Any) -> Any:
                self.handlers[event] = func
                return func

            return _decorator

        def addTrack(self, track: Any) -> None:  # noqa: N802
            self.tracks.append(track)

        def getTransceivers(self) -> list[Any]:  # noqa: N802
            return []

        async def setRemoteDescription(self, description: Any) -> None:  # noqa: N802
            self.remoteDescription = description

        async def createAnswer(self) -> Any:  # noqa: N802
            return SimpleNamespace(sdp="v=0\r\n", type="answer")

        async def setLocalDescription(self, answer: Any) -> None:  # noqa: N802
            self.localDescription = answer

        async def close(self) -> None:
            self.closed = True

    class _AudioTrack:
        kind = "audio"

        def stop(self) -> None:
            return None

    async def _wait_for_rtsp_ready(stream_url: str) -> None:
        ready_urls.append(stream_url)

    api = _FakeApi()
    entry = _FakeEntry(
        data={"agent_host": "127.0.0.1"},
        runtime_data=_FakeRuntimeData(api=api),
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = _FakeHass()
    provider = _FakeWebRTCProvider()
    _install_fake_webrtc_provider(monkeypatch, provider)
    _stub_rtsp_ready(camera, ready_urls)

    offer = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendrecv\r\n"

    async def _run() -> None:
        await camera.async_handle_home_call_webrtc_offer(
            offer,
            "session-home",
            sent_messages.append,
            duration_seconds=30,
        )

        session = camera._webrtc_sessions.active["session-home"]
        assert session.owner == "home_call"
        assert session.wants_audio is True
        assert session.wants_backchannel is True
        assert session.ready is True
        assert entry.runtime_data.event_state.video_available is False
        assert camera.extra_state_attributes["video_owner"] == "home_call"
        assert camera.extra_state_attributes["video_window_available"] is False

        await camera._async_close_webrtc_session("session-home")

        await camera.async_handle_home_call_webrtc_offer(
            "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=recvonly\r\n",
            "session-home-listen",
            sent_messages.append,
            duration_seconds=30,
        )

        listen_session = camera._webrtc_sessions.active["session-home-listen"]
        assert listen_session.owner == "home_call"
        assert listen_session.wants_audio is True
        assert listen_session.wants_backchannel is False
        assert listen_session.ready is True

        await camera._async_close_webrtc_session("session-home-listen")

    asyncio.run(_run())

    assert api.home_call_start_calls == [30, 30]
    assert api.home_call_status_calls == 2
    assert api.home_call_stop_calls == 2
    assert api.activate_calls == []
    assert api.stop_calls == 0
    assert ready_urls == [
        "rtsp://127.0.0.1:6554/doorbell",
        "rtsp://127.0.0.1:6554/doorbell",
    ]
    assert provider.offer_sources == [
        "rtsp://127.0.0.1:6554/doorbell",
        "rtsp://127.0.0.1:6554/doorbell",
    ]
    assert provider.closed == ["session-home", "session-home-listen"]
    assert any(
        _webrtc_message_value(message, "type") == "answer"
        for message in sent_messages
    )
    assert not any(
        _webrtc_message_value(message, "type") == "error"
        for message in sent_messages
    )


def test_doorbell_camera_home_call_wait_ignores_pre_answer_running_state(
    monkeypatch,
) -> None:  # noqa: ANN001
    monkeypatch.setattr(camera_module, "RTSP_READY_INTERVAL_SECONDS", 0.01)

    class _HomeCallApi(_FakeApi):
        def __init__(self) -> None:
            super().__init__()
            self._statuses = [
                {
                    "available": True,
                    "running": True,
                    "active": True,
                    "answered": False,
                    "rtp_proxy": False,
                    "target_audio_port": 0,
                },
                {
                    "available": True,
                    "running": True,
                    "active": True,
                    "answered": True,
                    "rtp_proxy": True,
                    "target_audio_port": 20290,
                },
            ]

        async def async_home_call_status(self) -> dict[str, Any]:
            self.home_call_status_calls += 1
            return self._statuses.pop(0) if self._statuses else {
                "available": True,
                "running": True,
                "active": True,
                "answered": True,
                "rtp_proxy": True,
                "target_audio_port": 20290,
            }

    api = _HomeCallApi()
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    status = asyncio.run(camera._rtsp_orchestrator.async_wait_for_home_call_active())

    assert api.home_call_status_calls == 2
    assert status["active"] is True
    assert camera._bridge_status["home_call_active"] is True
    assert camera._bridge_status["home_call_target_audio_port"] == 20290


def test_doorbell_camera_detects_home_call_media_for_audio_only() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]

    assert camera._derive_media_decision(
        {"media_owner": "home_call", "bridge": {}}
    ).state is MediaState.HOME_CALL_STARTING
    assert camera._derive_media_decision(
        {"bridge": {"media_owner": "home_call"}}
    ).state is MediaState.HOME_CALL_STARTING
    assert camera._derive_media_decision(
        {"bridge": {"home_call_active": True}}
    ).state is MediaState.HOME_CALL_RINGING
    assert camera._derive_media_decision(
        {"bridge": {"home_call_answered": True}}
    ).state is MediaState.HOME_CALL_ACTIVE
    assert camera._derive_media_decision(
        {"media_owner": "ring", "bridge": {"ring_call_active": True}}
    ).state is MediaState.RING_PENDING
    assert camera._derive_media_decision(
        {
            "media_owner": "ring",
            "bridge": {
                "ring_call_active": True,
                "ring_media_active": True,
                "ring_audio_active": True,
            },
        }
    ).state is MediaState.RING_ACTIVE


def test_doorbell_camera_stream_url_brackets_ipv6_host() -> None:
    entry = _FakeEntry(data={"agent_host": "fe80::1%wlan0"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    assert camera._build_stream_url(audio=False) == (
        "rtsp://[fe80::1%25wlan0]:6554/doorbell-video"
    )
    assert camera._agent_host_for_socket() == "fe80::1%wlan0"


def test_doorbell_camera_stream_source_activates_video() -> None:
    entry = _FakeEntry(data={"agent_host": "127.0.0.1"})
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    _stub_rtsp_ready(camera)

    async def _run() -> str:
        return await camera.stream_source()

    source = asyncio.run(_run())

    assert source == "rtsp://127.0.0.1:6554/doorbell"
    assert entry.runtime_data.api.activate_calls == [True]


def test_doorbell_camera_wakes_rtsp_waiters_on_media_event() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    async def _run() -> int:
        revision = camera._rtsp_event_revision()
        wait_task = asyncio.create_task(
            camera._async_wait_for_rtsp_event(revision=revision, wait_seconds=1.0)
        )
        await asyncio.sleep(0)
        camera._handle_agent_event(
            SimpleNamespace(
                data={
                    "entry_id": entry.entry_id,
                    "event_type": "doorbell_view_requested",
                    "video_window_available": True,
                    "video_available": True,
                    "stream_path": "/doorbell-video",
                    "audio_stream_path": "/doorbell",
                    "bridge": {"media_owner": "agent", "media_active": True},
                }
            )
        )
        await asyncio.wait_for(wait_task, timeout=0.1)
        return revision

    initial_revision = asyncio.run(_run())

    assert camera._rtsp_event_revision() == initial_revision + 1


def test_doorbell_camera_webrtc_stream_url_uses_options_agent_host() -> None:
    entry = _FakeEntry(
        data={"agent_host": "stale-agent.local", },
        options={"agent_host": "agent.local"},
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    source = camera._build_stream_url(audio=False)

    assert source == "rtsp://agent.local:6554/doorbell-video"


def test_doorbell_camera_preserves_connection_availability() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    entry.runtime_data.connection_state.available = False
    assert camera.available is False

    entry.runtime_data.connection_state.available = True
    camera._attr_available = False
    assert camera.available is False

    camera._attr_available = True
    assert camera.available is True


def test_doorbell_camera_updates_state_on_doorbell_view_event() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    event = SimpleNamespace(
        data={
            "entry_id": entry.entry_id,
            "event_type": "doorbell_view_requested",
            "video_window_available": True,
            "video_available": True,
            "stream_path": "/doorbell-video",
        }
    )

    camera._handle_agent_event(event)

    attrs = camera.extra_state_attributes
    assert attrs["video_window_available"] is True
    assert camera._attr_is_streaming is True


def test_doorbell_camera_does_not_mark_external_view_as_ha_available() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    event = SimpleNamespace(
        data={
            "entry_id": entry.entry_id,
            "event_type": "doorbell_view_requested",
        }
    )

    camera._handle_agent_event(event)

    attrs = camera.extra_state_attributes
    assert attrs["video_window_available"] is False
    assert camera._attr_is_streaming is False


def test_doorbell_camera_updates_derived_media_state_from_video_status() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._apply_status(
        {
            "available": True,
            "window_available": True,
            "media_owner": "agent",
            "bridge": {"media_owner": "agent"},
        }
    )
    assert camera._last_media_state is MediaState.ON_DEMAND_ACTIVE

    camera._apply_status(
        {
            "available": True,
            "window_available": False,
            "media_owner": "external_media",
            "external_media_active": True,
            "external_owner": "smartphone",
            "bridge": {
                "media_owner": "external_media",
                "external_media_active": True,
            },
        }
    )
    assert camera._last_media_state is MediaState.EXTERNAL_MEDIA_ACTIVE


def test_doorbell_camera_updates_derived_media_state_from_agent_clients() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._apply_status(
        {
            "available": True,
            "window_available": False,
            "media_owner": "idle",
            "bridge": {"media_owner": "idle", "clients": 1},
        }
    )

    assert camera._last_media_state is MediaState.RTSP_BUSY
    assert camera._last_media_decision.capture_blocked is True


def test_doorbell_media_closed_rederives_state_after_local_sessions_close() -> None:
    """media.closed closes the WebRTC sessions asynchronously; the agent is the
    source of truth, so once it reports idle the still-ready local session is
    discounted immediately -- the state drops straight to IDLE with no transient
    RTSP_BUSY that could latch and block the next viewer (webrtc answer timeout)."""

    async def _run() -> MediaState:
        api = _FakeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        provider._sessions = {  # type: ignore[attr-defined]
            "doorbell-session": _FakeGo2RtcWsClient([])
        }
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["doorbell-session"] = _ProviderWebRTCSession(
            provider=provider,
            owner="doorbell",
            send_message=lambda _message: None,
            wants_audio=True,
            wants_backchannel=False,
            resource_id="doorbell:entry-1:audio",
            ready=True,
        )

        # media.closed: owner goes idle and native clients drop to 0. The agent
        # is authoritatively idle, so the still-ready session is discounted and
        # the state is IDLE at once (no transient RTSP_BUSY latch).
        camera._clear_video_window()
        assert camera._last_media_state is MediaState.IDLE
        assert camera._active_local_media_sessions() == 0

        camera._close_webrtc_sessions_from_event("doorbell", "doorbell_media_closed")
        await asyncio.gather(*tasks)
        assert camera._active_local_media_sessions() == 0
        return camera._last_media_state

    assert asyncio.run(_run()) is MediaState.IDLE


def test_unanswered_ring_preview_media_closed_rederives_state_after_close() -> None:
    """The unanswered-ring preview ends via the same doorbell_media_closed path; once
    the agent reports idle its ready preview session is discounted at once (IDLE),
    never latching RTSP_BUSY."""

    async def _run() -> MediaState:
        api = _FakeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        provider._sessions = {  # type: ignore[attr-defined]
            "ring-preview-session": _FakeGo2RtcWsClient([])
        }
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["ring-preview-session"] = (
            _ProviderWebRTCSession(
                provider=provider,
                owner="doorbell",
                send_message=lambda _message: None,
                wants_audio=False,
                wants_backchannel=False,
                resource_id="ring:entry-1",
                ready=True,
                ring_preview=True,
            )
        )

        camera._clear_video_window()
        assert camera._last_media_state is MediaState.IDLE

        camera._close_webrtc_sessions_from_event("doorbell", "doorbell_media_closed")
        await asyncio.gather(*tasks)
        return camera._last_media_state

    assert asyncio.run(_run()) is MediaState.IDLE


def _ready_doorbell_session() -> _ProviderWebRTCSession:
    return _ProviderWebRTCSession(
        provider=object(),
        owner="doorbell",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=False,
        resource_id="doorbell:entry-1:audio",
        ready=True,
    )


def test_active_local_media_sessions_discounts_stale_session_when_agent_idle() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]
    camera._webrtc_sessions.active["stale"] = _ready_doorbell_session()

    idle = {
        "window_available": False,
        "media_owner": "idle",
        "bridge": {"clients": 0, "media_active": False, "media_owner": "idle"},
    }
    active = {
        "window_available": True,
        "media_owner": "agent",
        "bridge": {"clients": 1, "media_active": True, "media_owner": "agent"},
    }

    # Agent authoritatively idle -> the stale session is discounted.
    assert camera._active_local_media_sessions(idle) == 0
    # Agent reports live media -> a real session still counts.
    assert camera._active_local_media_sessions(active) == 1
    # No positive idle evidence -> conservatively counts (never false-idle).
    assert camera._active_local_media_sessions({}) == 1

    # "unknown" owner means the state is not known -- it is ambiguous, never a
    # (destructive) idle signal, so the session is not discounted.
    unknown = {
        "window_available": False,
        "media_owner": "unknown",
        "bridge": {"clients": 0, "media_active": False, "media_owner": "unknown"},
    }
    assert camera._active_local_media_sessions(unknown) == 1


def test_apply_idle_status_unlatches_busy_media_state() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]
    camera._webrtc_sessions.active["stale"] = _ready_doorbell_session()

    camera._apply_status(
        {
            "available": True,
            "window_available": False,
            "media_owner": "idle",
            "bridge": {
                "clients": 0,
                "media_active": False,
                "media_owner": "idle",
                "media_starting": False,
                "stop_in_progress": False,
                "external_media_active": False,
            },
        }
    )

    assert camera._last_media_state is MediaState.IDLE


def test_metrics_heartbeat_schedules_reconcile_only_while_sessions_held() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]
    scheduled: list[Any] = []

    def _create_task(_hass: Any, coro: Any, **_kwargs: Any) -> Any:
        scheduled.append(coro)
        coro.close()  # we only assert it was scheduled
        return SimpleNamespace()

    camera.hass = SimpleNamespace()
    camera._background_tasks.create = _create_task

    # No sessions held -> nothing to reconcile.
    camera._handle_system_metrics_changed("entry-1")
    assert scheduled == []

    # A held session -> the heartbeat schedules a self-heal reconcile.
    camera._webrtc_sessions.active["s"] = _ready_doorbell_session()
    camera._handle_system_metrics_changed("entry-1")
    assert len(scheduled) == 1

    # A different entry id is ignored.
    camera._handle_system_metrics_changed("other-entry")
    assert len(scheduled) == 1


def test_reconcile_removes_stale_ready_session_when_agent_idle() -> None:
    class _IdleApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {
                "available": True,
                "window_available": False,
                "media_owner": "idle",
                "bridge": {
                    "clients": 0,
                    "media_active": False,
                    "media_owner": "idle",
                    "media_starting": False,
                    "stop_in_progress": False,
                    "external_media_active": False,
                },
            }

    async def _run() -> tuple[int, int]:
        api = _IdleApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        provider._sessions = {  # type: ignore[attr-defined]
            "doorbell-session": _FakeGo2RtcWsClient([])
        }
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["doorbell-session"] = _ready_doorbell_session()
        camera._webrtc_sessions.active["doorbell-session"].provider = provider

        await camera._async_reconcile_local_sessions()
        await asyncio.gather(*tasks)
        return len(camera._webrtc_sessions.active), api.stop_calls

    remaining, stop_calls = asyncio.run(_run())
    assert remaining == 0  # stale session actually removed, not just hidden
    assert stop_calls == 0  # no agent media-stop (device is already idle)


def test_reconcile_keeps_not_ready_session_while_starting() -> None:
    class _IdleApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {
                "window_available": False,
                "media_owner": "idle",
                "bridge": {"clients": 0, "media_owner": "idle"},
            }

    async def _run() -> int:
        api = _IdleApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        camera.hass = SimpleNamespace(async_create_task=lambda coro: coro.close())
        starting = _ready_doorbell_session()
        starting.ready = False  # still starting -> must never be pruned
        camera._webrtc_sessions.active["starting"] = starting

        await camera._async_reconcile_local_sessions()
        return len(camera._webrtc_sessions.active)

    assert asyncio.run(_run()) == 1


def test_reconcile_keeps_home_call_session_on_doorbell_idle() -> None:
    class _IdleApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {
                "window_available": False,
                "bridge": {"clients": 0, "media_owner": "idle", "media_active": False},
            }

    async def _run() -> int:
        api = _IdleApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        camera.hass = SimpleNamespace(async_create_task=lambda coro: coro.close())
        camera._webrtc_sessions.active["home"] = _ProviderWebRTCSession(
            provider=object(),
            owner="home_call",
            send_message=lambda _message: None,
            wants_audio=True,
            wants_backchannel=False,
            resource_id="home_call:entry-1",
            ready=True,
        )
        await camera._async_reconcile_local_sessions()
        return len(camera._webrtc_sessions.active)

    # Home Call has its own status path -> while it is active a doorbell-idle
    # reconcile must not close it (would abort the browser session).
    assert asyncio.run(_run()) == 1


def test_reconcile_closes_finished_home_call_session_via_home_status() -> None:
    class _EndedHomeApi(_FakeApi):
        async def async_doorbell_video_status(self) -> dict[str, Any]:
            return {"window_available": False, "bridge": {"clients": 0}}

        async def async_home_call_status(self) -> dict[str, Any]:
            self.home_call_status_calls += 1
            return {
                "available": True,
                "running": False,
                "active": False,
                "answered": False,
                "rtp_proxy": False,
                "target_audio_port": 0,
            }

    async def _run() -> int:
        api = _EndedHomeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
        provider = _FakeWebRTCProvider()
        provider._sessions = {  # type: ignore[attr-defined]
            "home": _FakeGo2RtcWsClient([])
        }
        tasks: list[asyncio.Task[None]] = []
        camera.hass = SimpleNamespace(
            async_create_task=lambda coro: _record_task(tasks, coro),
        )
        camera._webrtc_sessions.active["home"] = _ProviderWebRTCSession(
            provider=provider,
            owner="home_call",
            send_message=lambda _message: None,
            wants_audio=True,
            wants_backchannel=False,
            resource_id="home_call:entry-1",
            ready=True,
        )
        await camera._async_reconcile_local_sessions()
        await asyncio.gather(*tasks)
        return len(camera._webrtc_sessions.active)

    # Home Call ended (its own status path): the stale session is removed so it
    # stops churning the heartbeat, without a doorbell-idle false abort.
    assert asyncio.run(_run()) == 0


def test_metrics_heartbeat_skips_reconcile_while_one_is_in_flight() -> None:
    camera = C300XDoorbellCamera(_FakeEntry())  # type: ignore[arg-type]
    scheduled: list[Any] = []

    def _create_task(_hass: Any, coro: Any, **_kwargs: Any) -> Any:
        scheduled.append(coro)
        coro.close()
        return SimpleNamespace()

    camera.hass = SimpleNamespace()
    camera._background_tasks.create = _create_task
    camera._webrtc_sessions.active["s"] = _ready_doorbell_session()

    camera._reconcile_in_flight = True
    camera._handle_system_metrics_changed("entry-1")
    assert scheduled == []  # no pile-up while a reconcile is already running

    camera._reconcile_in_flight = False
    camera._handle_system_metrics_changed("entry-1")
    assert len(scheduled) == 1
    camera._handle_system_metrics_changed("entry-1")
    assert len(scheduled) == 1


def test_doorbell_camera_keeps_capabilities_permissive_until_agent_reports_them() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._apply_status(
        {
            "available": True,
            "window_available": True,
            "media_owner": "agent",
            "bridge": {"media_owner": "agent"},
        }
    )

    assert camera._last_media_state is MediaState.ON_DEMAND_ACTIVE


def test_doorbell_camera_uses_known_capability_facts_in_state_machine() -> None:
    entry = _FakeEntry()
    entry.runtime_data.capabilities = {"doorbell_video": {"supported": False}}
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._apply_status(
        {
            "available": True,
            "window_available": True,
            "media_owner": "agent",
            "bridge": {"media_owner": "agent"},
        }
    )

    assert camera._last_media_state is MediaState.UNKNOWN


def test_doorbell_camera_updates_derived_media_state_from_home_call_status() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._apply_home_call_status(
        {
            "available": True,
            "running": True,
            "active": True,
            "answered": True,
            "rtp_proxy": True,
        }
    )

    assert camera._last_media_state is MediaState.HOME_CALL_ACTIVE


def test_doorbell_camera_updates_derived_media_state_from_ring_event() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    event = SimpleNamespace(
        data={
            "entry_id": entry.entry_id,
            "event_type": "doorbell_view_requested",
            "video_window_available": True,
            "video_available": True,
            "stream_path": "/doorbell-video",
            "media_owner": "ring",
            "bridge": {
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": True,
            },
        }
    )

    camera._handle_agent_event(event)

    assert camera._last_media_state is MediaState.RING_PREVIEW_ACTIVE
    assert camera._last_media_decision.primary_action == "answer_ring"


def test_doorbell_camera_ring_event_sequence_reaches_preview_then_idle() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "doorbell_pressed",
                "media_owner": "ring",
                "bridge": {
                    "media_owner": "ring",
                    "ring_call_active": True,
                    "ring_media_active": False,
                    "unanswered_ring_call": True,
                },
            }
        )
    )

    assert camera._last_media_state is MediaState.RING_PENDING

    camera._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "doorbell_view_requested",
                "media_owner": "ring",
                "video_window_available": True,
                "video_available": True,
                "stream_path": "/doorbell-video",
                "bridge": {
                    "media_owner": "ring",
                    "ring_call_active": True,
                    "ring_media_active": True,
                    "unanswered_ring_call": True,
                },
            }
        )
    )

    assert camera._last_media_state is MediaState.RING_PREVIEW_ACTIVE
    assert camera._last_media_decision.primary_action == "answer_ring"
    assert camera.extra_state_attributes["video_window_available"] is True

    camera._handle_agent_event(SimpleNamespace(data={
        "entry_id": entry.entry_id, "event_type": "doorbell_media_closed",
        "data": {"kind": "view"}, "call_id": "00000001-9",
    }))
    assert camera._last_media_state is MediaState.RING_PREVIEW_ACTIVE
    assert camera.extra_state_attributes["video_window_available"] is True

    camera._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "doorbell_media_closed",
            }
        )
    )

    assert camera._last_media_state is MediaState.IDLE
    assert camera.extra_state_attributes["video_window_available"] is False


def test_doorbell_camera_keeps_agent_video_until_close_event() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._video_window_available = True
    camera._video_stream_path = "/doorbell-video"

    attrs = camera.extra_state_attributes
    assert attrs["video_window_available"] is True


def test_doorbell_camera_clears_state_on_video_closed_event() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera._video_window_available = True
    camera._video_owner = "external_media"
    camera._external_media_active = True
    camera._external_owner = "external_media"
    camera._last_video_block_reason = "external_session_active"
    camera._bridge_status = {
        "media_owner": "external_media",
        "media_active": False,
        "external_media_active": True,
        "ring_call_active": False,
        "ring_media_active": False,
        "call_active": False,
    }

    event = SimpleNamespace(
        data={"entry_id": entry.entry_id, "event_type": "doorbell_media_closed"}
    )
    camera._handle_agent_event(event)

    attrs = camera.extra_state_attributes
    assert attrs["video_window_available"] is False
    assert attrs["video_owner"] == "idle"
    assert attrs["external_media_active"] is False
    assert attrs["external_owner"] is None
    assert attrs["last_video_block_reason"] is None
    assert camera._attr_is_streaming is False
    assert camera._bridge_status["media_owner"] == "idle"
    assert camera._bridge_status["external_media_active"] is False
    assert camera._last_media_state is MediaState.IDLE


def test_doorbell_media_closed_closes_local_doorbell_webrtc_without_agent_stop() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    messages: list[Any] = []
    tasks: list[asyncio.Task[Any]] = []

    class _FakeHass:
        def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

    camera.hass = _FakeHass()  # type: ignore[assignment]
    camera._webrtc_sessions.active["ring-preview-browser"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=messages.append,
        wants_audio=False,
        wants_backchannel=False,
        resource_id="ring:entry-1",
        ring_preview=True,
        ready=True,
    )
    camera._webrtc_sessions.active["ring-answer-browser"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=messages.append,
        wants_audio=True,
        wants_backchannel=True,
        resource_id="ring:entry-1",
        ring_call=True,
        ready=True,
    )

    async def _run() -> None:
        camera._handle_agent_event(
            SimpleNamespace(
                data={
                    "entry_id": entry.entry_id,
                    "event_type": "doorbell_media_closed",
                }
            )
        )
        if tasks:
            await asyncio.gather(*tasks)

    asyncio.run(_run())

    assert camera._webrtc_sessions.active == {}
    assert provider.closed == ["ring-preview-browser", "ring-answer-browser"]
    assert messages == [
        {"type": "closed", "reason": "doorbell_media_closed"},
        {"type": "closed", "reason": "doorbell_media_closed"},
    ]
    assert entry.runtime_data.api.stop_calls == 0


def test_ring_answer_event_keeps_passive_preview_webrtc_sessions() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    messages: list[Any] = []
    tasks: list[asyncio.Task[Any]] = []

    class _FakeHass:
        def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

    camera.hass = _FakeHass()  # type: ignore[assignment]
    camera._webrtc_sessions.active["ring-preview-browser"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=messages.append,
        wants_audio=False,
        wants_backchannel=False,
        resource_id="ring:entry-1",
        ring_preview=True,
        ready=True,
    )
    camera._webrtc_sessions.active["ring-answer-browser"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=messages.append,
        wants_audio=True,
        wants_backchannel=True,
        resource_id="ring:entry-1",
        ring_call=True,
        ready=True,
    )

    async def _run() -> None:
        camera._handle_agent_event(
            SimpleNamespace(
                data={
                    "entry_id": entry.entry_id,
                    "event_type": "doorbell_view_requested",
                    "media_owner": "ring",
                    "video_window_available": True,
                    "video_available": True,
                    "stream_path": "/doorbell-video",
                    "audio_stream_path": "/doorbell",
                    "bridge": {
                        "media_owner": "ring",
                        "ring_call_active": True,
                        "ring_media_active": True,
                        "ring_audio_active": True,
                        "ring_answer_requested": False,
                        "ring_answered": True,
                        "unanswered_ring_call": False,
                    },
                }
            )
        )
        if tasks:
            await asyncio.gather(*tasks)

    asyncio.run(_run())

    assert list(camera._webrtc_sessions.active) == [
        "ring-preview-browser",
        "ring-answer-browser",
    ]
    assert provider.closed == []
    assert messages == []
    assert entry.runtime_data.api.stop_calls == 0


def test_ring_answer_event_keeps_preview_until_answer_session_exists() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    messages: list[Any] = []
    tasks: list[asyncio.Task[Any]] = []

    class _FakeHass:
        def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

    camera.hass = _FakeHass()  # type: ignore[assignment]
    camera._webrtc_sessions.active["ring-preview-browser"] = _ProviderWebRTCSession(
        provider=provider,
        owner="doorbell",
        send_message=messages.append,
        wants_audio=False,
        wants_backchannel=False,
        resource_id="ring:entry-1",
        ring_preview=True,
        ready=True,
    )

    async def _run() -> None:
        camera._handle_agent_event(
            SimpleNamespace(
                data={
                    "entry_id": entry.entry_id,
                    "event_type": "doorbell_view_requested",
                    "media_owner": "ring",
                    "video_window_available": True,
                    "video_available": True,
                    "stream_path": "/doorbell-video",
                    "audio_stream_path": "/doorbell",
                    "bridge": {
                        "media_owner": "ring",
                        "ring_call_active": True,
                        "ring_media_active": True,
                        "ring_audio_active": True,
                        "ring_answered": True,
                        "unanswered_ring_call": False,
                    },
                }
            )
        )
        if tasks:
            await asyncio.gather(*tasks)

    asyncio.run(_run())

    assert list(camera._webrtc_sessions.active) == ["ring-preview-browser"]
    assert provider.closed == []
    assert messages == []


def test_doorbell_camera_applies_home_call_answered_event_without_polling() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    event = SimpleNamespace(
        data={
            "entry_id": entry.entry_id,
            "event_type": "home_call_answered",
            "home_call": {
                "running": True,
                "active": True,
                "answered": True,
                "rtp_proxy": True,
                "target_audio_port": 62012,
                "rtp_packets": 4,
                "rtcp_packets": 1,
            },
        }
    )

    camera._handle_agent_event(event)

    attrs = camera.extra_state_attributes
    assert attrs["video_owner"] == "home_call"
    assert attrs["video_window_available"] is False
    assert camera._audio_stream_path == "/doorbell"
    assert camera._bridge_status["media_owner"] == "home_call"
    assert camera._bridge_status["home_call_running"] is True
    assert camera._bridge_status["home_call_active"] is True
    assert camera._bridge_status["home_call_answered"] is True
    assert camera._bridge_status["home_call_target_audio_port"] == 62012
    assert entry.runtime_data.api.home_call_status_calls == 0


def test_doorbell_camera_applies_home_call_ended_event_without_polling() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera._video_owner = "home_call"
    camera._audio_stream_path = "/doorbell"
    camera._bridge_status = {
        "media_owner": "home_call",
        "home_call_running": True,
        "home_call_active": True,
        "home_call_answered": True,
        "home_call_rtp_proxy": True,
        "home_call_target_audio_port": 62012,
    }
    event = SimpleNamespace(
        data={
            "entry_id": entry.entry_id,
            "event_type": "home_call_ended",
            "home_call": {
                "rtp_packets": 69,
                "rtcp_packets": 2,
            },
        }
    )

    camera._handle_agent_event(event)

    attrs = camera.extra_state_attributes
    assert attrs["video_owner"] == "idle"
    assert attrs["video_window_available"] is False
    assert camera._audio_stream_path is None
    assert camera._bridge_status["media_owner"] == "idle"
    assert camera._bridge_status["home_call_running"] is False
    assert camera._bridge_status["home_call_active"] is False
    assert camera._bridge_status["home_call_answered"] is False
    assert camera._bridge_status["home_call_rtp_proxy"] is False
    assert camera._bridge_status["home_call_target_audio_port"] == 0
    assert camera._bridge_status["home_call_rtp_packets"] == 69
    assert camera._bridge_status["home_call_rtcp_packets"] == 2
    assert entry.runtime_data.api.home_call_status_calls == 0


def test_doorbell_camera_home_call_answered_then_ended_event_sequence() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    camera._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "home_call_answered",
                "home_call": {
                    "running": True,
                    "active": True,
                    "answered": True,
                    "rtp_proxy": True,
                    "target_audio_port": 62012,
                },
            }
        )
    )

    assert camera._last_media_state is MediaState.HOME_CALL_ACTIVE
    assert camera.extra_state_attributes["video_owner"] == "home_call"

    camera._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "home_call_ended",
                "home_call": {"rtp_packets": 12, "rtcp_packets": 3},
            }
        )
    )

    assert camera._last_media_state is MediaState.IDLE
    assert camera.extra_state_attributes["video_owner"] == "idle"
    assert camera._bridge_status["home_call_running"] is False
    assert camera._bridge_status["home_call_active"] is False
    assert camera._bridge_status["home_call_answered"] is False
    assert camera._bridge_status["home_call_rtp_packets"] == 12
    assert camera._bridge_status["home_call_rtcp_packets"] == 3
    assert entry.runtime_data.api.home_call_status_calls == 0


def test_doorbell_camera_home_call_ended_clears_stale_busy_state() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    provider = _FakeWebRTCProvider()
    camera._video_owner = "home_call"
    camera._bridge_status = {
        "media_owner": "home_call",
        "media_active": True,
        "media_starting": False,
        "stop_in_progress": False,
        "call_active": True,
        "clients": 1,
        "home_call_running": True,
        "home_call_active": True,
        "home_call_answered": True,
    }
    camera._webrtc_sessions.active["session-home"] = _ProviderWebRTCSession(
        provider=provider,
        owner="home_call",
        send_message=lambda _message: None,
        wants_audio=True,
        wants_backchannel=True,
        resource_id="home_call:entry-1",
        ready=True,
    )
    camera._refresh_derived_media_state()
    assert camera._last_media_state is MediaState.HOME_CALL_ACTIVE

    camera._handle_agent_event(
        SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "home_call_ended",
                "home_call": {"rtp_packets": 377, "rtcp_packets": 1},
            }
        )
    )

    assert camera._webrtc_sessions.active["session-home"].ready is False
    assert camera._bridge_status["media_owner"] == "idle"
    assert camera._bridge_status["media_active"] is False
    assert camera._bridge_status["call_active"] is False
    assert camera._bridge_status["clients"] == 0
    assert camera._last_media_state is MediaState.IDLE
    assert camera.extra_state_attributes["media_state"] == "idle"
    assert camera.extra_state_attributes["media_primary_action"] == "start_stream"


def test_doorbell_camera_home_call_ended_keeps_other_video_owner() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera._video_owner = "ring"
    camera._video_window_available = True
    camera._video_stream_path = "/doorbell-video"
    camera._audio_stream_path = "/doorbell"
    camera._bridge_status = {
        "media_owner": "ring",
        "home_call_running": True,
        "home_call_active": True,
    }
    event = SimpleNamespace(
        data={
            "entry_id": entry.entry_id,
            "event_type": "home_call_ended",
            "home_call": {
                "rtp_packets": 1,
                "rtcp_packets": 0,
            },
        }
    )

    camera._handle_agent_event(event)

    attrs = camera.extra_state_attributes
    assert attrs["video_owner"] == "ring"
    assert attrs["video_window_available"] is True
    assert camera._video_stream_path == "/doorbell-video"
    assert camera._audio_stream_path == "/doorbell"
    assert camera._bridge_status["media_owner"] == "ring"
    assert camera._bridge_status["home_call_running"] is False
    assert camera._bridge_status["home_call_active"] is False
    assert entry.runtime_data.api.home_call_status_calls == 0


def test_doorbell_camera_deduplicates_unchanged_agent_event_state_writes() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    writes: list[str] = []
    camera.async_write_ha_state = lambda: writes.append("write")  # type: ignore[method-assign]
    event_data = {
        "entry_id": entry.entry_id,
        "event_type": "doorbell_view_requested",
        "video_window_available": True,
        "video_available": True,
        "stream_path": "/doorbell-video",
        "audio_stream_path": "/doorbell",
        "recorder_stream_path": "/doorbell-recorder",
        "bridge": {
            "media_owner": "doorbell",
            "media_active": True,
            "clients": 1,
        },
    }

    camera._handle_agent_event(SimpleNamespace(data=event_data))
    camera._handle_agent_event(SimpleNamespace(data=dict(event_data)))

    assert writes == ["write"]

    camera._handle_agent_event(
        SimpleNamespace(data={**event_data, "last_block_reason": "rtsp_busy"})
    )

    assert writes == ["write", "write"]


def test_doorbell_camera_records_safe_media_timeline_from_agent_events() -> None:
    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    event_data = {
        "entry_id": entry.entry_id,
        "event_type": "doorbell_view_requested",
        "video_window_available": True,
        "video_available": True,
        "media_owner": "doorbell",
        "stream_path": "/doorbell-video",
        "bridge": {
            "media_owner": "doorbell",
            "media_active": True,
            "clients": 1,
            "ring_call_active": False,
        },
    }

    camera._handle_agent_event(SimpleNamespace(data=event_data))

    [entry_data] = entry.runtime_data.media_timeline.diagnostics()
    assert entry_data["kind"] == "agent_event"
    assert entry_data["event"] == "doorbell_view_requested"
    assert entry_data["owner"] == "doorbell"
    assert entry_data["session_count"] == 0
    assert entry_data["details"] == {
        "video_available": True,
        "video_window_available": True,
        "bridge_clients": 1,
        "bridge_media_active": True,
        "bridge_ring_call_active": False,
    }
    assert "stream_path" not in entry_data["details"]


def test_doorbell_camera_does_not_infer_runtime_video_window() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            event_state=_FakeEventState(
                video_available=True,
            )
        )
    )
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]

    attrs = camera.extra_state_attributes

    assert attrs["video_window_available"] is False
    assert "video_active_until" not in attrs


async def _rtsp_options_server(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    with suppress(Exception):
        await reader.read(256)
        writer.write(
            b"RTSP/1.0 200 OK\r\n"
            b"CSeq: 1\r\n"
            b"Public: OPTIONS, DESCRIBE, SETUP, PLAY\r\n"
            b"Content-Length: 0\r\n\r\n"
        )
        await writer.drain()
    writer.close()
    with suppress(Exception):
        await writer.wait_closed()


def test_doorbell_camera_media_facts_do_not_latch_a_finished_stop() -> None:
    """The camera's bridge view is cumulative and the closed-event reset clears
    only some keys, so a stop_in_progress captured by an earlier status would
    survive into an idle system and latch the sensor at "media stopping" -- the
    same latch this whole path exists to remove."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._bridge_status = {
        "media_owner": "agent",
        "call_active": True,
        "media_active": True,
        "stop_in_progress": True,
        "media_starting": True,
        "clients": 1,
    }
    camera._refresh_derived_media_state()
    assert (
        entry.runtime_data.diagnostics.agent_media_facts[
            "video_bridge_stop_in_progress"
        ]
        is True
    )

    camera._clear_video_window()

    facts = entry.runtime_data.diagnostics.agent_media_facts
    assert facts["video_media_owner"] == "idle"
    assert facts["video_bridge_stop_in_progress"] is False
    assert facts["video_media_starting"] is False
    assert facts["video_call_active"] is False


def test_doorbell_camera_media_facts_scope_flags_to_the_reported_owner() -> None:
    """A ring arriving during on-demand media flips the owner while the merged
    bridge view still carries the old on-demand flags; only the owner's own
    flags may be reported."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._bridge_status = {
        "media_owner": "agent",
        "call_active": True,
        "media_active": True,
        "clients": 1,
    }
    camera._refresh_derived_media_state()

    camera._apply_event_media_facts(
        {"bridge": {"media_owner": "ring", "ring_call_active": True}}
    )
    camera._refresh_derived_media_state()

    facts = entry.runtime_data.diagnostics.agent_media_facts
    assert facts["ring_call_active"] is True
    assert facts["video_call_active"] is False
    assert facts["video_bridge_media_active"] is False


def test_doorbell_camera_media_facts_report_a_starting_stream() -> None:
    """media_starting is not part of how the agent derives the owner, so it can
    be true while the owner still reads idle. Gating it on the owner made the
    "media starting" state unreachable through the live path."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._bridge_status = {"media_owner": "idle", "media_starting": True}

    camera._refresh_derived_media_state()

    assert (
        entry.runtime_data.diagnostics.agent_media_facts["video_media_starting"] is True
    )


def test_doorbell_camera_media_facts_do_not_invent_an_active_home_call() -> None:
    """Push-event bridges never carry the home-call keys, while the owner is
    already "home_call" for a call that is only starting. Reporting it as
    active claims more than the payload does."""

    entry = _FakeEntry()
    camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
    camera.hass = SimpleNamespace()  # type: ignore[assignment]
    camera._bridge_status = {"media_owner": "home_call"}

    camera._refresh_derived_media_state()

    facts = entry.runtime_data.diagnostics.agent_media_facts
    assert facts["home_call_active"] is False
    assert facts["home_call_running"] is True

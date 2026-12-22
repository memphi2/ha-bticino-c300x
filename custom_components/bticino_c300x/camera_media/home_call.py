"""The Home Call on the station's camera.

A Home Call is the audio call Home Assistant starts to the station. The
camera entity carries it: its WebRTC offer, the mirror of its status and
events in the bridge attributes, and the close of its sessions when it ends.
The methods use the camera's sessions, locks and bridge state.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ..media_status import home_call_payload as _home_call_payload
from ..media_status import home_call_status_has_media as _home_call_status_has_media
from .view_changes import note_status_written

if TYPE_CHECKING:
    import asyncio

    from ..data import BticinoC300XRuntimeData
    from ..entry_types import BticinoC300XConfigEntry
    from .ha_compat import WebRTCSendMessage
    from .rtsp_orchestrator import CameraRtspOrchestrator
    from .session_lifecycle import CameraWebRTCSessions

# The station's talkback audio, which a Home Call uses.
TALKBACK_CODEC = "speex/8000"
TALKBACK_RTP_PAYLOAD_TYPE = 97


class HomeCallCameraMixin:
    """What the station camera does for a Home Call."""

    _entry: BticinoC300XConfigEntry
    _runtime_data: BticinoC300XRuntimeData
    _video_stream_path: str | None
    _audio_stream_path: str | None
    _bridge_status: dict[str, Any]
    _video_owner: str
    _rtsp_prepare_lock: asyncio.Lock
    _rtsp_orchestrator: CameraRtspOrchestrator
    _webrtc_sessions: CameraWebRTCSessions

    if TYPE_CHECKING:
        # The camera that uses this mixin provides these.
        async def _async_handle_webrtc_offer(
            self,
            offer_sdp: str,
            session_id: str,
            send_message: WebRTCSendMessage,
            *,
            owner: str,
            duration_seconds: int | None = None,
        ) -> None: ...

        async def _async_close_webrtc_session(
            self,
            session_id: str,
            *,
            stop_media: bool = True,
            force_stop_media: bool = False,
            notify_client: bool = False,
            reason: str = "closed",
        ) -> None: ...

        async def _async_wait_for_provider_rtsp_clients_to_drain(self) -> None: ...

        def _set_video_window_available(self, available: bool) -> None: ...

        def _close_webrtc_sessions_from_event(self, owner: str, reason: str) -> None: ...

        def _refresh_derived_media_state(self) -> None: ...

    async def async_handle_home_call_webrtc_offer(
        self,
        offer_sdp: str,
        session_id: str,
        send_message: WebRTCSendMessage,
        *,
        duration_seconds: int | None = None,
    ) -> None:
        """Handle an audio-only Home Call WebRTC offer through the provider."""

        await self._async_handle_webrtc_offer(
            offer_sdp,
            session_id,
            send_message,
            owner="home_call",
            duration_seconds=duration_seconds,
        )

    async def _async_stop_unowned_home_call(self) -> None:
        """A failed offer must not stop media shared by a surviving session."""
        async with self._rtsp_prepare_lock:
            if (
                getattr(self._entry, "runtime_data", None) is self._runtime_data
                and not self._webrtc_sessions.has_resource(
                    f"home_call:{self._entry.entry_id}"
                )
            ):
                await self._runtime_data.api.async_stop_home_call()

    async def async_prepare_home_call_stop(self) -> None:
        """Close HA-owned Home Call media before an explicit agent stop."""
        await self._webrtc_sessions.stop_owner(
            self._runtime_data.resources, "home_call", "home_call_stopped",
            self._async_close_webrtc_session,
            drain=self._async_wait_for_provider_rtsp_clients_to_drain,
        )

    async def _async_close_finished_home_call_sessions(self) -> None:
        """Close stale local Home Call sessions before starting doorbell media."""

        # Keep both the status read and its cleanup indivisible with admission
        # and native start; an idle reply from before startup must not win later.
        async with self._rtsp_prepare_lock:
            session_ids = self._webrtc_sessions.active_ids("home_call")
            if not session_ids and not self._cached_home_call_state_needs_refresh():
                return

            try:
                status = await self._runtime_data.api.async_home_call_status()
            except Exception:  # noqa: BLE001 - preserve sessions on status errors
                return
            if _home_call_status_has_media(status):
                self._apply_home_call_status(status)
                return

            self._apply_home_call_ended(dict(status))
            for session_id in session_ids:
                await self._async_close_webrtc_session(
                    session_id,
                    stop_media=False,
                    notify_client=True,
                    reason="home_call_ended",
                )

    def _cached_home_call_state_needs_refresh(self) -> bool:
        """Return true when cached media facts still look like Home Call."""

        return (
            self._video_owner == "home_call"
            or self._bridge_status.get("media_owner") == "home_call"
            or bool(self._bridge_status.get("home_call_running"))
            or bool(self._bridge_status.get("home_call_active"))
            or bool(self._bridge_status.get("home_call_answered"))
        )

    async def _async_prepare_home_call_rtsp_stream(self) -> str:
        """Return the audio-only RTSP source for an active Home Call."""

        return await self._rtsp_orchestrator.async_prepare_home_call_rtsp_stream()

    def _apply_home_call_status(self, status: Mapping[str, Any]) -> None:
        """Mirror Home Call media into the audio bridge attributes."""

        note_status_written(self)
        self._video_owner = "home_call"
        self._bridge_status = {
            **self._bridge_status,
            "media_owner": "home_call",
            "home_call_running": bool(status.get("running")),
            "home_call_active": bool(status.get("active")),
            "home_call_answered": bool(status.get("answered")),
            "home_call_rtp_proxy": bool(status.get("rtp_proxy")),
            "home_call_target_audio_port": status.get("target_audio_port"),
            "home_call_rtp_packets": status.get("rtp_packets", 0),
            "home_call_rtcp_packets": status.get("rtcp_packets", 0),
            "audio_codec": TALKBACK_CODEC,
            "talkback_supported": True,
            "talkback_codec": TALKBACK_CODEC,
            "talkback_payload_type": TALKBACK_RTP_PAYLOAD_TYPE,
        }
        self._audio_stream_path = "/doorbell"
        self._refresh_derived_media_state()

    def _handle_home_call_event(self, event_type: str, data: dict[str, Any]) -> None:
        payload = _home_call_payload(data)
        if event_type == "home_call_ended":
            self._apply_home_call_ended(payload)
            self._close_webrtc_sessions_from_event("home_call", "home_call_ended")
            return
        if event_type == "home_call_answered":
            self._apply_home_call_status(
                {
                    **payload,
                    "running": payload.get("running", True),
                    "active": payload.get("active", True),
                    "answered": payload.get("answered", True),
                }
            )
            return
        self._apply_home_call_status(
            {
                **payload,
                "running": payload.get("running", True),
                "active": payload.get("active", True),
                "answered": payload.get("answered", False),
            }
        )

    def _apply_home_call_ended(self, status: dict[str, Any]) -> None:
        note_status_written(self)
        self._mark_home_call_sessions_inactive()
        was_home_call = (
            self._video_owner == "home_call"
            or self._bridge_status.get("media_owner") == "home_call"
        )
        self._bridge_status = {
            **self._bridge_status,
            "home_call_running": False,
            "home_call_active": False,
            "home_call_answered": False,
            "home_call_stopping": False,
            "home_call_rtp_proxy": False,
            "home_call_target_audio_port": 0,
            "home_call_rtp_packets": status.get("rtp_packets", 0),
            "home_call_rtcp_packets": status.get("rtcp_packets", 0),
        }
        if was_home_call:
            self._bridge_status["media_owner"] = "idle"
            self._bridge_status["media_active"] = False
            self._bridge_status["media_starting"] = False
            self._bridge_status["stop_in_progress"] = False
            self._bridge_status["call_active"] = False
            self._bridge_status["clients"] = 0
            self._video_owner = "idle"
            self._set_video_window_available(False)
            self._video_stream_path = None
            self._audio_stream_path = None
        self._refresh_derived_media_state()

    def _mark_home_call_sessions_inactive(self) -> None:
        for session in self._webrtc_sessions.active.values():
            if session.is_home_call:
                session.ready = False

"""RTSP and call-media orchestration for the C300X camera entity."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Protocol, cast

from homeassistant.exceptions import HomeAssistantError

from ..const import DEFAULT_VIDEO_PORT
from ..doorstation_audio import async_ensure_doorstation_audio_level
from .rtsp_policy import (
    RtspAdmissionKind,
    RtspConsumer,
    decide_rtsp_admission,
    rtsp_resource_snapshot_from_status,
)
from .rtsp_probe import async_probe_rtsp_url
from .start_refusal import start_refusal
from .state_machine import MediaState, MediaStateOutput
from .view_takeover import note_activation

CALL_MEDIA_STATES = {
    MediaState.RING_PENDING,
    MediaState.RING_PREVIEW_ACTIVE,
    MediaState.RING_ANSWERING,
    MediaState.RING_ACTIVE,
    MediaState.HOME_CALL_STARTING,
    MediaState.HOME_CALL_RINGING,
    MediaState.HOME_CALL_ACTIVE,
}
UNANSWERED_RING_STATES = {
    MediaState.RING_PENDING,
    MediaState.RING_PREVIEW_ACTIVE,
}
HOME_CALL_STATES = {
    MediaState.HOME_CALL_STARTING,
    MediaState.HOME_CALL_RINGING,
    MediaState.HOME_CALL_ACTIVE,
    MediaState.HOME_CALL_STOPPING,
}


@dataclass(frozen=True)
class CameraRtspOrchestratorSettings:
    """Timing settings for RTSP and call-media orchestration."""

    rtsp_ready_connect_timeout_seconds: float
    rtsp_ready_interval_seconds: float
    rtsp_ready_timeout_seconds: float
    ring_call_wait_interval_seconds: float
    ring_call_wait_timeout_seconds: float


class CameraRtspOwner(Protocol):
    """Camera surface needed by the RTSP orchestrator."""

    _entry: Any
    _rtsp_prepare_lock: asyncio.Lock
    _rtsp_ready_lock: asyncio.Lock
    _last_video_block_reason: str | None

    def _build_stream_url(self, *, audio: bool = False) -> str:
        """Build the RTSP URL for the current media paths."""

    def _agent_host_for_socket(self) -> str:
        """Return the agent host for socket APIs."""

    async def _async_refresh_video_status(
        self,
        *,
        apply_status: bool = True,
    ) -> dict[str, Any]:
        """Refresh native-agent doorbell video status."""

    async def _async_refresh_video_status_or_none(
        self,
        *,
        apply_status: bool = True,
    ) -> dict[str, Any] | None:
        """Refresh native-agent doorbell video status, suppressing failures."""

    def _derive_media_decision(
        self,
        status: dict[str, Any] | None = None,
    ) -> MediaStateOutput:
        """Derive current media state from status and local session facts."""

    def _active_local_media_sessions(self) -> int:
        """Return active HA-side media sessions."""

    def _refresh_derived_media_state(self) -> None:
        """Refresh cached media state."""

    def _apply_home_call_status(self, status: Mapping[str, Any]) -> None:
        """Mirror Home Call status into camera state."""

    def _async_write_ha_state_if_ready(self) -> None:
        """Publish entity state when available."""

    def _rtsp_event_revision(self) -> int:
        """Return the current RTSP-relevant agent-event revision."""

    async def _async_wait_for_rtsp_event(
        self,
        *,
        revision: int,
        wait_seconds: float,
    ) -> None:
        """Wait until an RTSP-relevant agent event arrives or timeout expires."""


def media_decision_is_call_media(decision: MediaStateOutput) -> bool:
    """Return true for ring/home-call media states."""

    return decision.state in CALL_MEDIA_STATES


def rtsp_consumer_for_media_decision(decision: MediaStateOutput) -> RtspConsumer:
    """Map media state to the RTSP admission-policy consumer."""

    if decision.state in UNANSWERED_RING_STATES:
        return RtspConsumer.RING_PREVIEW
    if decision.state in {
        MediaState.RING_ANSWERING,
        MediaState.RING_ACTIVE,
        MediaState.RING_HANGING_UP,
    }:
        return RtspConsumer.RING_ANSWERED
    if decision.state in HOME_CALL_STATES:
        return RtspConsumer.HOME_CALL
    return RtspConsumer.DOORBELL_CARD


def rtsp_consumer_for_doorbell_request(decision: MediaStateOutput) -> RtspConsumer:
    """Map media state to the requested consumer for a doorbell WebRTC request."""

    consumer = rtsp_consumer_for_media_decision(decision)
    if consumer is RtspConsumer.HOME_CALL:
        return RtspConsumer.DOORBELL_CARD
    return consumer


class CameraRtspOrchestrator:
    """Coordinate RTSP warmup, admission, readiness, and call-media waits."""

    def __init__(
        self,
        owner: CameraRtspOwner,
        *,
        settings: CameraRtspOrchestratorSettings,
    ) -> None:
        self._owner = owner
        self._settings = settings

    async def async_warmup_video(
        self,
        *,
        audio: bool = False,
        status: Mapping[str, Any] | None = None,
    ) -> None:
        """Mark the video window and refresh bridge metadata before RTSP opens."""

        try:
            # This runs under the prepare lock. A status that could not be read
            # means an agent that does not answer now: another status read and
            # a level write would only add their timeouts before activation
            # reports the failure. The levels are sent after setup and before
            # the next stream instead.
            if audio and status is not None:
                await async_ensure_doorstation_audio_level(
                    self._owner._entry,
                    status=status,
                )
            runtime = self._owner._entry.runtime_data
            note_activation(runtime, await runtime.api.async_activate_doorbell_video(audio=audio), self._owner)
        except Exception as err:  # noqa: BLE001 - refresh status before re-raising API failure
            with suppress(Exception):
                await self._owner._async_refresh_video_status()
                self._owner._async_write_ha_state_if_ready()
            refusal = start_refusal(err)
            if refusal is not None:
                raise refusal from err
            raise
        with suppress(Exception):
            await self._owner._async_refresh_video_status()
        # The start's outcome (view_joined) reaches the card that started it.
        self._owner._async_write_ha_state_if_ready()

    async def _wait_for_first_view(self, status: dict[str, Any]) -> dict[str, Any]:
        """HLS may have connected just before WebRTC, before the first PLAY."""
        for _ in range(4):
            bridge = status.get("bridge")
            if not (
                isinstance(bridge, Mapping)
                and (status.get("media_owner") or bridge.get("media_owner")) in ("idle", "agent")
                and bridge.get("clients") == 1
                and not bridge.get("media_active")
                and not bridge.get("stop_in_progress")
                and bridge.get("last_rtsp_method") in ("DESCRIBE", "SETUP", "PLAY")
            ):
                break
            await asyncio.sleep(self._settings.rtsp_ready_interval_seconds)
            self._raise_if_capture_active()
            refreshed = await self._owner._async_refresh_video_status_or_none()
            if refreshed is None:
                break
            status = refreshed
        return status

    async def async_prepare_rtsp_stream(
        self, *, audio: bool = False, on_join: Callable[[], None] | None = None
    ) -> str:
        """Activate video and return a URL only after RTSP answers.

        on_join runs when the request joins a view another viewer started.
        """

        async with self._owner._rtsp_prepare_lock:
            self._raise_if_capture_active()
            status = await self._owner._async_refresh_video_status_or_none()
            self._raise_if_capture_active()
            if audio and status is not None:
                status = await self._wait_for_first_view(status)
                self._raise_if_capture_active()
            decision = (
                self._owner._derive_media_decision(status)
                if status is not None
                else None
            )
            if (
                status is not None
                and decision is not None
                and decision.external_owner_blocks
            ):
                status = await self.async_wait_for_call_media_after_external_event(status)
                decision = (
                    self._owner._derive_media_decision(status)
                    if status is not None
                    else None
                )
            if decision is not None and decision.state in HOME_CALL_STATES:
                self._owner._last_video_block_reason = "home_call_active"
                self._owner._refresh_derived_media_state()
                raise HomeAssistantError("C300X RTSP busy: home_call_active")
            if decision is None or not media_decision_is_call_media(decision):
                shared = False
                if status is not None and decision is not None:
                    admission = self.raise_if_rtsp_admission_denied(
                        status,
                        decision,
                        consumer=RtspConsumer.DOORBELL_CARD,
                    )
                    shared = admission is RtspAdmissionKind.ALLOW_SHARED
                if not shared:
                    await self.async_warmup_video(audio=audio, status=status)
                elif on_join is not None:
                    on_join()
            elif status is not None:
                consumer = rtsp_consumer_for_doorbell_request(decision)
                admission = self.raise_if_rtsp_admission_denied(
                    status,
                    decision,
                    consumer=consumer,
                )
                if consumer is RtspConsumer.RING_PREVIEW:
                    audio = False
                    if admission is RtspAdmissionKind.ALLOW_SHARED and on_join is not None:
                        on_join()
                if audio:
                    await async_ensure_doorstation_audio_level(
                        self._owner._entry,
                        status=status,
                    )
            stream_url = self._owner._build_stream_url(audio=audio)
            await self.async_wait_for_rtsp_ready(stream_url)
            return stream_url

    async def async_wait_for_call_media_after_external_event(
        self,
        status: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Wait for real SIP call media after an external doorbell event."""

        decision = self._owner._derive_media_decision(status)
        if media_decision_is_call_media(decision) or not decision.external_owner_blocks:
            return status

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._settings.ring_call_wait_timeout_seconds
        current: dict[str, Any] | None = status
        while loop.time() < deadline:
            await asyncio.sleep(self._settings.ring_call_wait_interval_seconds)
            refreshed = await self._owner._async_refresh_video_status_or_none()
            if refreshed is None:
                continue
            current = refreshed
            decision = self._owner._derive_media_decision(refreshed)
            if media_decision_is_call_media(decision) or not decision.external_owner_blocks:
                return refreshed
        return current

    async def async_prepare_home_call_rtsp_stream(self) -> str:
        """Return the audio-only RTSP source for an active Home Call."""

        async with self._owner._rtsp_prepare_lock:
            self._raise_if_capture_active()
            await self.async_wait_for_home_call_active()
            stream_url = self._owner._build_stream_url(audio=True)
            await self.async_wait_for_rtsp_ready(stream_url)
            return stream_url

    def _raise_if_capture_active(self) -> None:
        """Recheck capture admission after waiting for another prepare owner."""

        from .session_lifecycle import raise_if_on_demand_capture_active

        runtime = getattr(self._owner._entry, "runtime_data", None)
        raise_if_on_demand_capture_active(getattr(runtime, "resources", None))

    async def async_wait_for_home_call_active(
        self,
        *,
        apply_status: bool = True,
    ) -> Mapping[str, Any]:
        """Wait until the native agent reports Home Call media as active."""

        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(
            self._settings.rtsp_ready_timeout_seconds,
            20.0,
        )
        last_status: Mapping[str, Any] = {}
        while True:
            with suppress(Exception):
                status = cast(
                    Mapping[str, Any],
                    await self._owner._entry.runtime_data.api.async_home_call_status(),
                )
                last_status = status
                if (
                    status.get("answered")
                    or status.get("rtp_proxy")
                    or status.get("target_audio_port")
                ):
                    if apply_status:
                        self._owner._apply_home_call_status(status)
                    return status
            if loop.time() >= deadline:
                last_error = last_status.get("last_error") if last_status else None
                raise HomeAssistantError(
                    f"C300X Home Call did not become active: {last_error or last_status}"
                )
            await asyncio.sleep(self._settings.rtsp_ready_interval_seconds)

    async def async_wait_for_rtsp_ready(self, stream_url: str) -> None:
        """Wait briefly for the native RTSP bridge to accept RTSP requests."""

        async with self._owner._rtsp_ready_lock:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self._settings.rtsp_ready_timeout_seconds
            last_error: Exception | None = None
            event_revision = self._owner._rtsp_event_revision()
            while True:
                block_reason = await self._async_rtsp_start_block_reason()
                if block_reason is not None:
                    last_error = HomeAssistantError(f"native bridge {block_reason}")
                else:
                    try:
                        await self.async_probe_rtsp(stream_url)
                    except Exception as err:  # noqa: BLE001 - probe errors become HA errors
                        last_error = err
                    else:
                        return

                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise HomeAssistantError(
                        f"C300X RTSP bridge did not become ready: {last_error}"
                    ) from last_error
                await self._async_wait_for_rtsp_state_change(
                    event_revision,
                    remaining=remaining,
                    prefer_event=block_reason is not None,
                )
                event_revision = self._owner._rtsp_event_revision()

    async def _async_wait_for_rtsp_state_change(
        self,
        revision: int,
        *,
        remaining: float,
        prefer_event: bool,
    ) -> None:
        """Wait for a native media event, falling back to a bounded retry delay."""

        if remaining <= 0:
            return
        if prefer_event:
            wait_seconds = remaining
        else:
            wait_seconds = min(
                remaining,
                max(self._settings.rtsp_ready_interval_seconds, 1.0),
            )
        await self._owner._async_wait_for_rtsp_event(
            revision=revision,
            wait_seconds=wait_seconds,
        )

    async def _async_rtsp_start_block_reason(self) -> str | None:
        """Return the native bridge state that would make RTSP PLAY fail."""

        status = await self._owner._async_refresh_video_status_or_none()
        if status is None:
            return None
        bridge_data = status.get("bridge")
        bridge = bridge_data if isinstance(bridge_data, Mapping) else {}
        if bool(bridge.get("stop_in_progress")) or bool(
            status.get("video_bridge_stop_in_progress")
        ):
            return "stop_in_progress"
        return None

    async def async_probe_rtsp(self, stream_url: str) -> None:
        """Open a lightweight RTSP DESCRIBE request against the native bridge."""

        host = self._owner._agent_host_for_socket()
        port = DEFAULT_VIDEO_PORT
        await async_probe_rtsp_url(
            stream_url,
            method="DESCRIBE",
            socket_host=host,
            socket_port=port,
            timeout_seconds=self._settings.rtsp_ready_connect_timeout_seconds,
            read_size=64,
            user_agent="HomeAssistant-BTicino-C300X",
            accept_sdp=True,
            reject_status_from=300,
        )

    def raise_if_rtsp_admission_denied(
        self,
        status: Mapping[str, Any],
        decision: MediaStateOutput,
        *,
        consumer: RtspConsumer,
    ) -> RtspAdmissionKind:
        """Apply the central RTSP admission policy before starting a consumer."""

        admission = decide_rtsp_admission(
            consumer,
            rtsp_resource_snapshot_from_status(
                status,
                local_sessions=self._owner._active_local_media_sessions(),
            ),
        )
        if admission.allowed or admission.kind is RtspAdmissionKind.REFRESH_STATUS_REQUIRED:
            return admission.kind
        self._owner._last_video_block_reason = admission.reason
        self._owner._refresh_derived_media_state()
        raise HomeAssistantError(f"C300X RTSP busy: {admission.reason}")

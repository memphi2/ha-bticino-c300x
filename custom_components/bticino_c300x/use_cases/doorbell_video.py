"""Doorbell video service use cases."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ..camera_media.session_lifecycle import media_stop_scope
from ..camera_media.state_machine import (
    MediaState,
    derive_media_state,
    media_state_input_from_video_status,
)
from ..camera_media.view_takeover import note_activation
from ..doorstation_audio import async_ensure_doorstation_audio_level
from .common import (
    ensure_current_runtime,
    ensure_doorbell_video_supported,
    raise_agent_command_failed,
)


class DoorbellVideoUseCase:
    """Control the C300X doorbell video session."""

    def __init__(self, entry: Any) -> None:
        self._entry = entry

    async def activate(
        self, *, audio: bool = True, status: Mapping[str, Any] | None = None,
        before_activate: Callable[[], None] | None = None, unit: str | None = None,
    ) -> None:
        """Activate or renew the doorbell video (``unit``: that outdoor unit's)."""

        ensure_doorbell_video_supported(self._entry)
        runtime = self._entry.runtime_data
        ensure_current_runtime(self._entry, runtime)
        if audio:
            await async_ensure_doorstation_audio_level(self._entry, status=status)
            ensure_current_runtime(self._entry, runtime)
        if before_activate is not None:
            before_activate()
        note_activation(runtime, await raise_agent_command_failed(
            runtime.api.async_activate_doorbell_video(audio=audio, unit=unit), entry=self._entry,
        ))

    async def stop(self) -> None:
        """Stop the active C300X doorbell video session."""

        ensure_doorbell_video_supported(self._entry)
        runtime = self._entry.runtime_data
        ensure_current_runtime(self._entry, runtime)
        prepare_stop = getattr(
            runtime.resources,
            "prepare_doorbell_video_stop",
            None,
        )
        with media_stop_scope(runtime.resources, "doorbell"):
            state = await _async_agent_media_state(runtime.api)
            ensure_current_runtime(self._entry, runtime)
            if state in (
                MediaState.RING_PENDING, MediaState.RING_PREVIEW_ACTIVE, MediaState.RING_ANSWERING,
                MediaState.RING_ACTIVE, MediaState.RING_HANGING_UP,
            ):
                return
            if prepare_stop is not None:
                await prepare_stop()
                ensure_current_runtime(self._entry, runtime)
            # Without this, HA's own stream worker keeps reconnecting to the
            # ended view and logs every failed attempt until it times out.
            if (stop_ha_stream := getattr(runtime.resources, "stop_doorbell_ha_stream", None)) is not None:
                await stop_ha_stream()
            if state is MediaState.IDLE:
                return
            await raise_agent_command_failed(
                runtime.api.async_stop_doorbell_video(), entry=self._entry,
            )


async def _async_agent_media_state(api: Any) -> MediaState:
    """Check whether a ring has replaced the view before closing clients."""

    try:
        status = await api.async_doorbell_video_status()
    except Exception:  # noqa: BLE001
        return MediaState.UNKNOWN
    if not isinstance(status, Mapping):
        return MediaState.UNKNOWN
    facts = media_state_input_from_video_status(status)
    return derive_media_state(facts).state

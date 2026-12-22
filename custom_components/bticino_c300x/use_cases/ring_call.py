"""Doorbell ring-call service use cases."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from ..api import C300XAgentApi
from ..camera_media.capture_binding import RingCaptureBinding
from ..camera_media.session_lifecycle import media_stop_scope
from ..doorstation_audio import async_ensure_doorstation_audio_level
from ..exceptions import service_validation_error
from .common import (
    ensure_current_runtime,
    ensure_doorbell_call_supported,
    raise_agent_command_failed,
)


class RingCallUseCase:
    """Control the active C300X doorbell ring call."""

    def __init__(self, entry: Any) -> None:
        self._entry = entry

    async def answer(self, call_id: str | None = None, unit: str | None = None) -> None:
        """Answer the current ring call, optionally scoped to an entrance."""
        command = await self.prepare_answer(call_id, unit)
        await raise_agent_command_failed(command, entry=self._entry)

    async def prepare_answer(
        self, call_id: str | None, unit: str | None, binding: RingCaptureBinding | None = None,
    ) -> Awaitable[dict[str, Any]]:
        """Validate before dispatch so a failed preflight never owns the call."""
        ensure_doorbell_call_supported(self._entry)
        runtime = self._entry.runtime_data
        ensure_current_runtime(self._entry, runtime)
        status = await raise_agent_command_failed(
            runtime.api.async_doorbell_video_status(), entry=self._entry,
        )
        ensure_current_runtime(self._entry, runtime)
        await async_ensure_doorstation_audio_level(self._entry, status=status)
        ensure_current_runtime(self._entry, runtime)
        api: C300XAgentApi = runtime.api
        if binding:
            if (await binding.confirm(self._entry, runtime)).state != "ringing":
                raise service_validation_error("call_not_current", entry=self._entry)
            return api.async_capture_ring_action(binding.call_id, binding.unit, binding.press_seq, "answer")
        return api.async_answer_doorbell_call(call_id, unit=unit)

    async def hangup(self, call_id: str | None = None, unit: str | None = None) -> None:
        """Hang up the call (default: the current one, of ``unit`` when given).

        The call is checked before HA's media closes: a refused hang-up sends
        nothing and leaves the media of the live call open.
        """

        ensure_doorbell_call_supported(self._entry)
        runtime = self._entry.runtime_data
        ensure_current_runtime(self._entry, runtime)
        call_id = await raise_agent_command_failed(
            runtime.api.async_call_action_target(call_id, "hangup", unit=unit), entry=self._entry,
        )
        ensure_current_runtime(self._entry, runtime)
        prepare_stop = getattr(
            runtime.resources,
            "prepare_doorbell_video_stop",
            None,
        )
        with media_stop_scope(runtime.resources, "doorbell"):
            if prepare_stop is not None:
                await prepare_stop()
                ensure_current_runtime(self._entry, runtime)
            await raise_agent_command_failed(
                runtime.api.async_hangup_doorbell_call(call_id), entry=self._entry,
            )

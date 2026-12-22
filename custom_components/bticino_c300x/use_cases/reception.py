"""An automated visitor greeting yields to a human, never controls a door."""

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from contextlib import suppress
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .. import reception_speech
from ..api_errors import C300XCallNotCurrentError
from ..call_reply import (
    async_reply_codec_is_pcmu,
    async_speak_reply,
    ensure_reply_media_ready,
)
from ..camera_media.capture_binding import RingCaptureBinding
from ..camera_media.session_lifecycle import media_owner_stopping
from ..doorstation_audio import async_ensure_doorstation_audio_level
from ..entry_locks import entry_lock
from ..exceptions import home_assistant_error, service_validation_error
from ..ring_capture import _rtsp_url_from_status
from .call_reply import CallReplyUseCase
from .common import (
    command_result_uncertain,
    ensure_current_runtime,
    ensure_doorbell_call_supported,
    raise_agent_command_failed,
)


class VisitorReception(CallReplyUseCase):
    """Own only the HA answer to this exact ring press."""

    def __init__(self, hass: Any, entry: Any, unit: str | None, data: Mapping[str, Any]) -> None:
        super().__init__(hass, entry)
        self.runtime = entry.runtime_data
        self.data = data
        self.binding = RingCaptureBinding(data["call_id"], unit, data["press_seq"])
        self.taken = asyncio.Event()
        self.submitted = False

    async def take_over(self, entry: Any, call_id: str | None, unit: str | None) -> bool:
        """A manual answer can keep the HA leg even before a card starts talking."""
        if entry.runtime_data is not self.runtime or call_id not in (None, self.binding.call_id):
            return False
        try:
            call = await self.binding.confirm(entry, self.runtime)
        except ServiceValidationError:
            return False
        if unit is not None and (unit != call.unit or call.attribution != "caller_frame"):
            return False
        self.taken.set()
        return self.submitted and call.state == "answered" and call.answered_by == "ha"

    def _human(self) -> bool:
        resources = self.runtime.resources
        count = getattr(resources, "media_talk_session_count", None) or getattr(resources, "media_session_count", None)
        if media_owner_stopping(resources, "doorbell") or (count and count()):
            self.taken.set()
        return self.taken.is_set()

    async def _owned(self) -> bool:
        if self._human():
            return False
        try:
            call = await self.binding.confirm_live(self._entry, self.runtime)
            ensure_current_runtime(self._entry, self.runtime)
        except ServiceValidationError:
            self.taken.set()
            return False
        if call.state != "answered" or call.answered_by != "ha":
            self.taken.set()
        return not self._human()

    async def receive(self) -> dict[str, Any]:
        entry = self._entry
        ensure_doorbell_call_supported(entry)
        ensure_reply_media_ready(entry)
        if not reception_speech.words(self.data["phrase"]):
            raise service_validation_error("reception_unavailable")
        lock = entry_lock(entry.entry_id, "ring_capture")
        if lock.locked() or self._human():
            raise service_validation_error("call_reply_busy", entry=entry)
        async with lock:
            resources = self.runtime.resources
            resources.ring_capture_task = asyncio.current_task()
            try:
                return await self._receive()
            finally:
                if resources.ring_capture_task is asyncio.current_task():
                    resources.ring_capture_task = None

    async def _ring(self) -> Mapping[str, Any]:
        binding = self.binding
        call = await self._ringing_call(self.runtime, binding.call_id, binding.unit, binding)
        if binding.unit is None and call.unit and call.attribution == "caller_frame":
            self.binding = RingCaptureBinding(binding.call_id, call.unit, binding.press_seq)
        status = await self._free_station(self.runtime, call)
        if self._human():
            raise service_validation_error("call_reply_busy", entry=self._entry)
        return status

    async def _receive(self) -> dict[str, Any]:
        data, entry, runtime = self.data, self._entry, self.runtime
        status = await self._ring()
        codec = await async_reply_codec_is_pcmu(entry, status)
        ensure_current_runtime(entry, runtime)
        speech, prompts = await reception_speech.prepare(
            self._hass, data["pipeline_id"], (data["greeting"], data["reply"], data["fallback"]),
        )
        ensure_current_runtime(entry, runtime)
        status = await self._ring()
        await async_ensure_doorstation_audio_level(entry, status=status)
        ensure_current_runtime(entry, runtime)
        status = await self._ring()
        url = _rtsp_url_from_status(entry, status, include_audio=True)
        binding = self.binding
        if (await binding.confirm(entry, runtime)).state != "ringing" or self._human():
            raise service_validation_error("call_not_current", entry=entry)
        ensure_current_runtime(entry, runtime)
        speech.check(self._hass)
        result = {"call_id": binding.call_id, "press_seq": binding.press_seq, "matched": False, "played": False}

        async def interact() -> None:
            await async_speak_reply(entry, status, prompts[data["greeting"]], codec_pcmu=codec)
            if not await self._owned():
                return
            matched = await speech.listen(self._hass, url, data["listen_seconds"], data["phrase"])
            if not await self._owned():
                return
            result["matched"] = matched
            answer = data["reply" if matched else "fallback"]
            await async_speak_reply(entry, status, prompts[answer], codec_pcmu=codec)
            result["played"] = await self._owned()

        cleanup = False
        try:
            self.submitted = True
            try:
                await raise_agent_command_failed(runtime.api.async_capture_ring_action(
                    binding.call_id, binding.unit, binding.press_seq, "answer",
                ), entry=entry)
            except (asyncio.CancelledError, HomeAssistantError) as err:
                cleanup = isinstance(err, asyncio.CancelledError) or command_result_uncertain(err)
                raise
            cleanup = True
            async with asyncio.timeout(60):
                await self._wait_for_answered_call(runtime)
                if await self._owned():
                    await self._guard(interact)
            return result
        except TimeoutError:
            raise home_assistant_error("reception_unavailable") from None
        finally:
            # A cancelled request can reach the station before the call table catches up.
            if (cleanup and not self._human() and await binding.wait_for_ha_answer(entry, runtime)
                    and not self._human()):
                with suppress(C300XCallNotCurrentError):
                    await runtime.api.async_capture_ring_action(
                        binding.call_id, binding.unit, binding.press_seq, "hangup",
                    )

    async def _guard(self, interact: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Watch ownership during playback and recognition, not just between them."""
        interaction = asyncio.create_task(interact())
        takeover = asyncio.create_task(self.taken.wait())
        try:
            while True:
                await asyncio.wait((interaction, takeover), timeout=0.4, return_when=asyncio.FIRST_COMPLETED)
                if interaction.done():
                    await interaction
                    return
                if not await self._owned():
                    return
        finally:
            interaction.cancel()
            takeover.cancel()
            await asyncio.gather(interaction, takeover, return_exceptions=True)

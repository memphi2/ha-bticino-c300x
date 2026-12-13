"""Quick reply: answer a ringing call, speak one sentence at the outdoor unit, hang up."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant

from ..agent_contracts import Call
from ..api_errors import C300XCallNotCurrentError
from ..call_reply import (
    async_reply_codec_is_pcmu,
    async_reply_speech,
    async_speak_reply,
    ensure_reply_media_ready,
)
from ..camera_media.rtsp_policy import (
    RtspConsumer,
    decide_rtsp_admission,
    rtsp_resource_snapshot_from_status,
)
from ..camera_media.session_lifecycle import media_owner_stopping, media_stop_scope
from ..entry_locks import entry_lock
from ..exceptions import home_assistant_error, service_validation_error
from .common import (
    ensure_current_runtime,
    ensure_doorbell_call_supported,
    raise_agent_command_failed,
)
from .ring_call import RingCallUseCase

_LOGGER = logging.getLogger(__name__)
_ANSWER_READY_TIMEOUT_SECONDS = 5.0
_ANSWER_READY_INTERVAL_SECONDS = 0.1


class CallReplyUseCase:
    """Speak one sentence to the visitor of a ringing call and end the call."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self._hass = hass
        self._entry = entry

    async def reply(
        self,
        message: str,
        *,
        call_id: str | None = None,
        unit_id: str | None = None,
        engine: str | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Answer the call, say the message at its outdoor unit and hang up.

        Everything that can fail without the call is done before the answer:
        the call and the station are checked and the sentence is made. Once
        the call is answered it is always hung up, also when the sentence
        could not be played.
        """

        entry = self._entry
        ensure_doorbell_call_supported(entry)
        ensure_reply_media_ready(entry)
        # The lock of the ring capture: both answer the call, send sound into
        # it and hang up, so one of them owns a call at a time.
        lock = entry_lock(entry.entry_id, "ring_capture")
        if lock.locked():
            raise service_validation_error("call_reply_busy", entry=entry)
        async with lock:
            runtime = entry.runtime_data
            call = await self._ringing_call(runtime, call_id, unit_id)
            status = await self._free_station(runtime, call)
            codec_pcmu = await async_reply_codec_is_pcmu(entry, status)
            ensure_current_runtime(entry, runtime)
            speech = await async_reply_speech(
                self._hass, entry, message, engine=engine, language=language,
            )
            ensure_current_runtime(entry, runtime)
            # Making the sentence took a moment: the visitor may have left, or
            # someone answered meanwhile.
            call = await self._ringing_call(runtime, call.call_id, unit_id)
            status = await self._free_station(runtime, call)
            return await self._speak_and_hang_up(runtime, call, unit_id, status, speech, codec_pcmu)

    async def _speak_and_hang_up(
        self, runtime: Any, call: Call, unit_id: str | None,
        status: Mapping[str, Any], speech: bytes, codec_pcmu: bool,
    ) -> dict[str, Any]:
        entry = self._entry
        seconds = 0.0
        ended = False
        answered = call.state == "answered"
        failure: BaseException | None = None
        # No new picture or talk of a card starts on this call until it is over.
        with media_stop_scope(runtime.resources, "doorbell"):
            try:
                if not answered:
                    await RingCallUseCase(entry).answer(call.call_id, unit_id)
                    answered = True
                await self._wait_for_answered_call(runtime)
                seconds = await async_speak_reply(entry, status, speech, codec_pcmu=codec_pcmu)
            except BaseException as err:
                failure = err
                raise
            finally:
                # An answered call never stays open. A refused answer sent
                # nothing and leaves the ring alone; one that failed on its
                # way may still have reached the station.
                if answered or await self._answer_reached_station(runtime):
                    ended = await self._hang_up(runtime, call.call_id, failure)
        return {"call_id": call.call_id, "played": not ended, "duration": round(seconds, 1)}

    async def _ringing_call(self, runtime: Any, call_id: str | None, unit_id: str | None) -> Call:
        """The current call when it is a ring Home Assistant can speak into."""

        entry = self._entry
        calls = await raise_agent_command_failed(runtime.api.async_calls(), entry=entry)
        ensure_current_runtime(entry, runtime)
        current: Call | None = next(
            (call for call in calls.calls if call.call_id == calls.current_call_id), None,
        )
        if call_id is not None and (current is None or current.call_id != call_id):
            raise service_validation_error("call_not_current", entry=entry)
        if current is None or current.kind != "ring" or current.state not in ("ringing", "answered"):
            raise service_validation_error("reply_call_not_ringing", entry=entry)
        if current.state == "answered" and current.answered_by != "ha":
            # Someone talks to the visitor at the station or in the manufacturer's app.
            raise home_assistant_error("station_busy", entry=entry)
        if unit_id is not None:
            # Waits until the station has named the calling unit; another unit's call is refused.
            await raise_agent_command_failed(
                runtime.api.async_call_action_target(current.call_id, "answer", unit=unit_id), entry=entry,
            )
            ensure_current_runtime(entry, runtime)
        return current

    async def _free_station(self, runtime: Any, call: Call) -> Mapping[str, Any]:
        """The video status when nobody else holds or talks in the call."""

        entry = self._entry
        status: Mapping[str, Any] = await raise_agent_command_failed(
            runtime.api.async_doorbell_video_status(), entry=entry,
        )
        ensure_current_runtime(entry, runtime)
        resources = runtime.resources
        session_count = getattr(resources, "media_session_count", None)
        local_sessions = session_count() if callable(session_count) else 0
        snapshot = rtsp_resource_snapshot_from_status(status)
        watched = max(snapshot.rtsp_clients or 0, local_sessions) > 0
        if (
            media_owner_stopping(resources, "doorbell")
            or not decide_rtsp_admission(RtspConsumer.RING_ANSWERED, snapshot).allowed
            # An answered call with a listener is a conversation at a card.
            or (call.state == "answered" and watched)
        ):
            raise service_validation_error("call_reply_busy", entry=entry)
        return status

    async def _wait_for_answered_call(self, runtime: Any) -> None:
        """Wait until the call's sound runs; the talkback follows it."""

        entry = self._entry
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _ANSWER_READY_TIMEOUT_SECONDS
        while True:
            status = await raise_agent_command_failed(
                runtime.api.async_doorbell_call_status(), entry=entry,
            )
            if status.get("answered") is True and status.get("audio_active") is True:
                return
            if loop.time() >= deadline:
                raise home_assistant_error("reply_talkback_not_ready", entry=entry)
            await asyncio.sleep(_ANSWER_READY_INTERVAL_SECONDS)

    async def _answer_reached_station(self, runtime: Any) -> bool:
        try:
            status = await runtime.api.async_doorbell_call_status()
        except Exception:  # noqa: BLE001 - an agent that cannot be asked cannot hang up either
            return False
        return status.get("answered") is True or status.get("answer_requested") is True

    async def _hang_up(self, runtime: Any, call_id: str, failure: BaseException | None) -> bool:
        """Hang up exactly this call; True when it had ended by itself before.

        The call is checked before HA's media closes: when another call is
        the current one, a new ring may be on a card already, and that card
        keeps its picture. Only that answer leaves the hang-up out. An agent
        that cannot say, or names no current call, is still asked to hang
        up this call, which it refuses when the call is over; HA's media
        then closes after the agent took the hang-up, when it is known to
        be this call's.
        """

        try:
            current = (await runtime.api.async_calls()).current_call_id
        except Exception as err:  # noqa: BLE001 - the answered call is hung up whatever the read did
            _LOGGER.debug("The current call could not be read before the hang-up: %s", type(err).__name__)
            current = None
        if current is not None and current != call_id:
            return True
        prepare_stop = getattr(runtime.resources, "prepare_doorbell_video_stop", None)
        try:
            if prepare_stop is not None and current == call_id:
                await prepare_stop()
            await runtime.api.async_hangup_doorbell_call(call_id)
            if prepare_stop is not None and current is None:
                await prepare_stop()
        except C300XCallNotCurrentError:
            # The visitor's call ended meanwhile: nothing is left to hang up.
            return True
        except Exception as err:
            if failure is None:
                raise home_assistant_error("agent_command_failed", entry=self._entry) from err
            _LOGGER.warning("The reply failed and the hang-up of its call failed too", exc_info=err)
        return False

"""The station as an Assist satellite: push to talk, the answer over its speaker.

The station has no wake word. It listens after a press of its **Talk to
Assist** button, or when Home Assistant starts a conversation or asks a
question; the microphone is open for at most 20 seconds each time. The sound
goes to the Assist pipeline chosen for the station, the answer is played
through the station's sound queue like every other sound. After an answer
with which the assistant asked something back, it listens once more.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any

from homeassistant.components.assist_pipeline import (
    OPTION_PREFERRED,
    PipelineEvent,
    PipelineEventType,
    PipelineNotFound,
    async_get_pipelines,
)

# Home Assistant's own satellite reads the pipeline with this; the package
# offers it without listing it in `__all__`.
from homeassistant.components.assist_pipeline.pipeline import async_get_pipeline
from homeassistant.components.assist_satellite import (
    AssistSatelliteAnnouncement,
    AssistSatelliteConfiguration,
    AssistSatelliteEntity,
    AssistSatelliteEntityFeature,
)
from homeassistant.components.assist_satellite.entity import AssistSatelliteState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from ._api_mic import (
    MIC_RESULT_YIELDED,
    MIC_RESULTS,
    C300XMicNoAnswerError,
    MicCapture,
    MicStatus,
)
from .api import C300XAgentApiConnectionError, C300XAgentApiError
from .assist_display import (
    async_show_assist_state_on_display,
    async_wake_assist_display,
)
from .assist_support import (
    ASSIST_KEY,
    assist_unique_id,
    entry_assist_satellite_supported,
)
from .assist_switch import assist_listening_tone
from .const import DOMAIN
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error
from .speaker_queue import SPEAKER_RESULT_PLAYED, speaker_queue

if TYPE_CHECKING:
    from .api import C300XAgentApi

# The satellite talks to the station only to open and close the microphone.
PARALLEL_UPDATES = 0
_LOGGER = logging.getLogger(__name__)
# A capture the station cuts off this early after a press on its display
# gave way to the touch tone of that press: it is started once more.
_EARLY_YIELD_SECONDS = 1.0
_RETRY_AFTER_SECONDS = 0.6
# After a capture the agent sets the station's sound path back, and after
# giving way it leaves the station alone for three seconds: it plays nothing
# until then.
_MIC_FREE_SECONDS = 8.0
_MIC_FREE_POLL_SECONDS = 0.2
# After a sound the agent switches the speaker off before it takes a capture.
_SPEAKER_OFF_SECONDS = 5.0
_SPEAKER_OFF_POLL_SECONDS = 0.3
# The agent's refusals of a start and the text of each.
_REFUSALS = {
    "mic_unsupported": "assist_mic_unsupported",
    "mic_busy": "assist_mic_busy",
    "mic_announcement_busy": "assist_mic_announcement_busy",
    "mic_ring_busy": "assist_mic_ring_busy",
    "mic_media_busy": "assist_mic_media_busy",
    "mic_device_busy": "assist_mic_device_busy",
    "mic_start_failed": "assist_mic_failed",
    "mic_sound_path_failed": "assist_mic_failed",
}
# A capture that ended one of these ways did not hear the whole request.
_RESULT_PROBLEMS = frozenset({"device_busy", "sound_path_failed", "capture_failed", "timeout", "failed"})
# From these on the pipeline takes no more sound.
_MIC_OVER = frozenset({
    PipelineEventType.STT_VAD_END,
    PipelineEventType.STT_END,
    PipelineEventType.ERROR,
    PipelineEventType.RUN_END,
})
_UNUSABLE_STATES = frozenset({"unavailable", "unknown"})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the satellite where the agent has the microphone and the speaker."""

    if entry_assist_satellite_supported(entry):
        async_add_entities([C300XAssistSatellite(entry)])


class C300XAssistSatellite(C300XEntity, AssistSatelliteEntity):
    """The station's microphone and speaker for Assist."""

    _attr_translation_key = "assist"
    _attr_supported_features = (
        AssistSatelliteEntityFeature.ANNOUNCE
        | AssistSatelliteEntityFeature.START_CONVERSATION
    )

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, ASSIST_KEY)
        self._queue = speaker_queue(entry)
        # The open capture; None once it is closed or has ended by itself.
        self._capture: MicCapture | None = None
        self._opening = False
        self._panel_voice: Any | None = None
        self._listening: asyncio.Task[None] | None = None
        # A capture was started and the microphone has not been given back yet.
        self._mic_taken = False
        self._settling: asyncio.Task[None] | None = None
        self._answering: asyncio.Task[None] | None = None
        self._answer_started = False
        # The assistant asked something back in this run: listen again after its answer.
        self._follow_up = False
        # What the agent said about the microphone after the last capture.
        self.mic_status: MicStatus | None = None

    @property
    def mic_open(self) -> bool:
        """True while Home Assistant reads the microphone."""

        return self._capture is not None

    @property
    def speech_ready(self) -> bool:
        """True when the assistant a press would run can hear and speak.

        The pipeline is the one the satellite runs: the one chosen with the
        **Assistant** select, else the preferred one. Without a
        speech-to-text or a text-to-speech engine a run ends at once and the
        satellite stays idle, so the display offers no talk key for it.
        """

        try:
            pipeline = async_get_pipeline(self.hass, self._pipeline_id())
        except PipelineNotFound:
            return False
        return bool(pipeline.stt_engine) and bool(pipeline.tts_engine)

    def _pipeline_id(self) -> str | None:
        """The chosen pipeline's id; None stands for the preferred one."""

        entity_id = self.pipeline_entity_id
        state = self.hass.states.get(entity_id) if entity_id is not None else None
        if state is not None and state.state != OPTION_PREFERRED:
            for pipeline in async_get_pipelines(self.hass):
                if pipeline.name == state.state:
                    return pipeline.id
        return None

    @property
    def opening(self) -> bool:
        """True from a press until the microphone has answered or refused."""

        return self._opening

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """How the last capture ended, as the agent told it after it."""

        result = self.mic_status["last_result"] if self.mic_status is not None else ""
        return {"last_result": result if result in MIC_RESULTS else ("unknown" if result else "")}

    @property
    def _api(self) -> C300XAgentApi:
        return self._entry.runtime_data.api

    def _select_entity_id(self, key: str) -> str | None:
        """The select of that setting, if it has a value to read."""

        entity_id = er.async_get(self.hass).async_get_entity_id(
            "select", DOMAIN, f"{assist_unique_id(self._entry)}-{key}",
        )
        state = self.hass.states.get(entity_id) if entity_id is not None else None
        if state is None or state.state in _UNUSABLE_STATES:
            # Disabled by the user: the preferred assistant and the default sensitivity.
            return None
        return entity_id

    @property
    def pipeline_entity_id(self) -> str | None:
        return self._select_entity_id("pipeline")

    @property
    def vad_sensitivity_entity_id(self) -> str | None:
        return self._select_entity_id("vad_sensitivity")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._entry.runtime_data.assist_satellite = self
        self.async_on_remove(
            async_show_assist_state_on_display(self.hass, self._entry, self.entity_id),
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._entry.runtime_data.assist_satellite is self:
            self._entry.runtime_data.assist_satellite = None
        for task in (self._listening, self._answering):
            if task is not None:
                task.cancel()
        self._release_mic()
        await super().async_will_remove_from_hass()

    @callback
    def async_get_configuration(self) -> AssistSatelliteConfiguration:
        """The station has no wake words."""

        return AssistSatelliteConfiguration(
            available_wake_words=[], active_wake_words=[], max_active_wake_words=0,
        )

    async def async_set_configuration(self, config: AssistSatelliteConfiguration) -> None:
        raise home_assistant_error("assist_wake_words_unsupported", entry=self._entry)

    async def async_panel_conversation(self, voice: Any) -> None:
        """Keep the capture and any follow-up tied to this window only."""
        if self._panel_voice or self._busy() or self.state != AssistSatelliteState.IDLE:
            raise home_assistant_error("assist_busy", entry=self._entry)
        self._panel_voice = voice
        try:
            await self._async_start_listening(local=True)
            while self._panel_voice is voice:
                tasks = {t for t in (self._listening, self._answering) if t and not t.done()}
                if not tasks:
                    break
                await asyncio.wait(tasks)
        finally:
            if self._panel_voice is voice:
                await self._async_end_listening()
                if self.state != AssistSatelliteState.IDLE:
                    self.tts_response_finished()

    async def async_listen(self) -> None:
        """Listen after a press of the button, on the station's display or in Home Assistant."""

        if self._busy() or self.state != AssistSatelliteState.IDLE:
            raise home_assistant_error("assist_busy", entry=self._entry)
        await self._async_start_listening(local=True)

    @callback
    def async_listen_in_background(self) -> bool:
        """Listen like `async_listen` without waiting for the microphone: the display's talk key.

        The microphone answers after up to some seconds, longer than the
        station waits for the answer to a tap, so the start runs as a task of
        the entry, which ends with it. `opening` is true from this call on:
        no second start. Returns False, and starts nothing, while the
        satellite is busy. A start the microphone refuses is logged and the
        display is woken to read the state again; so it is when the run of
        a start ends, which can be without any change of the state.
        """

        if self._busy() or self.state != AssistSatelliteState.IDLE:
            return False
        self._opening = True
        self._entry.async_create_background_task(
            self.hass, self._async_listen_for_key(), f"{self.entity_id} talk key",
        )
        return True

    async def _async_listen_for_key(self) -> None:
        try:
            await self._async_open_and_run(local=True)
        except HomeAssistantError as err:
            _LOGGER.debug("The talk key of the C300X did not start Assist: %s", err)
            # The state did not change, so nothing else tells the display.
            await async_wake_assist_display(self._entry)
            return
        if self._listening is not None:
            self._listening.add_done_callback(self._key_run_over)

    @callback
    def _key_run_over(self, _run: asyncio.Task[None]) -> None:
        """Tell the display once what the satellite does after a run the key started.

        A run that fails before it listens changes no state: the display
        would keep the "listening" its tap was answered with.
        """

        if self._entry.runtime_data.assist_satellite is not self:
            # Removed: the entry is unloaded.
            return
        self._entry.async_create_background_task(
            self.hass, async_wake_assist_display(self._entry), f"{self.entity_id} talk key over",
        )

    @callback
    def async_stop_listening(self) -> None:
        """Close the microphone after a second press: the assistant takes what was said."""

        if self._capture is not None:
            self._release_mic()

    async def async_announce(self, announcement: AssistSatelliteAnnouncement) -> None:
        """Play an announcement; returns once it is over."""

        await self._async_end_listening()
        await self._async_play(announcement)

    async def async_start_conversation(
        self, start_announcement: AssistSatelliteAnnouncement,
    ) -> None:
        """Play the announcement, then listen; also how a question is asked.

        Returns once the station listens: the pipeline runs on in the background.
        """

        await self._async_end_listening()
        await self._async_play(start_announcement)
        await self._async_start_listening(local=False)

    async def _async_play(self, announcement: AssistSatelliteAnnouncement) -> None:
        for media_id in (announcement.preannounce_media_id, announcement.media_id):
            if media_id:
                await self._queue.async_play_and_wait(media_id, entity_id=self.entity_id)

    def _cue(self) -> bool:
        """Whether the station plays its listening tone around this capture."""

        return assist_listening_tone(self.hass, self._entry)

    def _busy(self) -> bool:
        return self._opening or (self._listening is not None and not self._listening.done())

    async def _async_start_listening(self, *, local: bool) -> None:
        """Open the microphone and run a pipeline on its sound in the background."""

        if self._busy():
            raise home_assistant_error("assist_busy", entry=self._entry)
        self._opening = True
        await self._async_open_and_run(local=local)

    async def _async_open_and_run(self, *, local: bool) -> None:
        """The start itself; the caller has set `_opening`, which ends here."""

        try:
            capture, retry = await self._async_open_mic(local=local)
        finally:
            self._opening = False
        self._capture = capture
        self._mic_taken = True
        self._settling = None
        self._listening = self._entry.async_create_background_task(
            self.hass, self._async_run(capture, retry), f"{self.entity_id} listening",
        )

    async def _async_open_mic(self, *, local: bool) -> tuple[MicCapture, bool]:
        """Start a capture; with it, whether an early yield may still be retried.

        A press on the display plays the station's touch tone, which takes the
        sound path for a moment: a capture that gives way to it, before its
        answer or within the first second of sound, is started once more.
        Raises the translated error of the agent's refusal.
        """

        retry = local
        # After the announcement of a conversation the speaker is still switched off.
        speaker_off_by = time.monotonic() + (0 if local else _SPEAKER_OFF_SECONDS)
        while True:
            try:
                return await self._api.async_open_mic(cue=self._cue()), retry
            except C300XMicNoAnswerError as err:
                if not await self._async_yielded():
                    raise home_assistant_error("assist_mic_failed", entry=self._entry) from err
                if not retry:
                    raise home_assistant_error("assist_mic_yielded", entry=self._entry) from err
                retry = False
                await asyncio.sleep(_RETRY_AFTER_SECONDS)
            except C300XAgentApiConnectionError as err:
                if err.agent_state == "mic_announcement_busy" and time.monotonic() < speaker_off_by:
                    await asyncio.sleep(_SPEAKER_OFF_POLL_SECONDS)
                    continue
                key = _REFUSALS.get(err.agent_state or "", "assist_mic_failed")
                raise home_assistant_error(key, entry=self._entry) from err
            except C300XAgentApiError as err:
                raise home_assistant_error("assist_mic_failed", entry=self._entry) from err

    async def _async_yielded(self) -> bool:
        """True when the last capture gave way to the station."""

        try:
            status = await self._api.async_mic_status()
        except C300XAgentApiError:
            return False
        self._set_mic_status(status)
        return status["last_result"] == MIC_RESULT_YIELDED

    @callback
    def _set_mic_status(self, status: MicStatus) -> None:
        if status == self.mic_status:
            return
        self.mic_status = status
        if status["last_result"] in _RESULT_PROBLEMS:
            _LOGGER.warning("The C300X microphone capture ended early: %s", status["last_result"])
        if self.hass is not None and self.platform is not None:
            self.async_write_ha_state()

    async def _async_run(self, capture: MicCapture, retry: bool) -> None:
        try:
            # The service that started the conversation sets the state when it
            # returns; the pipeline's own states come after that.
            await asyncio.sleep(0)
            # From speech-to-text to the spoken answer: the stages a satellite has by default.
            await self.async_accept_pipeline_from_satellite(self._async_audio(capture, retry))
        except HomeAssistantError as err:
            _LOGGER.warning("Assist could not run on the C300X: %s", err)
        finally:
            self._release_mic()

    async def _async_audio(self, capture: MicCapture, retry: bool) -> AsyncGenerator[bytes]:
        """The microphone's sound for the pipeline, until the capture ends or is closed."""

        started = time.monotonic()
        try:
            while True:
                try:
                    async for sound in capture.audio():
                        if self._panel_voice:
                            self._panel_voice.audio(sound)
                        yield sound
                except C300XAgentApiError as err:
                    _LOGGER.warning("The C300X microphone stream broke off: %s", err)
                    return
                if self._capture is not capture:
                    # Closed here: the pipeline has what it needs.
                    return
                # Ended by the agent: there is nothing left to stop.
                self._capture = None
                if not retry or time.monotonic() - started >= _EARLY_YIELD_SECONDS:
                    return
                retry = False
                again = await self._async_open_again()
                if again is None:
                    return
                capture = again
                if not self._mic_taken:
                    # Given back while the second capture started.
                    return
                self._capture = again
        finally:
            # Also when the pipeline stops taking sound: the stop follows from its events.
            capture.close()

    async def _async_open_again(self) -> MicCapture | None:
        """A second capture after the station cut the first one off for its touch tone."""

        if not await self._async_yielded():
            return None
        try:
            await asyncio.sleep(_RETRY_AFTER_SECONDS)
            return await self._api.async_open_mic(cue=self._cue())
        except C300XAgentApiError as err:
            _LOGGER.debug("The C300X microphone was not started again: %s", err)
            return None

    @callback
    def _release_mic(self) -> None:
        """Close the capture and let the agent set the station's sound path back."""

        capture, self._capture = self._capture, None
        if capture is not None:
            capture.close()
        if self._mic_taken:
            self._mic_taken = False
            self._settling = self._entry.async_create_background_task(
                self.hass, self._async_settle_mic(stop=capture is not None),
                f"{self.entity_id} microphone off",
            )

    async def _async_settle_mic(self, *, stop: bool) -> None:
        """End the capture on the station and wait until the microphone is free."""

        status: MicStatus | None = None
        if stop:
            try:
                status = await self._api.async_stop_mic()
            except C300XAgentApiError as err:
                # The closed connection ends the capture as well.
                _LOGGER.debug("The C300X microphone stop was not answered: %s", err)
        deadline = time.monotonic() + _MIC_FREE_SECONDS
        first = True
        while (status is None or status["busy"]) and time.monotonic() < deadline:
            if not first:
                await asyncio.sleep(_MIC_FREE_POLL_SECONDS)
            first = False
            try:
                status = await self._api.async_mic_status()
            except C300XAgentApiError:
                status = None
        if status is not None:
            self._set_mic_status(status)

    async def _async_end_listening(self) -> None:
        """End a running conversation before the station plays something else."""

        self._panel_voice = None
        for task in (self._listening, self._answering):
            if task is not None and not task.done():
                task.cancel()
                await asyncio.wait({task})
        self._release_mic()
        if self._settling is not None:
            await asyncio.wait({self._settling})

    @callback
    def on_pipeline_event(self, event: PipelineEvent) -> None:
        """Close the microphone when the pipeline has heard enough; play its answer."""

        if self._panel_voice:
            self._panel_voice.event(event.type, event.data or {})
        if event.type in _MIC_OVER:
            self._release_mic()
        if event.type is PipelineEventType.RUN_START:
            self._answer_started = False
            self._follow_up = False
        elif event.type is PipelineEventType.INTENT_END:
            intent: Any = (event.data or {}).get("intent_output") or {}
            self._follow_up = intent.get("continue_conversation") is True
        elif event.type is PipelineEventType.TTS_END:
            output: Any = (event.data or {}).get("tts_output") or {}
            url = output.get("url")
            if isinstance(url, str) and url:
                self._answer_started = True
                self._answering = self._entry.async_create_background_task(
                    self.hass, self._async_answer(url, self._follow_up), f"{self.entity_id} answer",
                )
        elif event.type is PipelineEventType.ERROR:
            _LOGGER.debug("Assist pipeline error on the C300X: %s", (event.data or {}).get("code"))
        elif (
            event.type is PipelineEventType.RUN_END
            and not self._answer_started
            and self.state == AssistSatelliteState.RESPONDING
        ):
            # The answer's speech failed: nothing will be played.
            self.tts_response_finished()

    async def _async_answer(self, url: str, follow_up: bool) -> None:
        """Play the pipeline's answer once the microphone is free, then be idle.

        After an answer that asked something back and was played to its end
        the station listens again; a door call that took the speaker ends
        the conversation.
        """

        result = ""
        try:
            if self._settling is not None:
                await asyncio.wait({self._settling})
            result = await self._queue.async_play_and_wait(
                url, entity_id=self.entity_id, stop_on_cancel=self._panel_voice is not None,
            )
        except asyncio.CancelledError:
            self.tts_response_finished()
            raise
        except HomeAssistantError as err:
            _LOGGER.warning("The C300X did not play the answer of Assist: %s", err)
        self.tts_response_finished()
        if follow_up and result == SPEAKER_RESULT_PLAYED:
            await self._async_follow_up()

    async def _async_follow_up(self) -> None:
        """Listen for what is said to the assistant's question, like a started conversation."""

        if self._listening is not None and not self._listening.done():
            # The run that made the answer ends with it.
            await asyncio.wait({self._listening})
        try:
            await self._async_start_listening(local=False)
        except HomeAssistantError as err:
            # A ring, a call or a view has the station: the conversation is over.
            _LOGGER.info(
                "The C300X does not listen for the answer to Assist's question: %s",
                err.translation_key or err,
            )

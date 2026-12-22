"""Quick reply: Home Assistant answers a ring, says one sentence at the unit and hangs up."""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)

from custom_components.bticino_c300x import (
    call_reply,
    reply_support,
    ring_talkback,
    service_authorization,
)
from custom_components.bticino_c300x.agent_contracts import Call, CallsPayload
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiResponseError,
    C300XCallNotCurrentError,
    C300XRingCallNotActiveError,
)
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.entry_locks import clear_entry_locks, entry_lock
from custom_components.bticino_c300x.notify_speech import SpeechUnavailableError
from custom_components.bticino_c300x.services import (
    _C300XServiceHandlers,
    _register_base_services,
)
from custom_components.bticino_c300x.use_cases import call_reply as use_case
from custom_components.bticino_c300x.use_cases.call_reply import CallReplyUseCase
from custom_components.bticino_c300x.use_cases.ring_capture import _capture_lock
from tests.test_talkback_session import tone

CALL_ID = "0badc0de-3"
CAMERA = "camera.c300x-0123456789ab_doorbell_camera"
MESSAGE = "Please leave the parcel at the door."


class Station:
    """The agent as the reply sees it: one call, its sound path and what was asked of it."""

    def __init__(self, *, state: str | None = "ringing", kind: str = "ring", answered_by: str | None = None) -> None:
        self.call: Call | None = None if state is None else Call(
            call_id=CALL_ID, kind=kind, state=state, unit="20", attribution="caller_frame",
            answered_by=answered_by, end_reason=None, can_hangup=True, press_seq=1,
        )
        self.asked: list[str] = []
        self.clients = 0
        self.status: dict[str, Any] = {}
        self.listening = False
        self.answer_error: Exception | None = None
        self.answer_reaches_station = True
        self.hangup_error: Exception | None = None
        # The calls read fails, or names no current call although one runs.
        self.calls_error: Exception | None = None
        self.names_no_current_call = False
        self.async_set_doorstation_audio_level = AsyncMock()

    @property
    def answered(self) -> bool:
        return self.call is not None and self.call.state == "answered"

    async def async_calls(self) -> CallsPayload:
        if self.calls_error is not None:
            raise self.calls_error
        return CallsPayload(
            raw={}, boot_id="boot",
            current_call_id=self.call.call_id if self.call and not self.names_no_current_call else None,
            calls=(self.call,) if self.call else (), station_state=None,
        )

    async def async_call_action_target(self, call_id: str | None, action: str, *, unit: str | None = None) -> str:
        assert action == "answer"
        if self.call is None or call_id != self.call.call_id or unit != self.call.unit:
            raise C300XCallNotCurrentError("not this unit's", self.call.call_id if self.call else None)
        return self.call.call_id

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        return {
            "media_owner": "ring", "audio_stream_path": "/doorbell-audio",
            "bridge": {
                "media_owner": "ring", "clients": self.clients, "ring_answered": self.answered,
                "ring_audio_active": self.answered, "device_audio_codec": "pcmu",
            },
            **self.status,
        }

    async def async_doorbell_call_status(self) -> dict[str, Any]:
        return {
            "answered": self.answered, "audio_active": self.answered,
            "answer_requested": self.answered, "talkback_ready": self.answered and self.listening,
        }

    async def async_answer_doorbell_call(self, call_id: str | None = None, *, unit: str | None = None) -> dict[str, Any]:
        self.asked.append(f"answer {call_id} {unit}")
        assert self.call is not None
        if self.answer_error is None or self.answer_reaches_station:
            self.call = replace(self.call, state="answered", answered_by="ha")
        if self.answer_error is not None:
            raise self.answer_error
        return {"ok": True}

    async def async_hangup_doorbell_call(self, call_id: str | None = None, *, unit: str | None = None) -> dict[str, Any]:
        self.asked.append(f"hangup {call_id}")
        if self.hangup_error is not None:
            raise self.hangup_error
        if self.call is None or self.call.call_id != call_id:
            raise C300XCallNotCurrentError("over", None)
        self.call = None
        return {"ok": True}


class Lab:
    """One station in a real Home Assistant, with the sentence and the listener stood in."""

    def __init__(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, station: Station | None = None) -> None:
        self.station = station or Station()
        self._config_dir = str(tmp_path)
        self.user = SimpleNamespace(is_admin=True, permissions=SimpleNamespace(check_entity=lambda *_: False))
        self.entry = SimpleNamespace(
            entry_id="reply-test",
            data={
                "video_enabled": True, "station_id": "c300x-0123456789ab", "agent_host": "192.0.2.10",
                "outdoor_units": {"default_unit": "20", "units": [{"id": "20", "where": "20", "default": True}]},
            },
            options={},
            state=ConfigEntryState.LOADED,
            runtime_data=SimpleNamespace(
                api=self.station, capabilities={"doorbell_call": {"supported": True}},
                resources=SimpleNamespace(closed=False, media_session_count=lambda: 0),
            ),
        )
        registry = SimpleNamespace(
            async_get_entity_id=lambda domain, _platform, unique: f"{domain}.{unique}",
            async_get=lambda _entity_id: SimpleNamespace(disabled_by=None),
        )
        monkeypatch.setattr(service_authorization.er, "async_get", lambda _hass: registry)
        self.readiness = "ready"
        monkeypatch.setattr(call_reply, "media_readiness", lambda _entry: {"status": self.readiness})
        self.speech: bytes | Exception = tone(0.1)
        self.spoken: list[tuple[str, str | None, str | None]] = []

        async def speech(_hass: Any, _entry: Any, message: str, *, engine: str | None, language: str | None) -> bytes:
            self.station.asked.append("speech")
            self.spoken.append((message, engine, language))
            if isinstance(self.speech, Exception):
                raise self.speech
            return self.speech

        monkeypatch.setattr(use_case, "async_reply_speech", speech)

        async def listen(rtsp_url: str) -> None:
            self.station.asked.append(f"listen {rtsp_url}")
            self.station.listening = self.listens
            self.speaking.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.station.listening = False
                self.station.asked.append("listener closed")

        self.listens = True
        monkeypatch.setattr(call_reply, "_async_listen", listen)
        self.packets: list[bytes] = []
        self.on_packet: Any = None

        def sendto(data: bytes, _target: Any) -> None:
            self.packets.append(data)
            if self.on_packet is not None:
                self.on_packet()

        sock = SimpleNamespace(sendto=sendto, close=lambda: None)
        monkeypatch.setattr(ring_talkback, "_open_talkback_socket", lambda _host: (sock, ("192.0.2.10", 40004)))
        monkeypatch.setattr(ring_talkback, "_ANNOUNCEMENT_PREROLL_SECONDS", 0.04)
        monkeypatch.setattr(ring_talkback, "_TALKBACK_READY_TIMEOUT_SECONDS", 0.3)
        monkeypatch.setattr(use_case, "_ANSWER_READY_TIMEOUT_SECONDS", 0.3)
        monkeypatch.setattr(call_reply, "_TAIL_SECONDS", 0.04)
        monkeypatch.setattr(threading.Event, "wait", lambda event, _timeout=None: event.is_set())

    def start(self) -> None:
        """Home Assistant and its events belong to the loop of the test."""

        self.hass = HomeAssistant(self._config_dir)
        self.hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=self.user))
        self.hass.config_entries = SimpleNamespace(
            async_entries=lambda _domain: [self.entry], async_loaded_entries=lambda _domain: [self.entry],
        )
        _register_base_services(self.hass, _C300XServiceHandlers(self.hass))
        self.speaking = asyncio.Event()

    async def reply(self, **data: Any) -> Any:
        context = data.pop("context", None)
        return await self.hass.services.async_call(
            DOMAIN, "reply_to_call", {"message": MESSAGE, **data},
            blocking=True, return_response=True, context=context,
        )

    @property
    def stop_counts(self) -> dict[str, int]:
        return dict(getattr(self.entry.runtime_data.resources, "media_stop_counts", {}))


@pytest.fixture
def lab(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    labs: list[Lab] = []

    def make(station: Station | None = None) -> Lab:
        labs.append(Lab(tmp_path, monkeypatch, station))
        return labs[-1]

    yield make
    clear_entry_locks("reply-test")


def run(lab: Lab, scenario: Any) -> Any:
    async def main() -> Any:
        lab.start()
        try:
            return await scenario()
        finally:
            await lab.hass.async_stop(force=True)

    return asyncio.run(main())


def key(error: pytest.ExceptionInfo[Any]) -> str:
    return str(error.value.translation_key)


@pytest.mark.parametrize("change", [
    "none", "stale", "during_tts", "after_answer", "during_talkback", "already_answered", "timeout",
])
def test_automatic_reply_is_bound_to_the_triggering_press(lab: Any, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    this = lab()
    station = this.station
    original = use_case.async_reply_speech
    sent = []

    async def speak(*args: Any, **kwargs: Any) -> bytes:
        result = await original(*args, **kwargs)
        if change == "during_tts":
            station.call = replace(station.call, press_seq=2)
        return result

    async def action(call_id: str, unit: str | None, press: int, kind: str) -> None:
        assert (call_id, unit, press) == (CALL_ID, None, 1)
        sent.append(kind)
        if kind == "answer":
            await station.async_answer_doorbell_call(call_id)
            if change == "after_answer":
                station.call = replace(station.call, press_seq=2)
        else:
            await station.async_hangup_doorbell_call(call_id)

    monkeypatch.setattr(use_case, "async_reply_speech", speak)
    station.async_capture_ring_action = action
    if change == "during_talkback":
        status = station.async_doorbell_call_status

        async def changed_press() -> dict[str, Any]:
            result = await status()
            if result["talkback_ready"]:
                station.call = replace(station.call, press_seq=2)
            return result

        station.async_doorbell_call_status = changed_press
    if change == "timeout":
        station.answer_error = TimeoutError("no response after answering")
    if change == "already_answered":
        station.call = replace(station.call, state="answered", answered_by="ha")

    async def scenario() -> None:
        reply = this.reply(call_id=CALL_ID, press_seq=2 if change == "stale" else 1)
        if change == "none":
            assert (await reply)["played"]
        elif change == "timeout":
            with pytest.raises(HomeAssistantError):
                await reply
        else:
            with pytest.raises(ServiceValidationError):
                await reply

    run(this, scenario)
    assert sent == {
        "none": ["answer", "hangup"], "timeout": ["answer", "hangup"], "after_answer": ["answer"],
        "during_talkback": ["answer"],
    }.get(change, [])
    assert bool(this.packets) == (change == "none")


def test_a_ringing_call_is_answered_spoken_to_and_hung_up(lab: Any) -> None:
    this = lab()
    station = this.station

    async def scenario() -> Any:
        return await this.reply(call_id=CALL_ID, tts_engine="tts.piper", language="de")

    assert run(this, scenario) == {"call_id": CALL_ID, "played": True, "duration": 0.1}
    # The sentence is made first, while the visitor still rings.
    assert station.asked == [
        "speech", f"answer {CALL_ID} None", "listen rtsp://192.0.2.10:6554/doorbell-audio",
        "listener closed", f"hangup {CALL_ID}",
    ]
    assert this.spoken == [(MESSAGE, "tts.piper", "de")]
    # PCMU as the station runs it: lead-in, the sentence, the tail.
    assert {packet[1] & 0x7F for packet in this.packets} == {0}
    assert len(this.packets) in range(2 + 5 + 2, 2 + 6 + 2 + 1)
    assert station.call is None
    assert this.stop_counts == {}
    assert not entry_lock("reply-test", "ring_capture").locked()


def test_the_current_call_is_taken_without_a_call_id_and_the_options_speak(lab: Any) -> None:
    this = lab()

    async def scenario() -> Any:
        return await this.reply()

    assert run(this, scenario)["played"] is True
    assert this.spoken == [(MESSAGE, None, None)]


@pytest.mark.parametrize("station", [
    Station(state=None), Station(kind="view", state="viewing"), Station(state="ended"),
])
def test_without_a_ringing_call_nothing_is_made_or_sent(lab: Any, station: Station) -> None:
    this = lab(station)

    async def scenario() -> None:
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "reply_call_not_ringing"

    run(this, scenario)
    assert station.asked == []


def test_another_call_than_the_current_one_is_refused(lab: Any) -> None:
    this = lab()

    async def scenario() -> None:
        with pytest.raises(ServiceValidationError) as error:
            await this.reply(call_id="0badc0de-9")
        assert key(error) == "call_not_current"

    run(this, scenario)
    assert this.station.asked == []


@pytest.mark.parametrize(("unit", "replied"), [("20", True), ("21", False)])
def test_a_unit_target_replies_only_to_a_call_of_that_unit(lab: Any, unit: str, replied: bool) -> None:
    this = lab()

    async def scenario() -> None:
        reply = CallReplyUseCase(this.hass, this.entry).reply(MESSAGE, unit_id=unit)
        if replied:
            assert (await reply)["played"] is True
            assert f"answer {CALL_ID} 20" in this.station.asked
        else:
            with pytest.raises(ServiceValidationError) as error:
                await reply
            assert key(error) == "call_not_current"
            assert this.station.asked == []

    run(this, scenario)


def test_a_call_answered_at_the_station_is_left_alone(lab: Any) -> None:
    this = lab(Station(state="answered", answered_by="station"))

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "station_busy"

    run(this, scenario)
    assert this.station.asked == []


def test_a_call_home_assistant_answered_is_spoken_into_and_ended(lab: Any) -> None:
    this = lab(Station(state="answered", answered_by="ha"))

    async def scenario() -> Any:
        return await this.reply()

    assert run(this, scenario)["played"] is True
    assert not any(asked.startswith("answer") for asked in this.station.asked)
    assert this.station.asked[-1] == f"hangup {CALL_ID}"


def test_a_conversation_at_a_card_is_not_spoken_into(lab: Any) -> None:
    this = lab(Station(state="answered", answered_by="ha"))
    this.station.clients = 1

    async def scenario() -> None:
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "call_reply_busy"

    run(this, scenario)
    assert this.station.asked == []


def test_a_ring_that_cards_watch_is_answered(lab: Any) -> None:
    this = lab()
    this.station.clients = 2
    this.entry.runtime_data.resources.media_session_count = lambda: 2

    async def scenario() -> Any:
        return await this.reply()

    assert run(this, scenario)["played"] is True


@pytest.mark.parametrize("status", [
    {"external_media_active": True},
    {"media_owner": "home_call", "bridge": {"media_owner": "home_call", "clients": 0}},
])
def test_a_station_whose_sound_is_taken_is_busy(lab: Any, status: dict[str, Any]) -> None:
    this = lab()
    this.station.status = status

    async def scenario() -> None:
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "call_reply_busy"

    run(this, scenario)
    assert this.station.asked == []


def test_a_station_that_stops_its_media_is_busy(lab: Any) -> None:
    this = lab()
    this.entry.runtime_data.resources.media_stop_counts = {"doorbell": 1}

    async def scenario() -> None:
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "call_reply_busy"

    run(this, scenario)
    assert this.station.asked == []


def test_a_sentence_that_cannot_be_made_leaves_the_call_ringing(lab: Any) -> None:
    this = lab()
    this.speech = HomeAssistantError(translation_domain=DOMAIN, translation_key="reply_speech_unavailable")

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "reply_speech_unavailable"

    run(this, scenario)
    assert this.station.asked == ["speech"]
    assert this.station.call is not None and this.station.call.state == "ringing"


def test_a_visitor_who_left_while_the_sentence_was_made_is_not_answered(lab: Any) -> None:
    this = lab()

    async def scenario() -> None:
        async def slow_speech(*_args: Any, **_options: Any) -> bytes:
            this.station.call = None
            return tone(0.1)

        use_case.async_reply_speech = slow_speech  # the fixture's patch is undone with it
        with pytest.raises(ServiceValidationError) as error:
            await this.reply(call_id=CALL_ID)
        assert key(error) == "call_not_current"

    run(this, scenario)
    assert this.station.asked == []


def test_talkback_that_never_opens_ends_the_answered_call(lab: Any) -> None:
    this = lab()
    this.listens = False

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "reply_talkback_not_ready"

    run(this, scenario)
    assert this.packets == []
    assert this.station.asked[-2:] == ["listener closed", f"hangup {CALL_ID}"]
    assert this.station.call is None
    assert this.stop_counts == {}


def test_a_call_whose_sound_never_starts_is_ended(lab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    this = lab()

    async def no_sound() -> dict[str, Any]:
        return {"answered": True, "audio_active": False, "answer_requested": True, "talkback_ready": False}

    monkeypatch.setattr(this.station, "async_doorbell_call_status", no_sound)

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "reply_talkback_not_ready"

    run(this, scenario)
    assert this.station.asked == ["speech", f"answer {CALL_ID} None", f"hangup {CALL_ID}"]


def test_a_refused_answer_leaves_the_ring_alone(lab: Any) -> None:
    this = lab()
    this.station.answer_error = C300XRingCallNotActiveError("no ring leg")
    this.station.answer_reaches_station = False

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "ring_call_not_active"

    run(this, scenario)
    assert this.station.asked == ["speech", f"answer {CALL_ID} None"]
    assert this.station.call is not None and this.station.call.state == "ringing"


def test_an_answer_that_failed_on_its_way_but_arrived_is_hung_up(lab: Any) -> None:
    this = lab()
    this.station.answer_error = TimeoutError("no reply from the agent")

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "agent_command_failed"

    run(this, scenario)
    assert this.station.asked == ["speech", f"answer {CALL_ID} None", f"hangup {CALL_ID}"]
    assert this.station.call is None


@pytest.mark.parametrize("outcome", ["lost", "cancel", "display", "new_press"])
def test_reply_waits_for_the_answer_owner(lab: Any, outcome: str) -> None:
    this = lab()
    station = this.station
    calls = station.async_calls
    sent = []

    async def action(call_id, unit, press, kind):
        sent.append(kind)
        if kind == "answer":
            if outcome == "cancel":
                raise asyncio.CancelledError
            raise TimeoutError

    async def read():
        snapshot = await calls()
        if sent and station.call.state == "ringing":
            station.call = replace(
                station.call, state="answered", answered_by="display" if outcome == "display" else "ha",
                press_seq=2 if outcome == "new_press" else 1,
            )
        return snapshot

    station.async_calls = read
    station.async_capture_ring_action = action

    async def scenario() -> None:
        with pytest.raises(asyncio.CancelledError if outcome == "cancel" else HomeAssistantError):
            await this.reply(call_id=CALL_ID, press_seq=1)

    run(this, scenario)
    assert sent == (["answer", "hangup"] if outcome in ("lost", "cancel") else ["answer"])
    assert not this.packets


@pytest.mark.parametrize("bound", [False, True])
def test_cancel_after_answer_acceptance_closes_the_owned_call(lab: Any, bound: bool) -> None:
    this = lab()
    station = this.station

    async def scenario() -> None:
        accepted = asyncio.Event()
        answer = station.async_answer_doorbell_call

        async def delayed(call_id: str, **kwargs: Any) -> None:
            await answer(call_id, **kwargs)
            accepted.set()
            await asyncio.Event().wait()

        async def capture(call_id: str, unit: str | None, press: int, kind: str) -> None:
            assert (call_id, unit, press) == (CALL_ID, None, 1)
            if kind == "answer":
                await delayed(call_id)
            else:
                await station.async_hangup_doorbell_call(call_id)

        station.async_capture_ring_action = capture
        station.async_answer_doorbell_call = delayed
        task = asyncio.create_task(this.reply(call_id=CALL_ID, **({"press_seq": 1} if bound else {})))
        await asyncio.wait_for(accepted.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert station.call is None

    run(this, scenario)


def test_a_sentence_that_cannot_be_played_ends_the_call(lab: Any, caplog: pytest.LogCaptureFixture) -> None:
    this = lab()
    this.speech = b"not a sound"
    this.station.hangup_error = OSError("agent away")

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error, caplog.at_level(logging.WARNING):
            await this.reply()
        # The reason the sentence was not heard, not the failed hang-up after it.
        assert key(error) == "reply_not_played"

    run(this, scenario)
    assert this.station.asked[-1] == f"hangup {CALL_ID}"
    assert "the hang-up of its call failed too" in caplog.text
    assert not entry_lock("reply-test", "ring_capture").locked()


def test_a_hang_up_that_fails_after_the_sentence_is_an_error(lab: Any) -> None:
    this = lab()
    this.station.hangup_error = OSError("agent away")

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "agent_command_failed"

    run(this, scenario)


def test_a_call_that_ended_during_the_sentence_was_not_played(lab: Any) -> None:
    this = lab()
    this.entry.runtime_data.resources.prepare_doorbell_video_stop = AsyncMock()

    def visitor_leaves() -> None:
        if len(this.packets) == 4:
            this.station.call = None

    this.on_packet = visitor_leaves

    async def scenario() -> Any:
        return await this.reply()

    # Sent in full, but nobody can say how much of it the visitor heard.
    assert run(this, scenario) == {"call_id": CALL_ID, "played": False, "duration": 0.1}
    # No current call is no proof that this one is over: the agent is asked and refuses.
    assert [asked for asked in this.station.asked if asked.startswith("hangup")] == [f"hangup {CALL_ID}"]
    this.entry.runtime_data.resources.prepare_doorbell_video_stop.assert_not_awaited()


def test_a_new_ring_after_the_replied_call_keeps_its_card_media(lab: Any) -> None:
    this = lab()
    this.entry.runtime_data.resources.prepare_doorbell_video_stop = AsyncMock()

    def next_visitor_rings() -> None:
        if len(this.packets) == 4:
            assert this.station.call is not None
            this.station.call = replace(this.station.call, call_id="0badc0de-4", state="ringing", answered_by=None)

    this.on_packet = next_visitor_rings

    async def scenario() -> Any:
        return await this.reply()

    assert run(this, scenario)["played"] is False
    # The card that shows the new ring keeps its picture, and the new ring is not hung up.
    this.entry.runtime_data.resources.prepare_doorbell_video_stop.assert_not_awaited()
    assert not [asked for asked in this.station.asked if asked.startswith("hangup")]
    assert this.station.call is not None and this.station.call.call_id == "0badc0de-4"


@pytest.mark.parametrize("trouble", [
    TimeoutError("the agent does not answer"),
    C300XAgentApiResponseError("device agent returned malformed calls"),
    # The agent's answer has no current call, for example with an entry Home Assistant cannot read.
    None,
])
def test_an_answered_call_is_hung_up_also_when_the_agent_cannot_name_the_current_call(
    lab: Any, trouble: Exception | None,
) -> None:
    this = lab()

    async def prepare_stop() -> None:
        this.station.asked.append("media closed")

    this.entry.runtime_data.resources.prepare_doorbell_video_stop = prepare_stop

    def agent_stumbles() -> None:
        if len(this.packets) == 4:
            this.station.calls_error = trouble
            this.station.names_no_current_call = trouble is None

    this.on_packet = agent_stumbles

    async def scenario() -> Any:
        return await this.reply()

    assert run(this, scenario)["played"] is True
    # Hung up once; the media closes only after the agent took the hang-up of this call.
    assert this.station.asked[-3:] == ["listener closed", f"hangup {CALL_ID}", "media closed"]
    assert this.station.call is None


def test_the_media_of_the_replied_call_closes_before_its_hang_up(lab: Any) -> None:
    this = lab()

    async def prepare_stop() -> None:
        this.station.asked.append("media closed")

    this.entry.runtime_data.resources.prepare_doorbell_video_stop = prepare_stop

    async def scenario() -> Any:
        return await this.reply()

    assert run(this, scenario)["played"] is True
    assert this.station.asked[-2:] == ["media closed", f"hangup {CALL_ID}"]


def test_one_reply_at_a_time_and_never_beside_a_capture(lab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    this = lab()
    release = asyncio.Event()

    async def held(_entry: Any, _host: str, _source: Any, _stop: Any, **_options: Any) -> float:
        this.speaking.set()
        await release.wait()
        return 1.5

    monkeypatch.setattr(call_reply, "async_play_talkback_when_ready", held)

    async def scenario() -> Any:
        first = asyncio.create_task(this.reply())
        await this.speaking.wait()
        # The capture's lock is the reply's: a capture started now is refused as busy.
        assert _capture_lock("reply-test") is entry_lock("reply-test", "ring_capture")
        assert _capture_lock("reply-test").locked()
        assert this.stop_counts == {"doorbell": 1}
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "call_reply_busy"
        assert this.station.asked.count("speech") == 1
        release.set()
        return await first

    assert run(this, scenario) == {"call_id": CALL_ID, "played": True, "duration": 1.5}


def test_a_running_capture_refuses_a_reply(lab: Any) -> None:
    this = lab()

    async def scenario() -> None:
        async with _capture_lock("reply-test"):
            with pytest.raises(ServiceValidationError) as error:
                await this.reply()
            assert key(error) == "call_reply_busy"

    run(this, scenario)
    assert this.station.asked == []


def test_a_cancelled_reply_still_hangs_up(lab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    this = lab()

    async def endless(*_args: Any, **_options: Any) -> float:
        this.speaking.set()
        await asyncio.Event().wait()
        return 0.0

    monkeypatch.setattr(call_reply, "async_play_talkback_when_ready", endless)

    async def scenario() -> None:
        reply = asyncio.create_task(CallReplyUseCase(this.hass, this.entry).reply(MESSAGE))
        await this.speaking.wait()
        reply.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reply

    run(this, scenario)
    assert this.station.asked[-2:] == ["listener closed", f"hangup {CALL_ID}"]
    assert this.stop_counts == {}
    assert not entry_lock("reply-test", "ring_capture").locked()


def test_a_sentence_that_never_ends_is_cut_and_the_call_ended(lab: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    this = lab()
    monkeypatch.setattr(call_reply, "_PLAY_TIMEOUT_SECONDS", 0.05)

    async def endless(*_args: Any, **_options: Any) -> float:
        await asyncio.Event().wait()
        return 0.0

    monkeypatch.setattr(call_reply, "async_play_talkback_when_ready", endless)

    async def scenario() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await this.reply()
        assert key(error) == "reply_not_played"

    run(this, scenario)
    assert this.station.asked[-1] == f"hangup {CALL_ID}"


def test_a_station_without_ring_calls_refuses_before_anything_is_asked(lab: Any) -> None:
    this = lab()
    this.entry.runtime_data.capabilities = {"doorbell_call": {"supported": False}}

    async def scenario() -> None:
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "doorbell_video_not_available"

    run(this, scenario)
    assert this.station.asked == []


@pytest.mark.parametrize(("readiness", "replied"), [
    ("ready", True), ("warning", True), ("blocked", False), ("unavailable", False),
])
def test_media_readiness_decides_whether_a_reply_is_tried(lab: Any, readiness: str, replied: bool) -> None:
    this = lab()
    this.readiness = readiness

    async def scenario() -> None:
        if replied:
            assert (await this.reply())["played"] is True
            return
        with pytest.raises(ServiceValidationError) as error:
            await this.reply()
        assert key(error) == "reply_media_not_ready"
        assert this.station.asked == []

    run(this, scenario)


@pytest.mark.parametrize(("allowed", "replied"), [({CAMERA}, True), (set(), False)])
def test_who_may_answer_may_reply(lab: Any, allowed: set[str], replied: bool) -> None:
    this = lab()
    this.user.is_admin = False
    this.user.permissions.check_entity = lambda entity_id, _policy: entity_id in allowed

    async def scenario() -> None:
        context = Context(user_id="resident")
        if replied:
            assert (await this.reply(context=context))["played"] is True
            return
        with pytest.raises(Unauthorized):
            await this.reply(context=context)
        assert this.station.asked == []

    run(this, scenario)


@pytest.mark.parametrize(("data", "said"), [
    ({"message": "  Back in\tfive\nminutes.  "}, "Back in five minutes."),
    ({"message": "x" * 200}, "x" * 200),
    ({"message": ""}, None), ({"message": " \n "}, None), ({"message": "x" * 201}, None),
    ({"message": 5}, None), ({"message": None}, None), ({}, None),
    ({"message": "Hello.", "call_id": "not a call"}, None),
    ({"message": "Hello.", "volume": 3}, None),
])
def test_the_message_is_one_bounded_line(lab: Any, data: dict[str, Any], said: str | None) -> None:
    this = lab()

    async def scenario() -> None:
        call = this.hass.services.async_call(DOMAIN, "reply_to_call", data, blocking=True, return_response=True)
        if said is None:
            with pytest.raises(Exception) as error:  # noqa: PT011 - the schema refuses the data
                await call
            assert "Invalid" in type(error.value).__name__ or isinstance(error.value, ServiceValidationError)
            assert this.station.asked == []
        else:
            await call
            assert this.spoken[0][0] == said

    run(this, scenario)


def test_the_reply_needs_no_response_to_be_asked_for(lab: Any) -> None:
    this = lab()

    async def scenario() -> Any:
        return await this.hass.services.async_call(DOMAIN, "reply_to_call", {"message": MESSAGE}, blocking=True)

    assert run(this, scenario) is None
    assert this.station.asked[-1] == f"hangup {CALL_ID}"


# The parts of the reply.


def entry_for_parts() -> Any:
    return SimpleNamespace(
        entry_id="parts", data={"agent_host": "192.0.2.10"}, options={},
        runtime_data=SimpleNamespace(api=SimpleNamespace(), event_state=SimpleNamespace(audio_codec=None)),
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    from homeassistant.components import tts

    state = SimpleNamespace(asked=[], media=("mp3", b"sound"), error=None, resolved=[])

    def media_id(_hass: Any, _entry: Any, message: str, *, engine: str | None, language: str | None) -> str:
        state.resolved.append((message, engine, language))
        if state.error is not None:
            raise state.error
        return "media-source://tts/tts.piper?message=hello"

    async def audio(_hass: Any, media_source_id: str) -> tuple[str, bytes]:
        state.asked.append(media_source_id)
        if isinstance(state.media, Exception):
            raise state.media
        if state.media is None:
            await asyncio.Event().wait()
        return state.media

    monkeypatch.setattr(call_reply, "speech_media_id", media_id)
    monkeypatch.setattr(tts, "async_get_media_source_audio", audio)
    return state


def speech(**options: Any) -> bytes:
    options = {"engine": None, "language": None, **options}
    return asyncio.run(call_reply.async_reply_speech(SimpleNamespace(), entry_for_parts(), MESSAGE, **options))


def test_the_sentence_is_the_sound_of_the_engine(engine: SimpleNamespace) -> None:
    assert speech(engine="tts.piper", language="de") == b"sound"
    assert engine.resolved == [(MESSAGE, "tts.piper", "de")]
    assert engine.asked == ["media-source://tts/tts.piper?message=hello"]


@pytest.mark.parametrize(("media", "kind"), [
    (RuntimeError("the provider said something long and private"), HomeAssistantError),
    (HomeAssistantError("engine failed"), HomeAssistantError),
    (KeyError("tts_manager"), HomeAssistantError),
    (("mp3", b""), HomeAssistantError),
    (("wav", b"x" * (8 * 1024 * 1024 + 1)), HomeAssistantError),
])
def test_an_engine_that_fails_is_named_without_its_words(engine: SimpleNamespace, media: Any, kind: type) -> None:
    engine.media = media
    with pytest.raises(kind) as error:
        speech()
    assert key(error) == "reply_speech_unavailable"
    # The provider's own words stay in the log's traceback, not in the message.
    assert set(error.value.translation_placeholders) == {"model"}


def test_an_engine_that_does_not_answer_is_given_up(engine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    engine.media = None
    monkeypatch.setattr(call_reply, "_SPEECH_TIMEOUT_SECONDS", 0.05)
    with pytest.raises(HomeAssistantError) as error:
        speech()
    assert key(error) == "reply_speech_unavailable"


def test_no_engine_and_a_language_it_cannot_speak_are_the_callers_to_fix(engine: SimpleNamespace) -> None:
    engine.error = SpeechUnavailableError()
    with pytest.raises(ServiceValidationError) as error:
        speech()
    assert key(error) == "reply_speech_unavailable"
    engine.error = SpeechUnavailableError("xx")
    with pytest.raises(ServiceValidationError) as error:
        speech(language="xx")
    assert key(error) == "reply_language_unsupported"
    assert error.value.translation_placeholders["language"] == "xx"
    assert engine.asked == []


@pytest.mark.parametrize(("codec", "encodes", "result"), [
    ("pcmu", True, True), ("speex", True, False), ("speex", False, "Speex"), ("pcmu", False, "PCMU"),
])
def test_the_codec_is_checked_before_the_call_is_touched(
    monkeypatch: pytest.MonkeyPatch, codec: str, encodes: bool, result: Any,
) -> None:
    asked: list[bool] = []

    def available(codec_pcmu: bool) -> bool:
        asked.append(codec_pcmu)
        return encodes

    monkeypatch.setattr(reply_support, "talkback_encoder_available", available)
    monkeypatch.setattr(reply_support, "_ENCODABLE", {})
    check = call_reply.async_reply_codec_is_pcmu(entry_for_parts(), {"bridge": {"device_audio_codec": codec}})
    if isinstance(result, bool):
        assert asyncio.run(check) is result
    else:
        with pytest.raises(HomeAssistantError) as error:
            asyncio.run(check)
        assert key(error) == "reply_codec_unavailable"
        assert error.value.translation_placeholders["codec"] == result
    assert asked == [codec == "pcmu"]


def test_the_encoders_are_asked_once_and_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[bool, bool]] = []

    def available(codec_pcmu: bool) -> bool:
        asked.append((codec_pcmu, threading.current_thread() is threading.main_thread()))
        return codec_pcmu

    monkeypatch.setattr(reply_support, "talkback_encoder_available", available)
    monkeypatch.setattr(reply_support, "_ENCODABLE", {})
    entry = entry_for_parts()
    pcmu, speex = {"device_audio_codec": "pcmu"}, {"device_audio_codec": "speex"}
    # Before the encoders were asked nothing is promised.
    assert reply_support.reply_supported(entry, pcmu) is False

    async def scenario() -> None:
        await reply_support.async_prepare_reply_support()
        await reply_support.async_prepare_reply_support()
        assert await reply_support.async_reply_encodable(False) is False

    asyncio.run(scenario())
    assert asked == [(True, False), (False, False)]
    assert reply_support.reply_supported(entry, pcmu) is True
    assert reply_support.reply_supported(entry, speex) is False
    # A station that has not named its codec is not promised a reply.
    assert reply_support.reply_supported(entry, {}) is False
    assert asked == [(True, False), (False, False)]


def test_this_home_assistant_speaks_pcmu(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real PyAV of the tests: PCMU is in every build."""

    monkeypatch.setattr(reply_support, "_ENCODABLE", {})
    asyncio.run(reply_support.async_prepare_reply_support())
    assert reply_support.reply_supported(entry_for_parts(), {"device_audio_codec": "pcmu"}) is True


def test_an_encoder_that_fails_in_any_way_is_not_available(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("no such encoder")

    monkeypatch.setattr(ring_talkback, "_create_talkback_encoder", broken)
    assert ring_talkback.talkback_encoder_available(True) is False


def test_a_codec_the_agent_does_not_name_is_no_guess() -> None:
    with pytest.raises(HomeAssistantError) as error:
        asyncio.run(call_reply.async_reply_codec_is_pcmu(entry_for_parts(), {}))
    assert key(error) == "agent_command_failed"


def test_the_listener_plays_the_calls_sound_to_nowhere(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[Any] = []

    async def ready(rtsp_url: str) -> None:
        ran.append(("ready", rtsp_url))

    async def ffmpeg(command: list[str], **options: Any) -> bytes:
        ran.append((command, options))
        return b""

    monkeypatch.setattr(call_reply, "_async_wait_rtsp_ready", ready)
    monkeypatch.setattr(call_reply, "_async_run_ffmpeg_command", ffmpeg)
    asyncio.run(call_reply._async_listen("rtsp://192.0.2.10:6554/doorbell-audio"))

    assert ran[0] == ("ready", "rtsp://192.0.2.10:6554/doorbell-audio")
    command, options = ran[1]
    assert command[0] == "ffmpeg" and command[-3:] == ["-f", "null", "-"]
    assert command[command.index("-i") + 1] == "rtsp://192.0.2.10:6554/doorbell-audio"
    assert command[command.index("-rtsp_transport") + 1] == "tcp"
    # Bounded by itself, should the reply never stop it.
    assert int(command[command.index("-t") + 1]) < options["command_timeout"] <= 70
    # Nothing is written: no file is named anywhere in the command.
    assert not any(part.endswith((".mp4", ".wav", ".jpg")) for part in command)


def test_a_listener_that_failed_is_the_cause_of_talkback_that_never_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    async def listen(_rtsp_url: str) -> None:
        raise HomeAssistantError("ffmpeg is not installed on Home Assistant")

    async def never_ready(*_args: Any, **_options: Any) -> float:
        await asyncio.sleep(0)
        raise ring_talkback.TalkbackNotReadyError("not ready")

    monkeypatch.setattr(call_reply, "_async_listen", listen)
    monkeypatch.setattr(call_reply, "async_play_talkback_when_ready", never_ready)
    with pytest.raises(HomeAssistantError) as error:
        asyncio.run(call_reply.async_speak_reply(
            entry_for_parts(), {"audio_stream_path": "/doorbell-audio"}, b"sound", codec_pcmu=True,
        ))
    assert key(error) == "reply_talkback_not_ready"
    assert "ffmpeg is not installed" in str(error.value.__cause__)

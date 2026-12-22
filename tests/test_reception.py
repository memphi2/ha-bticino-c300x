"""Exercise the HA action with synthetic local speech engines and an exact call."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import stt
from homeassistant.components.assist_pipeline import pipeline
from homeassistant.components.tts import helper
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized

from custom_components.bticino_c300x import reception_speech
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.entry_locks import clear_entry_locks, entry_lock
from custom_components.bticino_c300x.use_cases import reception
from tests.test_call_reply import CALL_ID, Lab, run

DATA = {
    "call_id": CALL_ID, "press_seq": 1, "pipeline_id": "local", "greeting": "Who is there?",
    "phrase": "parcel delivery", "reply": "Thank you.", "fallback": "Please call later.",
}


@pytest.fixture
def station(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch)
    api = lab.station
    lab.actions = []
    lab.messages = []
    lab.heard = "A PARCEL, delivery!"
    lab.pipeline = SimpleNamespace(
        id="local", language="en", stt_engine="stt.local", tts_engine="tts.local",
        stt_language="en", tts_language="en_US", tts_voice="test",
    )

    async def action(call_id, unit, seq, kind):
        assert (call_id, unit, seq) == (CALL_ID, "20", 1)
        lab.actions.append(kind)
        if kind == "answer":
            assert len(lab.messages) == 3
            await api.async_answer_doorbell_call(call_id)
        else:
            assert kind == "hangup"
            await api.async_hangup_doorbell_call(call_id)

    async def prompt(text, language, options):
        assert language == "en_US" and options == {"voice": "test"}
        lab.messages.append(text)
        return "wav", text.encode()

    async def audio(url, seconds):
        assert url.endswith("/doorbell-audio") and seconds == 8
        yield bytes(320)

    async def recognize(meta, chunks):
        assert meta.sample_rate == 16000 and meta.language == "en"
        assert [chunk async for chunk in chunks] == [bytes(320)]
        return stt.SpeechResult(lab.heard, stt.SpeechResultState.SUCCESS)

    lab.mic = SimpleNamespace(
        platform=SimpleNamespace(platform_name="wyoming"), available=True,
        check_metadata=lambda metadata: True, async_process_audio_stream=recognize,
    )
    lab.voice = SimpleNamespace(
        platform=SimpleNamespace(platform_name="wyoming"), available=True, async_get_tts_audio=prompt,
    )
    api.async_capture_ring_action = action
    monkeypatch.setattr(pipeline, "async_get_pipeline", lambda hass, key: lab.pipeline)
    monkeypatch.setattr(stt, "async_get_speech_to_text_entity", lambda hass, key: lab.mic)
    monkeypatch.setattr(helper, "get_engine_instance", lambda hass, key: lab.voice)
    monkeypatch.setattr(reception_speech, "_audio", audio)
    lab.play = AsyncMock()
    monkeypatch.setattr(reception, "async_speak_reply", lab.play)
    yield lab
    clear_entry_locks(lab.entry.entry_id)


async def receive(lab, context=None, **changes):
    lab.hass.config.components.add("assist_pipeline")
    return await lab.hass.services.async_call(
        DOMAIN, "receive_visitor", {**DATA, **changes},
        blocking=True, return_response=True, context=context,
    )


@pytest.mark.parametrize("heard,match", [("A PARCEL, delivery!", True), ("parcel deliveries", False),
                                         ("parcel for delivery", False), ("", False)])
def test_two_fixed_responses(station, heard, match):
    station.heard = heard

    async def scenario():
        assert await receive(station) == {"call_id": CALL_ID, "press_seq": 1, "matched": match, "played": True}
        assert station.actions == ["answer", "hangup"]
        assert [c.args[2].decode() for c in station.play.await_args_list] == [
            DATA["greeting"], DATA["reply" if match else "fallback"],
        ]

    run(station, scenario)


def test_speex_is_used_when_the_encoder_is_available(station, monkeypatch):
    monkeypatch.setattr(reception, "async_reply_codec_is_pcmu", AsyncMock(return_value=False))

    async def scenario():
        assert (await receive(station))["played"]
        assert [c.kwargs["codec_pcmu"] for c in station.play.await_args_list] == [False, False]

    run(station, scenario)


def test_ffmpeg_stream_is_bounded_mono_pcm(monkeypatch):
    spawn = asyncio.create_subprocess_exec
    processes = []

    async def synthetic(*args, **kwargs):
        assert args[0] == "ffmpeg" and args[args.index("-i") + 1] == "synthetic"
        process = await spawn(
            "ffmpeg", "-nostdin", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
            *args[args.index("-map"):], **kwargs,
        )
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", synthetic)

    async def scenario():
        chunks = [chunk async for chunk in reception_speech._audio("synthetic", 2)]
        assert len(chunks) == 200 and all(len(chunk) == 320 and any(chunk) for chunk in chunks)
        stream = reception_speech._audio("synthetic", 2)
        await anext(stream)
        await stream.aclose()
        assert all(process.returncode is not None for process in processes)

    asyncio.run(scenario())


def test_one_failed_poll_does_not_interrupt_the_greeting(station):
    async def scenario():
        api = station.station
        read = api.async_calls
        failed = asyncio.Event()

        async def intermittent():
            if station.play.await_count and not failed.is_set():
                failed.set()
                raise TimeoutError
            return await read()

        async def speak(*args, **kwargs):
            await failed.wait()

        api.async_calls = intermittent
        station.play.side_effect = speak
        assert (await asyncio.wait_for(receive(station), 3))["played"]
        assert failed.is_set() and station.play.await_count == 2
        assert station.actions == ["answer", "hangup"]

    run(station, scenario)


def test_takeover_cancels_the_greeting(station):
    async def scenario():
        talking, stopped = asyncio.Event(), asyncio.Event()

        async def hold(*args, **kwargs):
            talking.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        station.play.side_effect = hold
        task = asyncio.create_task(receive(station))
        await asyncio.wait_for(talking.wait(), 2)
        await station.hass.services.async_call(DOMAIN, "answer_call", {"call_id": CALL_ID}, blocking=True)
        assert not (await asyncio.wait_for(task, 2))["played"]
        assert stopped.is_set() and station.actions == ["answer"]

    run(station, scenario)


@pytest.mark.parametrize("bad", ["stt", "tts", "offline", "busy", "old", "answered", "changed", "phrase", "admin"])
def test_nothing_answered_on_failed_preflight(station, bad):
    async def scenario():
        api = station.station
        changes = {}
        if bad in ("stt", "tts"):
            (station.mic if bad == "stt" else station.voice).platform.platform_name = "cloud"
        elif bad == "offline":
            station.voice.async_get_tts_audio = AsyncMock(side_effect=OSError)
        elif bad == "busy":
            station.entry.runtime_data.resources.media_talk_session_count = lambda: 1
        elif bad == "old":
            changes["press_seq"] = 2
        elif bad == "answered":
            api.call = replace(api.call, state="answered", answered_by="ha")
        elif bad == "changed":
            async def move(*args):
                api.call = replace(api.call, unit="21")
                return "wav", b"speech"
            station.voice.async_get_tts_audio = move
        elif bad == "phrase":
            changes["phrase"] = "!?"
        elif bad == "admin":
            station.user.is_admin = False
            station.user.permissions.check_entity = lambda *_: True
            changes["context"] = Context(user_id="other")
        with pytest.raises(Unauthorized if bad == "admin" else HomeAssistantError):
            await receive(station, **changes)
        assert not station.actions and not station.play.called

    run(station, scenario)


@pytest.mark.parametrize("outcome", ["cancel", "timeout", "new_press", "monitor", "card"])
def test_interrupted_answer_waits_for_the_same_visitor(station, outcome):
    api = station.station
    read, send = api.async_calls, api.async_capture_ring_action

    async def interrupted(call_id, unit, seq, kind):
        if kind == "hangup":
            return await send(call_id, unit, seq, kind)
        station.actions.append(kind)
        if outcome == "timeout":
            raise TimeoutError
        raise asyncio.CancelledError

    async def delayed():
        snapshot = await read()
        if station.actions and api.call.state == "ringing":
            api.call = replace(
                api.call, state="answered", answered_by="station" if outcome == "monitor" else "ha",
                press_seq=2 if outcome == "new_press" else 1,
            )
            if outcome == "card":
                station.entry.runtime_data.resources.media_talk_session_count = lambda: 1
        return snapshot

    api.async_calls = delayed
    api.async_capture_ring_action = interrupted

    async def scenario():
        with pytest.raises(HomeAssistantError if outcome == "timeout" else asyncio.CancelledError):
            await receive(station)
        assert station.actions == (["answer", "hangup"] if outcome in ("cancel", "timeout") else ["answer"])
        station.play.assert_not_awaited()

    run(station, scenario)


@pytest.mark.parametrize("how", ["card", "manual", "station", "press", "entry", "cancel", "error"])
def test_interrupt_during_listening(station, how):
    async def scenario():
        api = station.station
        resources = station.entry.runtime_data.resources
        listening, stopped = asyncio.Event(), asyncio.Event()

        async def hold(*args):
            listening.set()
            try:
                if how == "error":
                    raise OSError
                await asyncio.Event().wait()
            finally:
                stopped.set()

        station.mic.async_process_audio_stream = hold
        task = asyncio.create_task(receive(station))
        await asyncio.wait_for(listening.wait(), 2)
        if how == "manual":
            await station.hass.services.async_call(DOMAIN, "answer_call", {"call_id": CALL_ID}, blocking=True)
        elif how == "card":
            resources.media_talk_session_count = lambda: 1
        elif how == "station":
            api.call = replace(api.call, answered_by="station")
        elif how == "press":
            api.call = replace(api.call, press_seq=2)
        elif how == "entry":
            station.entry.runtime_data = SimpleNamespace()
        elif how == "cancel":
            task.cancel()
        if how in ("error", "cancel"):
            with pytest.raises(HomeAssistantError if how == "error" else asyncio.CancelledError):
                await task
            assert station.actions == ["answer", "hangup"]
        else:
            assert not (await asyncio.wait_for(task, 2))["played"]
            assert station.actions == ["answer"]
        assert stopped.is_set() and station.play.await_count == 1
        assert resources.ring_capture_task is None and not entry_lock(station.entry.entry_id, "ring_capture").locked()

    run(station, scenario)

"""What is said in a new answering-machine video message is transcribed once and kept per message."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import UTC, datetime
from fractions import Fraction
from io import BytesIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x import (
    media_audio,
    message_refresh,
    message_transcript,
    webhook,
)
from custom_components.bticino_c300x._api_normalize import (
    normalize_answering_machine_messages,
)
from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.const import (
    CONF_EVENT_WEBHOOK_TOKEN,
    HEADER_EVENT_TOKEN,
    SIGNAL_VIDEO_MESSAGES_CHANGED,
)
from custom_components.bticino_c300x.data import (
    C300XEventState,
    C300XRuntimeResources,
)
from custom_components.bticino_c300x.media_audio import message_pcm
from custom_components.bticino_c300x.message_transcript import (
    MAX_MESSAGES,
    MessageTranscripts,
    async_remove_message_transcripts,
    async_setup_message_transcripts,
    get_message_transcripts,
    latest_transcript_attributes,
)
from custom_components.bticino_c300x.sensor import C300XVoicemailMessagesSensor
from custom_components.bticino_c300x.stt_transcribe import TranscriptionFailed
from custom_components.bticino_c300x.video_messages import latest_video_message

ENTITY = "stt.faster_whisper"
SUPPORTED = {"answering_machine": {"supported": True, "messages": {"supported": True}}}


def avi(*, seconds: float = 1.0, audio: bool = True, rate: int = 8000) -> bytes:
    """A small AVI as the station stores one: video with an optional mono sound track."""

    import av
    import numpy

    target = BytesIO()
    with av.open(target, mode="w", format="avi") as container:
        video = container.add_stream("mpeg4", rate=5)
        video.width, video.height, video.pix_fmt = 64, 48, "yuv420p"
        sound = None
        if audio:
            sound = container.add_stream("pcm_s16le", rate=rate)
            sound.layout = "mono"
        for index in range(int(seconds * 5)):
            frame = av.VideoFrame(64, 48, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes([index * 20 % 255]) * plane.buffer_size)
            for packet in video.encode(frame):
                container.mux(packet)
        for packet in video.encode():
            container.mux(packet)
        if sound is not None:
            samples = (numpy.sin(numpy.arange(int(seconds * rate)) * 0.3) * 8000).astype("int16").reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
            frame.sample_rate, frame.time_base, frame.pts = rate, Fraction(1, rate), 0
            for packet in sound.encode(frame):
                container.mux(packet)
            for packet in sound.encode():
                container.mux(packet)
    return target.getvalue()


def message(number: int = 1, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"message_{number}", "read": False, "unix_time": 1710000000 + number,
        "iso_time": "2024-03-09T16:00:00Z", "has_video": True,
        "media_mime_type": "video/x-msvideo", "media_size": 1000 + number, **changes,
    }


def listing(*messages: dict[str, Any], available: bool = True) -> dict[str, Any]:
    return {"available": available, "total": len(messages), "unread": len(messages), "read": 0,
            "messages": list(messages)}


class Lab:
    """Message transcripts of one entry with stand-ins for the station and the speech-to-text entity."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *messages: dict[str, Any], **options: Any) -> None:
        self.sent: list[tuple[str, str]] = []
        self.executor_threads: list[bool] = []
        self.hass = SimpleNamespace(
            data={}, is_running=True, config=SimpleNamespace(language="de", country="DE"),
            async_add_executor_job=self._executor,
            bus=SimpleNamespace(async_listen_once=Mock(return_value=Mock())),
        )
        self.api = SimpleNamespace(
            async_answering_machine_message_video=AsyncMock(return_value=(b"avi", "video/x-msvideo")),
        )
        self.unloads: list[Any] = []
        self.entry = SimpleNamespace(
            entry_id="entry-1", title="C300X", options=dict(options), data={"station_id": "station-1"},
            runtime_data=SimpleNamespace(
                api=self.api, capabilities=SUPPORTED, answering_machine_messages=listing(*messages),
                answering_machine_messages_updated_at=datetime.now(UTC),
            ),
            async_create_background_task=lambda _hass, work, _name: asyncio.get_running_loop().create_task(work),
            async_on_unload=self.unloads.append,
        )
        self.saved: dict[str, Any] | None = None
        self.calls: list[tuple[str, bytes]] = []
        self.answer: Any = "Hier ist die Post."
        self.pcm: Any = b"\x01\x02" * 800
        self.listeners: list[Any] = []

        async def transcribe(_hass: Any, entity: str, pcm: bytes) -> str | None:
            self.calls.append((entity, pcm))
            answer = self.answer
            if callable(answer):
                answer = await answer()
            if isinstance(answer, BaseException):
                raise answer
            return answer

        def decode(content: bytes) -> bytes:
            self.executor_threads.append(self._in_executor)
            if isinstance(self.pcm, BaseException):
                raise self.pcm
            return self.pcm

        def send(_hass: Any, signal: str, entry_id: str) -> None:
            self.sent.append((signal, entry_id))
            for listener in list(self.listeners):
                listener(entry_id)

        def connect(_hass: Any, signal: str, listener: Any) -> Any:
            assert signal == SIGNAL_VIDEO_MESSAGES_CHANGED
            self.listeners.append(listener)
            return lambda: self.listeners.remove(listener)

        lab = self

        class FakeStore:
            def __init__(self, *_args: Any, **_kwargs: Any) -> None:
                self.removed = False

            async def async_load(self) -> Any:
                return json.loads(json.dumps(lab.saved)) if lab.saved is not None else None

            def async_delay_save(self, payload: Any, _delay: float) -> None:
                lab.saved = json.loads(json.dumps(payload()))

            async def async_remove(self) -> None:
                lab.saved = None

        self._in_executor = False
        self.send = send
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(message_transcript, "async_transcribe_pcm", transcribe)
        monkeypatch.setattr(message_transcript, "message_pcm", decode)
        monkeypatch.setattr(message_transcript, "async_dispatcher_send", send)
        monkeypatch.setattr(message_transcript, "async_dispatcher_connect", connect)
        monkeypatch.setattr(message_transcript, "Store", FakeStore)

    async def _executor(self, function: Any, *args: Any) -> Any:
        self._in_executor = True
        try:
            return function(*args)
        finally:
            self._in_executor = False

    async def setup(self) -> MessageTranscripts:
        await async_setup_message_transcripts(self.hass, self.entry)
        transcripts = get_message_transcripts(self.hass, "entry-1")
        assert transcripts is not None
        return transcripts

    def messages(self, *messages: dict[str, Any], available: bool = True) -> None:
        self.entry.runtime_data.answering_machine_messages = listing(*messages, available=available)
        self.entry.runtime_data.answering_machine_messages_updated_at = datetime.now(UTC)

    def station(self, *messages: dict[str, Any]) -> None:
        """Take the entry to the webhook of the agent, with a station that stores these messages."""

        self.tasks: list[asyncio.Task[Any]] = []

        def create_task(work: Any) -> asyncio.Task[Any]:
            self.tasks.append(asyncio.get_running_loop().create_task(work))
            return self.tasks[-1]

        self.hass.async_create_task = create_task
        self.entry.data[CONF_EVENT_WEBHOOK_TOKEN] = "event-token"
        self.entry.runtime_data.event_state = C300XEventState()
        self.entry.runtime_data.resources = C300XRuntimeResources()
        self.api.async_answering_machine_messages = AsyncMock(
            side_effect=lambda: normalize_answering_machine_messages(listing(*messages)),
        )
        self.stored = len(messages)
        self.monkeypatch.setattr(webhook, "async_dispatcher_send", self.send)
        self.monkeypatch.setattr(message_refresh, "async_dispatcher_send", self.send)

    async def snapshot(self) -> None:
        """The counters the agent sends when Home Assistant registers or renews its subscription."""

        body = json.dumps({
            "type": "answering_machine.messages_changed", "source": "snapshot",
            "data": {"voicemail": {"available": True, "total": self.stored, "unread": self.stored, "read": 0}},
        }).encode()

        async def read(_size: int = -1) -> bytes:
            return body

        async def chunks(_size: int) -> Any:
            yield body

        request = SimpleNamespace(
            method="POST", headers={HEADER_EVENT_TOKEN: "event-token"}, content_length=len(body),
            content=SimpleNamespace(read=read, iter_chunked=chunks),
        )
        response = await webhook._async_handle_agent_event(
            self.hass, self.entry, self.entry.runtime_data.event_state, request,  # type: ignore[arg-type]
        )
        assert response.status == 200

    async def list_read(self) -> None:
        """The list read the snapshot scheduled."""

        assert self.tasks
        await asyncio.gather(*self.tasks)
        self.tasks.clear()

    def attributes(self) -> dict[str, Any]:
        latest = latest_video_message(self.entry.runtime_data.answering_machine_messages)
        return latest_transcript_attributes(self.hass, "entry-1", latest)


async def settle(transcripts: MessageTranscripts) -> None:
    for _ in range(5):
        if transcripts.task is not None:
            await asyncio.gather(transcripts.task, return_exceptions=True)
        await asyncio.sleep(0)


def test_the_sound_of_a_message_is_decoded_to_16_khz_mono_pcm() -> None:
    pcm = message_pcm(avi(seconds=1.0))
    # One second of 8 kHz sound is one second of 16 kHz 16-bit sound.
    assert abs(len(pcm) - 32000) <= 640 and len(pcm) % 2 == 0
    assert max(abs(int.from_bytes(pcm[i:i + 2], "little", signed=True)) for i in range(0, 4000, 2)) > 4000
    assert message_pcm(avi(audio=False)) == b""
    for content in (b"", b"not a media file", b"RIFF" + b"\x00" * 64):
        with pytest.raises(ValueError):
            message_pcm(content)


def test_a_long_message_is_cut_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_audio, "MAX_PCM_BYTES", 8000)
    assert len(message_pcm(avi(seconds=2.0))) == 8000


def test_no_message_is_fetched_while_no_entity_is_chosen(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(), ai_task_entity="ai_task.vision")
        transcripts = await lab.setup()
        transcripts.check()
        transcripts.messages_changed("entry-1")
        assert transcripts.task is None and lab.calls == []
        lab.api.async_answering_machine_message_video.assert_not_called()
        assert lab.attributes() == {"latest_message_transcript": None, "latest_message_transcribed_at": None}

    asyncio.run(run())


def test_a_station_without_video_messages_keeps_no_transcripts(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(), stt_entity=ENTITY)
        lab.entry.runtime_data.capabilities = {"answering_machine": {"supported": True}}
        await async_setup_message_transcripts(lab.hass, lab.entry)
        assert get_message_transcripts(lab.hass, "entry-1") is None and lab.unloads == []
        assert lab.attributes() == {"latest_message_transcript": None, "latest_message_transcribed_at": None}

    asyncio.run(run())


def test_the_latest_message_is_transcribed_once_and_named_by_the_sensor(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), message(2), stt_entity=ENTITY)
        transcripts = await lab.setup()
        before = time.time()
        transcripts.check()
        await settle(transcripts)

        # Only the latest of the stored messages, fetched from the station once.
        lab.api.async_answering_machine_message_video.assert_awaited_once_with("message_2")
        assert lab.calls == [(ENTITY, b"\x01\x02" * 800)]
        # Decoded in an executor job, never on the event loop.
        assert lab.executor_threads == [True]
        attributes = lab.attributes()
        assert attributes["latest_message_transcript"] == "Hier ist die Post."
        assert before <= time.mktime(time.strptime(attributes["latest_message_transcribed_at"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone + 1
        # The sensor is told to write its state again.
        assert lab.sent == [(SIGNAL_VIDEO_MESSAGES_CHANGED, "entry-1")]
        assert lab.saved == {"messages": [{
            "id": "message_2", "stamp": [1710000002, 1002], "text": "Hier ist die Post.",
            "at": transcripts.records["message_2"]["at"],
        }]}

        sensor = C300XVoicemailMessagesSensor(lab.entry)  # type: ignore[arg-type]
        sensor.hass = lab.hass  # type: ignore[assignment]

        class Rows(list):
            scans = 0

            def __iter__(self):
                self.scans += 1
                return super().__iter__()

        messages = lab.entry.runtime_data.answering_machine_messages
        rows = Rows(messages["messages"])
        messages["messages"] = rows
        shown = sensor.extra_state_attributes
        assert rows.scans == 1
        assert shown["latest_message_id"] == "message_2"
        assert shown["latest_message_transcript"] == "Hier ist die Post."
        assert shown["latest_message_transcribed_at"] == attributes["latest_message_transcribed_at"]
        # The words are shown, not written into the recorder's history.
        assert "latest_message_transcript" in sensor._unrecorded_attributes

        for _ in range(3):
            transcripts.messages_changed("entry-1")
            await settle(transcripts)
        transcripts.messages_changed("entry-2")
        assert len(lab.calls) == 1 and lab.api.async_answering_machine_message_video.await_count == 1

    asyncio.run(run())


def test_a_sensor_without_transcripts_names_none(monkeypatch) -> None:
    lab = Lab(monkeypatch, message())
    sensor = C300XVoicemailMessagesSensor(lab.entry)  # type: ignore[arg-type]
    shown = sensor.extra_state_attributes
    assert shown["latest_message_id"] == "message_1"
    assert shown["latest_message_transcript"] is None and shown["latest_message_transcribed_at"] is None


def test_a_new_message_is_transcribed_and_an_older_text_is_kept_per_message(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        lab.answer = "Zweite Nachricht."
        lab.messages(message(1), message(2))
        transcripts.messages_changed("entry-1")
        await settle(transcripts)

        assert [call.args for call in lab.api.async_answering_machine_message_video.await_args_list] == [
            ("message_1",), ("message_2",),
        ]
        assert lab.attributes()["latest_message_transcript"] == "Zweite Nachricht."
        assert [record["text"] for record in lab.saved["messages"]] == ["Hier ist die Post.", "Zweite Nachricht."]
        # The newest message is deleted on the station: the older one is the latest again, with its own text.
        lab.messages(message(1))
        transcripts.messages_changed("entry-1")
        await settle(transcripts)
        assert lab.attributes()["latest_message_transcript"] == "Hier ist die Post."
        assert [record["id"] for record in lab.saved["messages"]] == ["message_1"]
        assert len(lab.calls) == 2

    asyncio.run(run())


def test_a_restart_does_not_transcribe_a_known_message_again(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        first = lab.attributes()
        for unload in lab.unloads:
            unload()
        assert transcripts.closed and get_message_transcripts(lab.hass, "entry-1") is None and lab.listeners == []

        restarted = await lab.setup()
        assert restarted is not transcripts
        restarted.check()
        await settle(restarted)
        assert len(lab.calls) == 1 and lab.api.async_answering_machine_message_video.await_count == 1
        assert lab.attributes() == first

        # The station stores another message under the same id: it is a new message.
        lab.answer = "Eine andere Nachricht."
        lab.messages(message(1, unix_time=1710009999))
        assert lab.attributes()["latest_message_transcript"] is None
        restarted.messages_changed("entry-1")
        await settle(restarted)
        assert len(lab.calls) == 2
        assert lab.attributes()["latest_message_transcript"] == "Eine andere Nachricht."

    asyncio.run(run())


def test_a_subscription_snapshot_does_not_forget_the_text(monkeypatch) -> None:
    """The snapshot carries the counters only: its empty item list says nothing about deletions."""

    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        lab.station(message(1))
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        first = lab.attributes()
        saved = json.loads(json.dumps(lab.saved))
        assert first["latest_message_transcript"] == "Hier ist die Post."

        # Home Assistant renews its subscription every few minutes.
        for _ in range(2):
            await lab.snapshot()
            assert lab.entry.runtime_data.answering_machine_messages["messages"] == []
            assert list(transcripts.records) == ["message_1"] and lab.saved == saved
            await lab.list_read()
            await settle(transcripts)
            assert lab.attributes() == first and lab.saved == saved
        assert lab.api.async_answering_machine_messages.await_count == 2
        assert len(lab.calls) == 1 and lab.api.async_answering_machine_message_video.await_count == 1

    asyncio.run(run())


def test_a_snapshot_after_a_restart_does_not_transcribe_a_known_message_again(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        lab.station(message(1))
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        first = lab.attributes()
        for unload in lab.unloads:
            unload()

        # Loaded again, the agent sends its snapshot for the new subscription before any list is read.
        lab.entry.runtime_data.answering_machine_messages = {}
        lab.entry.runtime_data.answering_machine_messages_updated_at = None
        restarted = await lab.setup()
        await lab.snapshot()
        await settle(restarted)
        await lab.list_read()
        await settle(restarted)
        assert len(lab.calls) == 1 and lab.api.async_answering_machine_message_video.await_count == 1
        assert lab.attributes() == first
        assert [record["id"] for record in lab.saved["messages"]] == ["message_1"]

    asyncio.run(run())


def test_a_message_deleted_on_the_station_is_forgotten_with_the_list_read(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        lab.station()
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        assert list(transcripts.records) == ["message_1"]

        # The station stores nothing any more: the snapshot only counts, the list read tells.
        await lab.snapshot()
        assert list(transcripts.records) == ["message_1"]
        assert len(transcripts._tried) == 1
        await lab.list_read()
        await settle(transcripts)
        assert transcripts.records == {} and lab.saved == {"messages": []}
        assert not transcripts._tried
        assert len(lab.calls) == 1

    asyncio.run(run())


def test_a_message_without_words_is_remembered_as_such(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        lab.answer = None
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        attributes = lab.attributes()
        assert attributes["latest_message_transcript"] is None
        assert attributes["latest_message_transcribed_at"] is not None
        assert lab.saved["messages"][0]["text"] is None

        # A message without a sound track asks nobody and is remembered too.
        lab.pcm = b""
        lab.messages(message(1), message(2))
        transcripts.messages_changed("entry-1")
        await settle(transcripts)
        assert len(lab.calls) == 1 and lab.saved["messages"][1] == {
            "id": "message_2", "stamp": [1710000002, 1002], "text": None, "at": lab.saved["messages"][1]["at"],
        }
        for unload in lab.unloads:
            unload()
        restarted = await lab.setup()
        restarted.check()
        await settle(restarted)
        assert len(lab.calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize(("stage", "cause"), [
    ("fetch", "message_unavailable:C300XAgentApiConnectionError"),
    ("decode", "audio_unreadable"),
    ("pyav", "pyav_missing"),
    ("timeout", "timeout"),
    ("entity", "entity_missing"),
])
def test_a_failure_stores_nothing_warns_once_and_is_not_repeated(monkeypatch, caplog, stage, cause) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        if stage == "fetch":
            lab.api.async_answering_machine_message_video.side_effect = C300XAgentApiConnectionError("192.0.2.7 down")
        elif stage == "decode":
            lab.pcm = ValueError("broken avi")
        elif stage == "pyav":
            lab.pcm = ImportError("av")
        else:
            lab.answer = TranscriptionFailed(cause)
        transcripts = await lab.setup()
        with caplog.at_level(logging.DEBUG):
            for _ in range(3):
                transcripts.messages_changed("entry-1")
                await settle(transcripts)
            lab.messages(message(1), message(2))
            transcripts.messages_changed("entry-1")
            await settle(transcripts)
        # Each message was tried once.
        assert lab.api.async_answering_machine_message_video.await_count == 2
        assert lab.saved is None and lab.sent == []
        assert lab.attributes() == {"latest_message_transcript": None, "latest_message_transcribed_at": None}
        warnings = [record for record in caplog.records if record.name == message_transcript.__name__]
        assert [record.getMessage() for record in warnings] == [
            f"C300X video message could not be transcribed ({cause})",
        ]
        assert warnings[0].levelno == logging.WARNING and warnings[0].exc_info is None
        assert "192.0.2.7" not in caplog.text and "broken avi" not in caplog.text

    asyncio.run(run())


def test_messages_are_transcribed_one_after_the_other(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        release = asyncio.Event()

        async def slow() -> str:
            await release.wait()
            return f"Nachricht {len(lab.calls)}."

        lab.answer = slow
        transcripts = await lab.setup()
        transcripts.check()
        await asyncio.sleep(0.01)
        running = transcripts.task
        # A newer message arrives while the first is transcribed.
        lab.messages(message(1), message(2))
        transcripts.messages_changed("entry-1")
        assert transcripts.task is running and len(lab.calls) == 1
        release.set()
        await settle(transcripts)
        assert len(lab.calls) == 2
        assert {key: record["text"] for key, record in transcripts.records.items()} == {
            "message_1": "Nachricht 1.", "message_2": "Nachricht 2.",
        }

    asyncio.run(run())


def test_a_message_that_came_in_during_a_failed_transcription_is_transcribed_next(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        release = asyncio.Event()

        async def first_fails() -> str:
            await release.wait()
            if len(lab.calls) == 1:
                raise TranscriptionFailed("timeout")
            return "Zweite Nachricht."

        lab.answer = first_fails
        transcripts = await lab.setup()
        transcripts.check()
        await asyncio.sleep(0.01)
        # The second message arrives while the first is transcribed; its notice is ignored then.
        lab.messages(message(1), message(2))
        transcripts.messages_changed("entry-1")
        assert len(lab.calls) == 1
        release.set()
        await settle(transcripts)
        assert len(lab.calls) == 2
        assert {key: record["text"] for key, record in transcripts.records.items()} == {"message_2": "Zweite Nachricht."}

    asyncio.run(run())


def test_an_unload_cancels_a_running_transcription_and_stores_nothing(monkeypatch, caplog) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        started = asyncio.Event()

        async def hang() -> str:
            started.set()
            await asyncio.Event().wait()
            return "late"

        lab.answer = hang
        transcripts = await lab.setup()
        transcripts.check()
        await started.wait()
        for unload in lab.unloads:
            unload()
        await settle(transcripts)
        assert transcripts.task is not None and transcripts.task.cancelled()
        assert lab.saved is None and lab.sent == [] and "could not be transcribed" not in caplog.text
        transcripts.check()
        assert len(lab.calls) == 1

    asyncio.run(run())


def test_nothing_is_tried_while_the_message_list_is_not_readable(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        # An unreachable station must not make Home Assistant forget what it knows.
        lab.messages(available=False)
        transcripts.messages_changed("entry-1")
        lab.entry.runtime_data.answering_machine_messages = None
        transcripts.messages_changed("entry-1")
        assert list(transcripts.records) == ["message_1"]
        lab.messages(message(1), message(2, has_video=False), message(3, id="../x"))
        transcripts.messages_changed("entry-1")
        await settle(transcripts)
        assert len(lab.calls) == 1

    asyncio.run(run())


def test_while_home_assistant_starts_the_first_check_waits_for_the_entities(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        lab.hass.is_running = False
        transcripts = await lab.setup()
        transcripts.check()
        assert transcripts.task is None
        event_type, started = lab.hass.bus.async_listen_once.call_args.args
        assert event_type == "homeassistant_started"
        lab.hass.is_running = True
        started(None)
        await settle(transcripts)
        assert len(lab.calls) == 1
        # The fired listener is not cancelled again at unload.
        for unload in lab.unloads:
            unload()
        lab.hass.bus.async_listen_once.return_value.assert_not_called()

        waiting = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        waiting.hass.is_running = False
        await waiting.setup()
        for unload in waiting.unloads:
            unload()
        waiting.hass.bus.async_listen_once.return_value.assert_called_once_with()

    asyncio.run(run())


def test_the_store_is_bounded_and_validated_when_loaded(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, stt_entity=ENTITY)
        now = time.time()
        good = {"id": "message_1", "stamp": [1710000001, 1001], "text": "Hier ist die Post.", "at": now}
        lab.saved = {"messages": [
            good, {**good, "id": "message_2", "text": None},
            {**good, "id": "../x"}, {**good, "id": 7}, {**good, "stamp": [1, 2, 3]}, {**good, "stamp": ["a", 1]},
            {**good, "stamp": None}, {**good, "text": "x" * 501}, {**good, "text": "two\nlines"}, {**good, "text": 7},
            {**good, "at": "now"}, {**good, "at": True}, {**good, "at": now + 2 * 86400}, {**good, "at": -1},
            "junk", None,
        ]}
        transcripts = await lab.setup()
        assert list(transcripts.records) == ["message_1", "message_2"]
        lab.messages(message(1))
        assert lab.attributes()["latest_message_transcript"] == "Hier ist die Post."

        for saved in ({"messages": "junk"}, ["junk"], "junk", {}):
            other = Lab(monkeypatch, stt_entity=ENTITY)
            other.saved = saved  # type: ignore[assignment]
            assert (await other.setup()).records == {}

        many = Lab(monkeypatch, stt_entity=ENTITY)
        many.saved = {"messages": [{**good, "id": f"message_{number}"} for number in range(MAX_MESSAGES + 20)]}
        assert len((await many.setup()).records) == MAX_MESSAGES

        # More messages than the store keeps: the oldest text goes first.
        full = Lab(monkeypatch, stt_entity=ENTITY)
        transcripts = await full.setup()
        stored = [message(number) for number in range(1, MAX_MESSAGES + 3)]
        for count in range(1, len(stored) + 1):
            full.messages(*stored[:count])
            transcripts.messages_changed("entry-1")
            await settle(transcripts)
        assert len(full.calls) == MAX_MESSAGES + 2 and len(transcripts.records) == MAX_MESSAGES
        assert "message_1" not in transcripts.records and f"message_{MAX_MESSAGES + 2}" in transcripts.records
        assert len(json.dumps(full.saved)) < MAX_MESSAGES * 700

    asyncio.run(run())


def test_removing_the_entry_removes_the_stored_transcripts(monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        assert lab.saved is not None
        await async_remove_message_transcripts(lab.hass, "entry-1")
        assert lab.saved is None

    asyncio.run(run())


def test_decoding_does_not_run_on_the_event_loop_thread(monkeypatch) -> None:
    """With Home Assistant's real executor hand-over the decoder runs on another thread."""

    async def run() -> None:
        lab = Lab(monkeypatch, message(1), stt_entity=ENTITY)
        loop_thread = threading.get_ident()
        threads: list[int] = []

        def decode(_content: bytes) -> bytes:
            threads.append(threading.get_ident())
            return b"\x00\x00" * 100

        monkeypatch.setattr(message_transcript, "message_pcm", decode)
        lab.hass.async_add_executor_job = lambda function, *args: asyncio.get_running_loop().run_in_executor(
            None, function, *args,
        )
        transcripts = await lab.setup()
        transcripts.check()
        await settle(transcripts)
        assert threads and threads[0] != loop_thread and len(lab.calls) == 1

    asyncio.run(run())


def test_the_sensor_platform_checks_the_latest_message_after_its_first_read(monkeypatch) -> None:
    """After a reload the stored messages are known only once the sensors have read them."""

    from test_sensor import _FakeEntry, _FakeHass, _FakeRuntimeData

    from custom_components.bticino_c300x.const import DOMAIN
    from custom_components.bticino_c300x.message_transcript import (
        DATA_MESSAGE_TRANSCRIPTS,
    )
    from custom_components.bticino_c300x.sensor import async_setup_entry

    async def run() -> None:
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=SUPPORTED))
        hass = _FakeHass()
        monkeypatch.setattr(message_transcript, "Store", Mock())
        transcripts = MessageTranscripts(SimpleNamespace(), entry)
        read_before_check: list[int] = []
        transcripts.check = lambda: read_before_check.append(  # type: ignore[method-assign]
            entry.runtime_data.api.answering_machine_messages_calls,
        )
        monkeypatch.setattr(hass, "data", {DOMAIN: {DATA_MESSAGE_TRANSCRIPTS: {entry.entry_id: transcripts}}})
        await async_setup_entry(hass, entry, lambda _entities: None)  # type: ignore[arg-type]
        assert read_before_check == [1]

    asyncio.run(run())

"""The station as an Assist satellite: push to talk, the answer over its speaker."""

from __future__ import annotations

import asyncio
import contextlib
import json
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from aiohttp import ClientConnectionError  # noqa: E402
from homeassistant.components.assist_pipeline import (  # noqa: E402
    PipelineEvent,
    PipelineEventType,
    PipelineNotFound,
)
from homeassistant.components.assist_pipeline import (  # noqa: E402
    select as pipeline_select,
)
from homeassistant.components.assist_satellite import (  # noqa: E402
    AssistSatelliteConfiguration,
    AssistSatelliteEntityFeature,
)
from homeassistant.components.assist_satellite import (  # noqa: E402
    entity as satellite_base,
)
from homeassistant.const import EntityCategory  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402

from custom_components.bticino_c300x import (  # noqa: E402
    assist_audio,
    assist_display,
    assist_satellite,
    assist_selects,
    button,
    select,
)
from custom_components.bticino_c300x._api_mic import (  # noqa: E402
    MIC_RESULTS,
    C300XMicNoAnswerError,
    MicCapture,
    MicStatus,
)
from custom_components.bticino_c300x.api import (  # noqa: E402
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
)
from custom_components.bticino_c300x.assist_audio import MicFormat  # noqa: E402
from custom_components.bticino_c300x.assist_display import (  # noqa: E402
    assist_display_state,
    assist_display_status,
    async_assist_key,
)
from custom_components.bticino_c300x.assist_satellite import (  # noqa: E402
    C300XAssistSatellite,
    async_setup_entry,
)
from custom_components.bticino_c300x.assist_support import (  # noqa: E402
    assist_diagnostics,
    assist_satellite_supported,
)
from custom_components.bticino_c300x.executor import (  # noqa: E402
    async_execute_dashboard_action,
)
from custom_components.bticino_c300x.runtime_manager import (  # noqa: E402
    _entry_platforms,
)

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
BOTH = {"mic_capture": {"supported": True}, "announcements": {"supported": True}}
ANSWER_URL = "/api/tts_proxy/answer.mp3"
SATELLITE_ID = "c300x-0123456789ab_assist_satellite"
_CLOSED = object()
_END = object()


def _sound(*mic: int) -> bytes:
    """Stereo frames of the agent with the microphone on channel 0."""

    return b"".join(struct.pack("<hh", sample, 0) for sample in mic)


class _Mic:
    """The agent's open answer of a capture: pieces come when the test sends them."""

    def __init__(self, *pieces: Any) -> None:
        self.pieces: asyncio.Queue[Any] = asyncio.Queue()
        for piece in pieces:
            self.pieces.put_nowait(piece)
        self.closed = False
        self.content = self

    def send(self, piece: Any) -> None:
        self.pieces.put_nowait(piece)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.pieces.put_nowait(_CLOSED)

    async def iter_any(self) -> Any:
        while True:
            piece = await self.pieces.get()
            if piece is _CLOSED:
                raise ClientConnectionError("Connection closed")
            if piece is _END:
                return
            if isinstance(piece, BaseException):
                raise piece
            yield piece


def _status(result: str = "stopped", *, busy: bool = False) -> MicStatus:
    return MicStatus(supported=True, capturing=False, busy=busy, last_result=result)


class _FakeApi:
    """An agent with a microphone; what it did is in `events`, shared with the speaker."""

    def __init__(self) -> None:
        self.events: list[str] = []
        # What the next starts answer: a capture, or the refusal to raise.
        self.starts: list[_Mic | Exception] = []
        self.mics: list[_Mic] = []
        self.statuses: list[MicStatus | Exception] = []
        self.stops: list[MicStatus | Exception] = []
        # Whether each start asked for the listening tone.
        self.cues: list[bool] = []
        # The topics the display was woken with.
        self.woken: list[str] = []
        self.wake_error: Exception | None = None
        # Set: a start answers only once it is set, like a microphone that takes its time.
        self.open_gate: asyncio.Event | None = None

    async def async_open_mic(self, *, cue: bool = False) -> MicCapture:
        self.events.append("open")
        self.cues.append(cue)
        if self.open_gate is not None:
            await self.open_gate.wait()
        answer = self.starts.pop(0) if self.starts else _Mic()
        if isinstance(answer, Exception):
            raise answer
        self.mics.append(answer)
        return MicCapture(answer, MicFormat(8000, 2))

    async def async_stop_mic(self) -> MicStatus:
        # The stop answers like the status.
        self.events.append("stop")
        answer = self.stops.pop(0) if self.stops else _status()
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def async_mic_status(self) -> MicStatus:
        self.events.append("status")
        answer = self.statuses.pop(0) if self.statuses else _status()
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def async_notify_display_bridge_event(self, topic: str) -> dict[str, Any]:
        self.woken.append(topic)
        if self.wake_error is not None:
            raise self.wake_error
        return {"ok": True}


class _FakeQueue:
    """The station's sound queue: plays at once and says how it ended."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.error: HomeAssistantError | None = None
        # How the next sounds end; "played" after them.
        self.results: list[str] = []

    async def async_play_and_wait(self, media_id: str, *, entity_id: str, stop_on_cancel: bool = False) -> str:
        assert entity_id == "assist_satellite.c300x_assist_satellite"
        if self.error is not None:
            raise self.error
        self.events.append(f"play {media_id}")
        await asyncio.sleep(0)
        result = self.results.pop(0) if self.results else "played"
        self.events.append(f"{result} {media_id}")
        return result


class _FakeHass:
    def __init__(self) -> None:
        self.state_values: dict[str, str] = {}
        self.states = SimpleNamespace(
            get=lambda entity_id: (
                SimpleNamespace(state=self.state_values[entity_id])
                if entity_id in self.state_values else None
            ),
        )
        self.data: dict[Any, Any] = {}

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return asyncio.get_running_loop()


@dataclass
class _FakeEntry:
    api: _FakeApi = field(default_factory=_FakeApi)
    capabilities: dict[str, Any] = field(default_factory=lambda: dict(BOTH))
    entry_id: str = "entry-1"
    title: str = "C300X"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.data.setdefault("station_id", "c300x-0123456789ab")
        self.tasks: list[asyncio.Task[Any]] = []
        self.runtime_data = SimpleNamespace(
            api=self.api, capabilities=self.capabilities, event_state=SimpleNamespace(),
            connection_state=SimpleNamespace(available=True),
            speaker_queue=_FakeQueue(self.api.events), assist_satellite=None,
        )

    def async_create_background_task(self, _hass: Any, coro: Any, name: str) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro, name=name)
        self.tasks.append(task)
        return task


Script = Callable[[Callable[[PipelineEvent], None], Any], Awaitable[None]]


def _event(kind: PipelineEventType, data: dict[str, Any] | None = None) -> PipelineEvent:
    return PipelineEvent(kind, data)


async def _whole_run(emit: Callable[[PipelineEvent], None], audio: Any) -> None:
    """A pipeline that hears one piece, understands it and answers with speech."""

    emit(_event(PipelineEventType.RUN_START))
    emit(_event(PipelineEventType.STT_START))
    await anext(audio)
    emit(_event(PipelineEventType.STT_VAD_END))
    emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "open the gate"}}))
    emit(_event(PipelineEventType.INTENT_START))
    emit(_event(PipelineEventType.INTENT_END))
    emit(_event(PipelineEventType.TTS_START))
    emit(_event(PipelineEventType.TTS_END, {"tts_output": {"url": ANSWER_URL, "token": "t"}}))
    emit(_event(PipelineEventType.RUN_END))


def _pipeline(name: str, *, stt: str | None = "stt.local", tts: str | None = "tts.local") -> Any:
    return SimpleNamespace(id=f"id-{name}", name=name, stt_engine=stt, tts_engine=tts)


@dataclass
class _Lab:
    """A satellite on a fake station, with a pipeline the test writes."""

    entity: C300XAssistSatellite
    entry: _FakeEntry
    hass: _FakeHass
    registry: dict[str, str]
    states: list[str] = field(default_factory=list)
    runs: list[dict[str, Any]] = field(default_factory=list)
    script: Script = _whole_run
    heard: list[bytes] = field(default_factory=list)
    # What follows the satellite's state for the display: (entity id, callback).
    watches: list[tuple[str, Callable[[Any], None]]] = field(default_factory=list)
    unwatched: list[str] = field(default_factory=list)
    pipelines: list[Any] = field(default_factory=lambda: [_pipeline("Home Assistant")])

    @property
    def api(self) -> _FakeApi:
        return self.entry.api

    @property
    def events(self) -> list[str]:
        return self.entry.api.events

    async def listening(self) -> None:
        """Wait until the pipeline has started to listen."""

        for _round in range(50):
            if self.entity.state == "listening":
                return
            await asyncio.sleep(0)
        raise AssertionError("the satellite did not start to listen")

    async def opened(self) -> None:
        """Wait until the microphone has answered a start that runs in the background."""

        for _round in range(50):
            if self.entity.mic_open:
                return
            await asyncio.sleep(0)
        raise AssertionError("the microphone was not opened")

    async def quiet(self) -> None:
        """Wait until everything the satellite started in the background is over."""

        for _round in range(20):
            pending = [task for task in self.entry.tasks if not task.done()]
            if not pending:
                await asyncio.sleep(0)
                if all(task.done() for task in self.entry.tasks):
                    return
                continue
            await asyncio.wait(pending, timeout=2)
        raise AssertionError("the satellite did not come to rest")


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch) -> _Lab:
    entry = _FakeEntry()
    hass = _FakeHass()
    entity = C300XAssistSatellite(entry)  # type: ignore[arg-type]
    entity.hass = hass  # type: ignore[assignment]
    entity.entity_id = "assist_satellite.c300x_assist_satellite"
    entity.platform = SimpleNamespace(config_entry=entry)  # type: ignore[assignment]
    registry: dict[str, str] = {}
    made = _Lab(entity, entry, hass, registry)

    def wrote() -> None:
        # Only the changes of the state: an attribute alone writes it again.
        if made.states[-1:] != [str(entity.state)]:
            made.states.append(str(entity.state))

    entity.async_write_ha_state = wrote  # type: ignore[method-assign]

    def watch(_hass: Any, entity_id: str, action: Callable[[Any], None]) -> Callable[[], None]:
        made.watches.append((entity_id, action))
        return lambda: made.unwatched.append(entity_id)

    monkeypatch.setattr(assist_display, "async_track_state_change_event", watch)
    monkeypatch.setattr(assist_display, "entry_device_ui_enabled", lambda _entry: True)
    monkeypatch.setattr(
        assist_satellite.er, "async_get",
        lambda _hass: SimpleNamespace(
            async_get_entity_id=lambda domain, platform, unique_id: registry.get(
                f"{domain}.{platform}.{unique_id}"
            ),
        ),
    )

    async def pipeline(_hass: Any, **kwargs: Any) -> None:
        made.runs.append(kwargs)

        async def audio() -> Any:
            async for sound in kwargs["stt_stream"]:
                made.heard.append(sound)
                yield sound

        await made.script(kwargs["event_callback"], audio())

    @contextlib.contextmanager
    def chat_session(*_args: Any, **_kwargs: Any) -> Any:
        yield SimpleNamespace(conversation_id="conversation-1")

    monkeypatch.setattr(satellite_base, "async_pipeline_from_audio_stream", pipeline)
    monkeypatch.setattr(satellite_base.chat_session, "async_get_chat_session", chat_session)
    monkeypatch.setattr(satellite_base.conversation, "async_get_chat_log", chat_session)
    monkeypatch.setattr(
        satellite_base, "async_get_pipeline",
        lambda _hass, _pipeline_id: SimpleNamespace(conversation_engine="conversation.llm"),
    )
    # The assistants of Home Assistant; the first is the preferred one.
    monkeypatch.setattr(assist_satellite, "async_get_pipelines", lambda _hass: list(made.pipelines))

    def chosen(_hass: Any, pipeline_id: str | None = None) -> Any:
        for candidate in made.pipelines:
            if pipeline_id in (None, candidate.id):
                return candidate
        raise PipelineNotFound("pipeline_not_found", f"Pipeline {pipeline_id} not found")

    monkeypatch.setattr(assist_satellite, "async_get_pipeline", chosen)
    # The address of a sound as it is; resolving it needs a whole Home Assistant.
    monkeypatch.setattr(satellite_base, "async_process_play_media_url", lambda _hass, url: url)
    monkeypatch.setattr(assist_satellite, "_RETRY_AFTER_SECONDS", 0)
    monkeypatch.setattr(assist_satellite, "_MIC_FREE_POLL_SECONDS", 0)
    # The few samples of a test from the first one on, without the silent start.
    monkeypatch.setattr(assist_audio, "MIC_START_SILENT_SECONDS", 0)
    monkeypatch.setattr(assist_audio, "_MIC_START_RISE_SECONDS", 0)
    return made


def _key(error: pytest.ExceptionInfo[HomeAssistantError]) -> str | None:
    return error.value.translation_key


# --- Where the satellite exists ---------------------------------------------


@pytest.mark.parametrize(("capabilities", "expected"), [
    (BOTH, True),
    ({"mic_capture": {"supported": True}}, False),
    ({"announcements": {"supported": True}}, False),
    ({"mic_capture": {"supported": False}, "announcements": {"supported": True}}, False),
    # A Classe 100X: the agent has no microphone path.
    ({"announcements": {"supported": False}, "doorbell_video": {"supported": True}}, False),
    ({}, False),
    (None, False),
])
def test_the_satellite_needs_the_microphone_and_the_speaker(
    capabilities: dict[str, Any] | None, expected: bool,
) -> None:
    assert assist_satellite_supported(capabilities) is expected
    entry = _FakeEntry(capabilities=capabilities or {})
    added: list[Any] = []

    asyncio.run(async_setup_entry(None, entry, added.extend))  # type: ignore[arg-type]

    assert [type(entity) for entity in added] == ([C300XAssistSatellite] if expected else [])
    assert ("assist_satellite" in _entry_platforms(entry, capabilities)) is expected  # type: ignore[arg-type]


def test_it_announces_and_starts_conversations(lab: _Lab) -> None:
    entity = lab.entity

    assert entity.supported_features == (
        AssistSatelliteEntityFeature.ANNOUNCE | AssistSatelliteEntityFeature.START_CONVERSATION
    )
    assert entity.unique_id == SATELLITE_ID
    assert entity.has_entity_name and entity.translation_key == "assist"
    assert entity.entity_category is None
    assert entity.should_poll is False
    assert entity.state == "idle"


# --- Listening ---------------------------------------------------------------


def test_a_press_listens_understands_answers_over_the_speaker_and_is_idle_again(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(_Mic(_sound(100, 300)))
        await lab.entity.async_listen()
        assert lab.entity.mic_open
        await lab.quiet()

    asyncio.run(run())

    assert lab.states == ["listening", "processing", "responding", "idle"]
    # The pipeline got 16 kHz mono from the stereo 8 kHz of the agent.
    assert lab.heard == [struct.pack("<4h", 100, 100, 200, 300)]
    [run_arguments] = lab.runs
    assert run_arguments["start_stage"] == "stt" and run_arguments["end_stage"] == "tts"
    assert run_arguments["satellite_id"] == lab.entity.entity_id
    assert run_arguments["stt_metadata"].sample_rate == 16000
    assert run_arguments["stt_metadata"].channel == 1
    # The microphone is given back and free before the answer plays.
    assert lab.events == ["open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert lab.api.mics[0].closed
    assert not lab.entity.mic_open
    assert lab.entity.mic_status == _status()


def test_the_microphone_is_closed_when_speech_is_over_not_when_the_run_ends(lab: _Lab) -> None:
    seen: list[tuple[str, bool, list[str]]] = []

    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        seen.append(("before", lab.api.mics[0].closed, list(lab.events)))
        emit(_event(PipelineEventType.STT_VAD_END))
        await asyncio.sleep(0)
        seen.append(("after", lab.api.mics[0].closed, lab.events[:2]))
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "x"}}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert seen == [("before", False, ["open"]), ("after", True, ["open", "stop"])]
    # One stop for the whole run, whichever events follow.
    assert lab.events.count("stop") == 1
    assert lab.states == ["listening", "idle"]


@pytest.mark.parametrize("kind", [PipelineEventType.ERROR, PipelineEventType.STT_END])
def test_an_error_or_the_end_of_speech_to_text_closes_the_microphone(
    lab: _Lab, kind: PipelineEventType,
) -> None:
    closed: list[bool] = []

    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(kind, {"code": "stt-no-text-recognized", "message": "nothing"}))
        closed.append(lab.api.mics[0].closed)
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert closed == [True]
    assert lab.events == ["open", "stop"]
    assert lab.states == ["listening", "idle"]


def test_after_a_press_nobody_spoke_into_the_next_press_listens(lab: _Lab) -> None:
    async def nothing_said(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(PipelineEventType.STT_VAD_END))
        emit(_event(PipelineEventType.ERROR, {"code": "stt-no-text-recognized", "message": "No text"}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = nothing_said
        lab.api.starts += [_Mic(_sound(1)), _Mic(_sound(2))]
        await lab.entity.async_listen()
        await lab.quiet()
        assert lab.entity.state == "idle" and not lab.entity.mic_open
        assert lab.events == ["open", "stop"]
        lab.script = _whole_run
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.states == ["listening", "idle", "listening", "processing", "responding", "idle"]
    assert lab.events == ["open", "stop", "open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert all(mic.closed for mic in lab.api.mics)


def test_the_answer_does_not_wait_for_a_microphone_stream_that_is_still_being_read(lab: _Lab) -> None:
    """The pipeline's speech arrives while the stream's next piece is awaited.

    Nothing of the answer's way may depend on that read: not on its end, its
    eight second timeout or the 20 seconds a capture lasts.
    """

    played_at: list[float] = []

    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        # The station sends nothing more: this read stays open.
        reading = asyncio.ensure_future(anext(audio, None))
        await asyncio.sleep(0.05)
        assert not reading.done()
        emit(_event(PipelineEventType.STT_VAD_END))
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "what time is it"}}))
        emit(_event(PipelineEventType.INTENT_START))
        emit(_event(PipelineEventType.INTENT_END))
        emit(_event(PipelineEventType.TTS_START))
        said = asyncio.get_running_loop().time()
        emit(_event(PipelineEventType.TTS_END, {"tts_output": {"url": ANSWER_URL, "token": "t"}}))
        emit(_event(PipelineEventType.RUN_END))
        for _round in range(200):
            if f"played {ANSWER_URL}" in lab.events:
                played_at.append(asyncio.get_running_loop().time() - said)
                break
            await asyncio.sleep(0.01)
        # The closed capture ended the read as well.
        assert await asyncio.wait_for(reading, 1) is None

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert played_at and played_at[0] < 0.5
    assert lab.states == ["listening", "processing", "responding", "idle"]


def test_a_run_that_only_ends_closes_the_microphone(lab: _Lab) -> None:
    async def script(emit: Any, _audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.api.mics[0].closed
    assert lab.events == ["open", "stop"]


def test_a_pipeline_that_fails_to_start_gives_the_microphone_back(
    lab: _Lab, caplog: pytest.LogCaptureFixture,
) -> None:
    async def script(_emit: Any, _audio: Any) -> None:
        raise HomeAssistantError("pipeline not found")

    async def run() -> None:
        lab.script = script
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.api.mics[0].closed
    assert lab.events == ["open", "stop"]
    assert "pipeline not found" in caplog.text
    assert lab.entity.state == "idle"


def test_the_answer_waits_until_the_station_has_its_sound_path_back(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(_Mic(_sound(1)))
        # Still setting the audio chip back when the stop is answered.
        lab.api.stops.append(_status("stopped", busy=True))
        lab.api.statuses += [
            _status("stopped", busy=True), C300XAgentApiConnectionError("timeout"), _status("stopped"),
        ]
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    # No announcement is taken while the agent says busy: the answer waits for it.
    assert lab.events == [
        "open", "stop", "status", "status", "status", f"play {ANSWER_URL}", f"played {ANSWER_URL}",
    ]


def test_a_station_that_does_not_free_its_microphone_is_not_waited_for_forever(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assist_satellite, "_MIC_FREE_SECONDS", 0)

    async def run() -> None:
        lab.api.starts.append(_Mic(_sound(1)))
        lab.api.stops.append(_status("stopped", busy=True))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert lab.states[-1] == "idle"
    assert lab.entity.mic_status == _status("stopped", busy=True)


def test_an_answer_the_speaker_does_not_play_still_ends_idle(
    lab: _Lab, caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        lab.entry.runtime_data.speaker_queue.error = HomeAssistantError("The C300X is using its speaker")
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.states == ["listening", "processing", "responding", "idle"]
    assert "did not play the answer of Assist" in caplog.text


def test_speech_that_could_not_be_made_leaves_no_answer_pending(lab: _Lab) -> None:
    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "x"}}))
        emit(_event(PipelineEventType.TTS_START))
        emit(_event(PipelineEventType.ERROR, {"code": "tts-failed"}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.states == ["listening", "responding", "idle"]
    assert not any(event.startswith("play") for event in lab.events)


async def _asks_back(emit: Callable[[PipelineEvent], None], audio: Any) -> None:
    """A pipeline whose assistant answers with a question."""

    emit(_event(PipelineEventType.RUN_START))
    emit(_event(PipelineEventType.STT_START))
    await anext(audio)
    emit(_event(PipelineEventType.STT_VAD_END))
    emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "set a timer"}}))
    emit(_event(PipelineEventType.INTENT_START))
    emit(_event(PipelineEventType.INTENT_END, {
        "intent_output": {"conversation_id": "conversation-1", "continue_conversation": True},
    }))
    emit(_event(PipelineEventType.TTS_START))
    emit(_event(PipelineEventType.TTS_END, {"tts_output": {"url": "/api/tts_proxy/question.mp3"}}))
    emit(_event(PipelineEventType.RUN_END))


def _then(lab: _Lab, *scripts: Script) -> None:
    """One script per run, in order; the last one for every later run."""

    left = list(scripts)

    async def script(emit: Callable[[PipelineEvent], None], audio: Any) -> None:
        await (left.pop(0) if len(left) > 1 else left[0])(emit, audio)

    lab.script = script


QUESTION = ["open", "stop", "play /api/tts_proxy/question.mp3", "played /api/tts_proxy/question.mp3"]


def test_after_an_answer_that_asks_back_the_station_listens_again(lab: _Lab) -> None:
    async def run() -> None:
        _then(lab, _asks_back, _whole_run)
        lab.api.starts += [_Mic(_sound(1)), _Mic(_sound(2))]
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    # The microphone opens again only after the question has been played to its end.
    assert lab.events == [*QUESTION, "open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert lab.states == [
        "listening", "processing", "responding", "idle",
        "listening", "processing", "responding", "idle",
    ]
    # The second run is the same conversation, and one that does not ask ends it.
    assert [run["conversation_id"] for run in lab.runs] == ["conversation-1", "conversation-1"]
    assert all(mic.closed for mic in lab.api.mics) and not lab.entity.mic_open


def test_an_assistant_that_keeps_asking_is_listened_to_each_time(lab: _Lab) -> None:
    async def run() -> None:
        _then(lab, _asks_back, _asks_back, _whole_run)
        lab.api.starts += [_Mic(_sound(1)), _Mic(_sound(2)), _Mic(_sound(3))]
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == [*QUESTION, *QUESTION, "open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert lab.entity.state == "idle"


@pytest.mark.parametrize("data", [
    None, {}, {"intent_output": {}}, {"intent_output": {"continue_conversation": False}},
    {"intent_output": {"continue_conversation": "yes"}},
])
def test_an_answer_that_does_not_ask_back_ends_the_conversation(
    lab: _Lab, data: dict[str, Any] | None,
) -> None:
    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "x"}}))
        emit(_event(PipelineEventType.INTENT_END, data))
        emit(_event(PipelineEventType.TTS_START))
        emit(_event(PipelineEventType.TTS_END, {"tts_output": {"url": ANSWER_URL}}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]


@pytest.mark.parametrize("result", ["preempted", "stopped", "device_busy", "unknown"])
def test_a_question_that_was_not_played_to_its_end_is_not_listened_for(lab: _Lab, result: str) -> None:
    async def run() -> None:
        _then(lab, _asks_back)
        # A door call took the speaker, or somebody stopped the sound.
        lab.entry.runtime_data.speaker_queue.results.append(result)
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "stop", "play /api/tts_proxy/question.mp3", f"{result} /api/tts_proxy/question.mp3"]
    assert lab.states == ["listening", "processing", "responding", "idle"]


def test_a_question_the_speaker_refused_is_not_listened_for(lab: _Lab) -> None:
    async def run() -> None:
        _then(lab, _asks_back)
        lab.entry.runtime_data.speaker_queue.error = HomeAssistantError("The C300X is using its speaker")
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "stop"]
    assert lab.entity.state == "idle"


@pytest.mark.parametrize("refusal", ["mic_ring_busy", "mic_media_busy", "mic_device_busy"])
def test_a_ring_a_call_or_a_view_ends_the_conversation_instead_of_listening_again(
    lab: _Lab, refusal: str, caplog: pytest.LogCaptureFixture,
) -> None:
    async def run() -> None:
        _then(lab, _asks_back)
        lab.api.starts += [
            _Mic(_sound(1)), C300XAgentApiConnectionError(refusal, agent_state=refusal), _Mic(_sound(2)),
        ]
        await lab.entity.async_listen()
        await lab.quiet()
        # Nothing is left over: the next press listens.
        _then(lab, _whole_run)
        await lab.entity.async_listen()
        await lab.quiet()

    with caplog.at_level("INFO"):
        asyncio.run(run())

    assert lab.events == [*QUESTION, "open", "open", "stop", f"play {ANSWER_URL}", f"played {ANSWER_URL}"]
    assert "does not listen for the answer" in caplog.text
    assert lab.states[:4] == ["listening", "processing", "responding", "idle"]
    assert lab.entity.state == "idle"


def test_listening_again_waits_until_the_speaker_is_off_and_is_not_retried(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assist_satellite, "_SPEAKER_OFF_POLL_SECONDS", 0)

    async def hears_nothing(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        assert await anext(audio, None) is None
        emit(_event(PipelineEventType.ERROR, {"code": "stt-stream-failed"}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        _then(lab, _asks_back, hears_nothing)
        busy = C300XAgentApiConnectionError("busy", agent_state="mic_announcement_busy")
        # The agent still switches the speaker off after the question; then the
        # capture gives way at once. Without a press there is no touch tone to wait out.
        lab.api.starts += [_Mic(_sound(1)), busy, busy, _Mic(_END)]
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == [*QUESTION, "open", "open", "open", "status"]
    assert lab.entity.state == "idle"
    assert lab.entity.mic_status == _status("yielded")


def test_an_announcement_ends_the_wait_for_what_is_said_to_a_question(lab: _Lab) -> None:
    async def listens_on(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        await asyncio.sleep(30)

    async def run() -> None:
        _then(lab, _asks_back, listens_on)
        lab.api.starts += [_Mic(_sound(1)), _Mic(_sound(2))]
        await lab.entity.async_listen()
        for _round in range(100):
            if lab.events.count("open") == 2 and lab.entity.state == "listening":
                break
            await asyncio.sleep(0)
        assert lab.entity.mic_open
        await lab.entity.async_internal_announce(media_id="/local/gong.mp3", preannounce=False)
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == [*QUESTION, "open", "stop", "play /local/gong.mp3", "played /local/gong.mp3"]
    assert lab.api.mics[1].closed and lab.entity.state == "idle"


TONE_SWITCH = "switch.c300x_listening_tone"


def _tone(lab: _Lab, state: str | None) -> None:
    """The station's Listening tone switch with that state; None: disabled by the user."""

    lab.registry["switch.bticino_c300x.c300x-0123456789ab_assist_listening_tone"] = TONE_SWITCH
    if state is None:
        lab.hass.state_values.pop(TONE_SWITCH, None)
    else:
        lab.hass.state_values[TONE_SWITCH] = state


@pytest.mark.parametrize(("state", "cue"), [("on", True), ("off", False), (None, True), ("unavailable", True)])
def test_every_start_of_the_microphone_asks_for_the_tone_the_switch_allows(
    lab: _Lab, state: str | None, cue: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assist_satellite, "_EARLY_YIELD_SECONDS", 60)

    async def run() -> None:
        _tone(lab, state)
        # A press whose first capture the touch tone cut off, with an answer that asks back.
        _then(lab, _asks_back, _whole_run)
        lab.api.starts += [_Mic(_END), _Mic(_sound(1)), _Mic(_sound(2)), _Mic(_sound(3))]
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_listen()
        await lab.quiet()
        # A conversation Home Assistant starts.
        await lab.entity.async_internal_start_conversation(start_media_id="/local/ask.mp3", preannounce=False)
        await lab.quiet()

    asyncio.run(run())

    # The press, its second start, the follow-up and the started conversation.
    assert lab.api.cues == [cue] * 4


def test_without_the_switch_the_tone_is_on(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.api.cues == [True]


def test_the_switch_is_read_at_each_start(lab: _Lab) -> None:
    async def run() -> None:
        _tone(lab, "off")
        _then(lab, _asks_back, _whole_run)
        lab.api.starts += [_Mic(_sound(1)), _Mic(_sound(2))]
        await lab.entity.async_listen()
        for _round in range(100):
            if "played /api/tts_proxy/question.mp3" in lab.events:
                break
            await asyncio.sleep(0)
        # Switched on while the question played: the follow-up has the tone.
        _tone(lab, "on")
        await lab.quiet()

    asyncio.run(run())

    assert lab.api.cues[0] is False and len(lab.api.cues) == 2


def test_a_capture_that_ends_by_itself_ends_the_sound_without_a_stop(lab: _Lab) -> None:
    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        async for _sound_piece in audio:
            pass
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "x"}}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        # The agent ends the capture after its 20 seconds.
        lab.api.starts.append(_Mic(_sound(1), _sound(2), _END))
        lab.api.statuses.append(_status("completed"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    # A press is asked once whether the station cut it off; no stop is needed.
    assert lab.events == ["open", "status", "status"]
    assert len(lab.heard) == 2
    assert lab.entity.mic_status == _status()


def test_a_stream_that_breaks_ends_the_sound_for_the_pipeline(
    lab: _Lab, caplog: pytest.LogCaptureFixture,
) -> None:
    ended: list[str] = []

    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        async for _sound_piece in audio:
            pass
        ended.append("sound over")
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1), TimeoutError()))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert ended == ["sound over"]
    assert "microphone stream broke off" in caplog.text
    assert lab.states[-1] == "idle"


# --- The touch tone of the press ----------------------------------------------


async def _hears_everything(emit: Any, audio: Any) -> None:
    emit(_event(PipelineEventType.RUN_START))
    emit(_event(PipelineEventType.STT_START))
    async for _sound_piece in audio:
        pass
    emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "x"}}))
    emit(_event(PipelineEventType.RUN_END))


def test_a_press_the_stations_touch_tone_cut_off_is_started_once_more(lab: _Lab) -> None:
    async def run() -> None:
        lab.script = _hears_everything
        # The station takes its sound path for the tone of the tile, then again for a ring.
        lab.api.starts += [_Mic(_sound(1), _END), _Mic(_sound(7), _END), _Mic(_sound(9), _END)]
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    # One retry, in the same pipeline run; the second early end is taken as it is.
    assert lab.events == ["open", "status", "open", "status"]
    assert len(lab.runs) == 1
    assert lab.heard == [struct.pack("<2h", 1, 1), struct.pack("<2h", 7, 7)]
    assert lab.states == ["listening", "idle"]


def test_the_retry_waits_a_moment_for_the_tone(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []
    sleep = asyncio.sleep

    async def record(seconds: float) -> None:
        waits.append(seconds)
        await sleep(0)

    monkeypatch.setattr(assist_satellite, "_RETRY_AFTER_SECONDS", 0.6)
    monkeypatch.setattr(assist_satellite.asyncio, "sleep", record)

    async def run() -> None:
        lab.script = _hears_everything
        lab.api.starts += [_Mic(_END), _Mic(_END)]
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert 0.6 in waits
    assert lab.events.count("open") == 2
    assert assist_satellite._EARLY_YIELD_SECONDS == 1.0


@pytest.mark.parametrize("result", ["completed", "stopped", "closed", "device_busy", ""])
def test_an_early_end_for_another_reason_is_not_started_again(lab: _Lab, result: str) -> None:
    async def run() -> None:
        lab.script = _hears_everything
        lab.api.starts.append(_Mic(_END))
        lab.api.statuses.append(_status(result))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events.count("open") == 1


def test_a_capture_the_station_cuts_off_later_is_not_started_again(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Later than the first second: a ring or a call, not the tone of the press.
    monkeypatch.setattr(assist_satellite, "_EARLY_YIELD_SECONDS", 0)

    async def run() -> None:
        lab.script = _hears_everything
        lab.api.starts.append(_Mic(_sound(1), _END))
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "status"]


def test_a_retry_the_agent_refuses_ends_the_sound(lab: _Lab) -> None:
    async def run() -> None:
        lab.script = _hears_everything
        lab.api.starts += [_Mic(_END), C300XAgentApiConnectionError("busy", http_status=409)]
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "status", "open", "status"]
    assert lab.states == ["listening", "idle"]


# --- Refusals ----------------------------------------------------------------


def _refusal(status: int, code: str) -> C300XAgentApiConnectionError:
    return C300XAgentApiConnectionError(f"HTTP {status}", http_status=status, agent_state=code)


REFUSAL_KEYS = {
    "mic_unsupported": "assist_mic_unsupported",
    "mic_busy": "assist_mic_busy",
    "mic_announcement_busy": "assist_mic_announcement_busy",
    "mic_ring_busy": "assist_mic_ring_busy",
    "mic_media_busy": "assist_mic_media_busy",
    "mic_device_busy": "assist_mic_device_busy",
    "mic_start_failed": "assist_mic_failed",
    "mic_sound_path_failed": "assist_mic_failed",
}


def test_every_refusal_of_the_agent_has_a_text_of_its_own() -> None:
    assert assist_satellite._REFUSALS == REFUSAL_KEYS


@pytest.mark.parametrize(("refusal", "key"), [
    *((_refusal(500 if "failed" in code else 409, code), key) for code, key in REFUSAL_KEYS.items()),
    (_refusal(409, "something_new"), "assist_mic_failed"),
    (C300XAgentApiConnectionError("timed out"), "assist_mic_failed"),
    (C300XAgentApiResponseError("unknown stream"), "assist_mic_failed"),
])
def test_a_refused_microphone_is_a_translated_error_and_nothing_runs(
    lab: _Lab, refusal: Exception, key: str,
) -> None:
    async def run() -> None:
        lab.api.starts.append(refusal)
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == key
        assert error.value.translation_domain == "bticino_c300x"
        await lab.quiet()
        # The next press works again.
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events[:1] == ["open"]
    assert len(lab.runs) == 1


def test_a_press_whose_capture_gave_way_before_it_answered_is_started_once_more(lab: _Lab) -> None:
    async def run() -> None:
        lab.script = _hears_everything
        # No answer at all: the touch tone took the sound path first. The second
        # capture is cut off early as well, and that is taken as it is.
        lab.api.starts += [C300XMicNoAnswerError("no answer"), _Mic(_sound(3), _END), _Mic(_sound(9), _END)]
        lab.api.statuses.append(_status("yielded", busy=True))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.events == ["open", "status", "open", "status"]
    assert lab.heard == [struct.pack("<2h", 3, 3)]
    assert len(lab.runs) == 1


def test_a_press_that_gets_no_answer_twice_says_the_station_took_its_microphone(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts += [C300XMicNoAnswerError("no answer"), C300XMicNoAnswerError("no answer")]
        lab.api.statuses += [_status("yielded"), _status("yielded")]
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_mic_yielded"

    asyncio.run(run())

    assert lab.events == ["open", "status", "open", "status"]
    assert lab.runs == [] and lab.entity.state == "idle"
    assert lab.entity.extra_state_attributes == {"last_result": "yielded"}


def test_no_answer_without_a_yield_is_a_failure_and_not_retried(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(C300XMicNoAnswerError("no answer"))
        lab.api.statuses.append(_status("stopped"))
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_mic_failed"
        lab.api.starts.append(C300XMicNoAnswerError("no answer"))
        lab.api.statuses.append(C300XAgentApiConnectionError("gone"))
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_mic_failed"

    asyncio.run(run())

    assert lab.events == ["open", "status", "open", "status"]


def test_a_conversation_whose_capture_gave_way_is_not_started_again(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(C300XMicNoAnswerError("no answer"))
        lab.api.statuses.append(_status("yielded"))
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_internal_start_conversation(
                start_media_id="http://ha.local/hello.mp3", preannounce=False,
            )
        assert _key(error) == "assist_mic_yielded"

    asyncio.run(run())

    assert lab.events.count("open") == 1


def test_a_conversation_waits_until_the_speaker_is_off_after_its_announcement(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assist_satellite, "_SPEAKER_OFF_POLL_SECONDS", 0)

    async def run() -> None:
        lab.api.starts += [
            _refusal(409, "mic_announcement_busy"), _refusal(409, "mic_announcement_busy"), _Mic(_sound(1)),
        ]
        await lab.entity.async_internal_start_conversation(
            start_media_id="http://ha.local/hello.mp3", preannounce=False,
        )
        await lab.quiet()

    asyncio.run(run())

    assert lab.events[2:5] == ["open", "open", "open"]
    assert len(lab.runs) == 1


def test_a_speaker_that_stays_on_refuses_the_conversation(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(assist_satellite, "_SPEAKER_OFF_SECONDS", 0)

    async def run() -> None:
        lab.api.starts.append(_refusal(409, "mic_announcement_busy"))
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_internal_start_conversation(
                start_media_id="http://ha.local/hello.mp3", preannounce=False,
            )
        assert _key(error) == "assist_mic_announcement_busy"

    asyncio.run(run())


def test_a_press_while_a_sound_plays_is_refused_at_once(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(_refusal(409, "mic_announcement_busy"))
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_mic_announcement_busy"

    asyncio.run(run())

    assert lab.events == ["open"]


@pytest.mark.parametrize("result", sorted(MIC_RESULTS))
def test_how_the_last_capture_ended_is_an_attribute_with_a_text(
    lab: _Lab, result: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Not the first second of a press: nothing is started again.
    monkeypatch.setattr(assist_satellite, "_EARLY_YIELD_SECONDS", 0)
    assert lab.entity.extra_state_attributes == {"last_result": ""}

    async def run() -> None:
        lab.script = _hears_everything
        lab.api.starts.append(_Mic(_sound(1), _END))
        lab.api.statuses.append(_status(result))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert lab.entity.extra_state_attributes == {"last_result": result}
    problem = result in {"device_busy", "sound_path_failed", "capture_failed", "timeout", "failed"}
    assert ("capture ended early" in caplog.text) is problem
    for name in ("strings.json", *(f"translations/{code}.json" for code in ("en", "de", "es", "fr", "it"))):
        texts = json.loads((INTEGRATION / name).read_text(encoding="utf-8"))
        states = texts["entity"]["assist_satellite"]["assist"]["state_attributes"]["last_result"]["state"]
        assert states[result]
        assert set(states) == MIC_RESULTS | {"unknown"}


def test_a_result_the_integration_does_not_know_reads_unknown(lab: _Lab) -> None:
    lab.entity.mic_status = _status("something_new")

    assert lab.entity.extra_state_attributes == {"last_result": "unknown"}


def test_a_second_press_while_it_listens_is_refused(lab: _Lab) -> None:
    async def run() -> None:
        await lab.entity.async_listen()
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_busy"
        assert lab.events == ["open"]
        lab.api.mics[0].send(_sound(1))
        await lab.quiet()

    asyncio.run(run())

    assert lab.states[-1] == "idle"


def test_a_press_while_the_microphone_is_starting_is_refused(lab: _Lab) -> None:
    async def run() -> None:
        first = asyncio.create_task(lab.entity.async_listen())
        await asyncio.sleep(0)
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_busy"
        await first
        lab.api.mics[0].send(_sound(1))
        await lab.quiet()

    asyncio.run(run())

    assert lab.events.count("open") == 1


def test_there_are_no_wake_words_to_configure(lab: _Lab) -> None:
    configuration = lab.entity.async_get_configuration()

    assert configuration == AssistSatelliteConfiguration(
        available_wake_words=[], active_wake_words=[], max_active_wake_words=0,
    )
    with pytest.raises(HomeAssistantError) as error:
        asyncio.run(lab.entity.async_set_configuration(configuration))
    assert _key(error) == "assist_wake_words_unsupported"


# --- Home Assistant starts: announce, conversation, question -------------------


def test_an_announcement_plays_its_chime_and_its_sound_through_the_queue(lab: _Lab) -> None:
    async def run() -> None:
        await lab.entity.async_internal_announce(
            media_id="http://ha.local/a.mp3", preannounce_media_id="http://ha.local/chime.mp3",
        )

    asyncio.run(run())

    assert lab.events == [
        "play http://ha.local/chime.mp3", "played http://ha.local/chime.mp3",
        "play http://ha.local/a.mp3", "played http://ha.local/a.mp3",
    ]
    assert lab.states == ["responding", "idle"]


def test_an_announcement_ends_a_running_conversation_first(lab: _Lab) -> None:
    async def run() -> None:
        await lab.entity.async_listen()
        await lab.listening()
        await lab.entity.async_internal_announce(media_id="http://ha.local/a.mp3", preannounce=False)
        await lab.quiet()

    asyncio.run(run())

    assert lab.api.mics[0].closed
    # The microphone is stopped and free before the announcement plays.
    assert lab.events == [
        "open", "stop", "play http://ha.local/a.mp3", "played http://ha.local/a.mp3",
    ]
    assert lab.states[-1] == "idle"


def test_home_assistant_starts_a_conversation_by_announcing_then_listening(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_internal_start_conversation(
            start_media_id="http://ha.local/hello.mp3", preannounce=False,
            extra_system_prompt="The visitor is at the gate",
        )
        # Back as soon as the station listens; the run goes on in the background.
        assert lab.events == ["play http://ha.local/hello.mp3", "played http://ha.local/hello.mp3", "open"]
        await lab.quiet()

    asyncio.run(run())

    assert lab.states == ["responding", "idle", "listening", "processing", "responding", "idle"]
    [run_arguments] = lab.runs
    assert run_arguments["conversation_extra_system_prompt"] == "The visitor is at the gate"
    assert run_arguments["conversation_id"] == "conversation-1"
    assert lab.events[-2:] == [f"play {ANSWER_URL}", f"played {ANSWER_URL}"]


def test_a_conversation_home_assistant_starts_is_not_retried_after_an_early_yield(lab: _Lab) -> None:
    async def run() -> None:
        lab.script = _hears_everything
        lab.api.starts.append(_Mic(_END))
        lab.api.statuses.append(_status("yielded"))
        await lab.entity.async_internal_start_conversation(
            start_media_id="http://ha.local/hello.mp3", preannounce=False,
        )
        await lab.quiet()

    asyncio.run(run())

    # No press, so no touch tone: the station needed its sound path itself.
    assert lab.events.count("open") == 1


def test_a_conversation_the_microphone_refuses_is_a_translated_error(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.starts.append(_refusal(409, "mic_media_busy"))
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_internal_start_conversation(
                start_media_id="http://ha.local/hello.mp3", preannounce=False,
            )
        assert _key(error) == "assist_mic_media_busy"

    asyncio.run(run())

    assert lab.states == ["responding", "idle"]
    assert lab.runs == []


def test_a_question_is_asked_and_what_was_said_comes_back(lab: _Lab) -> None:
    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "yes please"}}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> Any:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        answer = await lab.entity.async_internal_ask_question(
            question_media_id="http://ha.local/question.mp3", preannounce=False,
        )
        await lab.quiet()
        return answer

    answer = asyncio.run(run())

    assert answer.sentence == "yes please" and answer.id is None
    # A question ends with what was heard: no answer is spoken.
    assert lab.runs[0]["end_stage"] == "stt"
    assert lab.events == [
        "play http://ha.local/question.mp3", "played http://ha.local/question.mp3",
        "open", "stop",
    ]
    assert lab.states[-1] == "idle"


# --- Its entities ------------------------------------------------------------


def test_the_button_starts_listening_on_the_loaded_satellite(lab: _Lab) -> None:
    listen = button.C300XAssistListenButton(lab.entry)  # type: ignore[arg-type]

    async def run() -> None:
        with pytest.raises(HomeAssistantError) as error:
            await listen.async_press()
        assert _key(error) == "assist_satellite_not_loaded"
        await lab.entity.async_added_to_hass()
        lab.api.starts.append(_Mic(_sound(1)))
        await listen.async_press()
        await lab.quiet()
        await lab.entity.async_will_remove_from_hass()

    asyncio.run(run())

    assert lab.events[0] == "open"
    assert listen.translation_key == "assist_listen" and listen.entity_category is None
    assert listen.unique_id == "c300x-0123456789ab_assist_listen"
    assert lab.entry.runtime_data.assist_satellite is None


def test_removing_the_satellite_closes_an_open_microphone(lab: _Lab) -> None:
    async def run() -> None:
        await lab.entity.async_added_to_hass()
        await lab.entity.async_listen()
        await lab.listening()
        await lab.entity.async_will_remove_from_hass()
        await lab.quiet()

    asyncio.run(run())

    assert lab.api.mics[0].closed
    assert lab.events[:2] == ["open", "stop"]


def test_the_two_selects_are_those_of_the_pipeline_component_on_the_station(lab: _Lab) -> None:
    lab.hass.data[pipeline_select.KEY_ASSIST_PIPELINE] = SimpleNamespace(
        pipeline_store=SimpleNamespace(
            async_items=lambda: [SimpleNamespace(name="Local"), SimpleNamespace(name="Cloud")],
        ),
    )

    pipeline, sensitivity = assist_selects.assist_selects(lab.hass, lab.entry)  # type: ignore[arg-type]

    assert isinstance(pipeline, pipeline_select.AssistPipelineSelect)
    assert isinstance(sensitivity, pipeline_select.VadSensitivitySelect)
    assert pipeline.unique_id == f"{SATELLITE_ID}-pipeline"
    assert sensitivity.unique_id == f"{SATELLITE_ID}-vad_sensitivity"
    assert pipeline.options == ["preferred", "Cloud", "Local"]
    assert set(sensitivity.options) == {"default", "aggressive", "relaxed"}
    for entity in (pipeline, sensitivity):
        assert entity.has_entity_name
        assert entity.entity_category is EntityCategory.CONFIG
        assert entity.device_info == lab.entity.device_info
    assert (pipeline.translation_key, sensitivity.translation_key) == ("pipeline", "vad_sensitivity")
    # A choice kept in Home Assistant: readable while the station is away.
    lab.entry.runtime_data.connection_state.available = False
    assert pipeline.available and sensitivity.available
    assert not lab.entity.available


@pytest.mark.parametrize("supported", [True, False])
def test_the_selects_exist_only_with_the_satellite(lab: _Lab, supported: bool) -> None:
    lab.hass.data[pipeline_select.KEY_ASSIST_PIPELINE] = SimpleNamespace(
        pipeline_store=SimpleNamespace(async_items=lambda: []),
    )
    if not supported:
        lab.entry.capabilities.pop("mic_capture")
    added: list[Any] = []

    asyncio.run(select.async_setup_entry(lab.hass, lab.entry, added.extend))  # type: ignore[arg-type]

    assert len(added) == (2 if supported else 0)


def test_the_satellite_reads_its_assistant_and_sensitivity_from_the_selects(lab: _Lab) -> None:
    entity = lab.entity
    # Not registered yet, for example disabled before the first start.
    assert entity.pipeline_entity_id is None and entity.vad_sensitivity_entity_id is None

    lab.registry[f"select.bticino_c300x.{SATELLITE_ID}-pipeline"] = "select.c300x_assistant"
    lab.registry[f"select.bticino_c300x.{SATELLITE_ID}-vad_sensitivity"] = "select.c300x_finished"
    # Registered but disabled: no state, so the preferred assistant is used.
    assert entity.pipeline_entity_id is None and entity.vad_sensitivity_entity_id is None

    lab.hass.state_values.update({"select.c300x_assistant": "preferred", "select.c300x_finished": "relaxed"})
    assert entity.pipeline_entity_id == "select.c300x_assistant"
    assert entity.vad_sensitivity_entity_id == "select.c300x_finished"
    assert entity._resolve_pipeline() is None
    assert entity._resolve_vad_sensitivity() == pipeline_select.VadSensitivity.to_seconds(
        pipeline_select.VadSensitivity.RELAXED
    )

    lab.hass.state_values["select.c300x_finished"] = "unavailable"
    assert entity.vad_sensitivity_entity_id is None


# --- Diagnostics, texts, manifest ----------------------------------------------


def test_diagnostics_show_the_microphone_state_and_never_sound_or_text(lab: _Lab) -> None:
    async def run() -> None:
        await lab.entity.async_added_to_hass()
        lab.api.starts.append(_Mic(_sound(1)))
        lab.api.statuses.append(_status("stopped"))
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())
    report = assist_diagnostics(lab.entry.runtime_data)

    assert report == {
        "supported": True, "satellite_loaded": True, "satellite_state": "idle", "mic_open": False,
        "last_status": {"capturing": False, "busy": False, "last_result": "stopped"},
    }
    text = json.dumps(report)
    assert "open the gate" not in text and ANSWER_URL not in text


def test_diagnostics_without_a_satellite() -> None:
    assert assist_diagnostics(None) is None
    runtime = SimpleNamespace(capabilities={"announcements": {"supported": True}})
    assert assist_diagnostics(runtime) == {
        "supported": False, "satellite_loaded": False, "satellite_state": None, "mic_open": False,
        "last_status": None,
    }


ERROR_KEYS = (
    "assist_busy", "assist_satellite_not_loaded", "assist_wake_words_unsupported",
    "assist_mic_yielded", *sorted(set(REFUSAL_KEYS.values())),
)


@pytest.mark.parametrize("name", ["strings.json", *(f"translations/{code}.json" for code in ("en", "de", "es", "fr", "it"))])
def test_every_text_of_the_satellite_is_translated(name: str) -> None:
    texts = json.loads((INTEGRATION / name).read_text(encoding="utf-8"))

    for key in ERROR_KEYS:
        message = texts["exceptions"][key]["message"]
        assert message and "http" not in message
    assert texts["entity"]["assist_satellite"]["assist"]["name"]
    assert texts["entity"]["button"]["assist_listen"]["name"]
    assert texts["entity"]["select"]["pipeline"]["state"].keys() == {"preferred"}
    assert texts["entity"]["select"]["vad_sensitivity"]["state"].keys() == {"default", "aggressive", "relaxed"}
    # The button's name is quoted in the wake word text as it is shown.
    assert texts["entity"]["button"]["assist_listen"]["name"] in texts["exceptions"]["assist_wake_words_unsupported"]["message"]


def test_the_satellites_entities_have_icons_and_the_pipeline_is_a_dependency() -> None:
    icons = json.loads((INTEGRATION / "icons.json").read_text(encoding="utf-8"))["entity"]
    manifest = json.loads((INTEGRATION / "manifest.json").read_text(encoding="utf-8"))

    assert icons["assist_satellite"]["assist"]["default"].startswith("mdi:")
    assert icons["button"]["assist_listen"]["default"].startswith("mdi:")
    assert icons["select"]["pipeline"]["default"].startswith("mdi:")
    assert icons["select"]["vad_sensitivity"]["default"].startswith("mdi:")
    # The selects and the pipeline events come from this component.
    assert "assist_pipeline" in manifest["dependencies"]
    assert manifest["requirements"] == []


# --- The talk key on the station's display -----------------------------------


async def _listens_until_the_microphone_closes(emit: Callable[[PipelineEvent], None], audio: Any) -> None:
    emit(_event(PipelineEventType.RUN_START))
    emit(_event(PipelineEventType.STT_START))
    async for _sound_piece in audio:
        pass
    emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "open the gate"}}))
    emit(_event(PipelineEventType.RUN_END))


def test_the_display_has_no_talk_key_without_a_usable_satellite(lab: _Lab) -> None:
    assert assist_display_state(lab.entry) is None and assist_display_status(lab.entry) == {}  # type: ignore[arg-type]

    async def run() -> None:
        with pytest.raises(KeyError):
            await async_assist_key(lab.entry)  # type: ignore[arg-type]
        await lab.entity.async_added_to_hass()
        assert assist_display_status(lab.entry) == {"assist": "idle"}  # type: ignore[arg-type]
        lab.entry.runtime_data.connection_state.available = False
        assert assist_display_status(lab.entry) == {}  # type: ignore[arg-type]
        lab.entry.runtime_data.connection_state.available = True
        lab.entry.capabilities.pop("mic_capture")
        assert assist_display_status(lab.entry) == {}  # type: ignore[arg-type]

    asyncio.run(run())

    assert lab.events == []


def test_a_tap_on_the_display_listens_and_a_second_tap_ends_the_listening(lab: _Lab) -> None:
    answers: list[dict[str, Any]] = []
    shown: list[str | None] = []

    async def run() -> None:
        lab.script = _listens_until_the_microphone_closes
        await lab.entity.async_added_to_hass()
        answers.append(await async_execute_dashboard_action(lab.hass, lab.entry, "assist_key"))  # type: ignore[arg-type]
        # Before the pipeline has said that it listens: the microphone is being opened.
        shown.append(assist_display_state(lab.entry))  # type: ignore[arg-type]
        await lab.opened()
        lab.api.mics[0].send(_sound(1))
        await lab.listening()
        assert not lab.api.mics[0].closed
        answers.append(await async_execute_dashboard_action(lab.hass, lab.entry, "assist_key"))  # type: ignore[arg-type]
        assert lab.api.mics[0].closed
        await lab.quiet()
        shown.append(assist_display_state(lab.entry))  # type: ignore[arg-type]

    asyncio.run(run())

    assert answers == [
        {"ok": True, "action_id": "assist_key", "assist": "listening"},
        {"ok": True, "action_id": "assist_key", "assist": "listening"},
    ]
    assert shown == ["listening", "idle"]
    # One capture, ended by the second tap; the pipeline got what was said until then.
    assert lab.events == ["open", "stop"] and len(lab.heard) == 1
    assert lab.states == ["listening", "idle"]


@pytest.mark.parametrize(("stage", "state"), [
    (PipelineEventType.INTENT_START, "processing"),
    (PipelineEventType.TTS_START, "responding"),
])
def test_a_tap_while_the_assistant_thinks_or_answers_does_nothing(
    lab: _Lab, stage: PipelineEventType, state: str,
) -> None:
    answers: list[dict[str, Any]] = []

    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "x"}}))
        emit(_event(PipelineEventType.INTENT_START))
        if stage is PipelineEventType.TTS_START:
            emit(_event(PipelineEventType.INTENT_END))
            emit(_event(PipelineEventType.TTS_START))
        answers.append(await async_assist_key(lab.entry))  # type: ignore[arg-type]
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1)))
        await lab.entity.async_added_to_hass()
        await lab.entity.async_listen()
        await lab.quiet()

    asyncio.run(run())

    assert answers == [{"ok": True, "action_id": "assist_key", "assist": state}]
    assert lab.events.count("open") == 1


def test_a_tap_is_answered_before_the_microphone_and_a_second_one_starts_nothing(lab: _Lab) -> None:
    """The station waits 3 s for the answer; the microphone can take longer to open.

    The start was awaited in the answer, so the station's timeout cancelled
    it: a tone, then nothing listened.
    """

    answers: list[dict[str, Any]] = []
    shown: list[str | None] = []

    async def run() -> None:
        lab.script = _listens_until_the_microphone_closes
        lab.api.open_gate = asyncio.Event()
        await lab.entity.async_added_to_hass()
        for _tap in range(2):
            # Within the time the station waits, while the microphone has not answered.
            answers.append(await asyncio.wait_for(
                async_execute_dashboard_action(lab.hass, lab.entry, "assist_key"),  # type: ignore[arg-type]
                timeout=1,
            ))
            await asyncio.sleep(0)
            shown.append(assist_display_state(lab.entry))  # type: ignore[arg-type]
        assert lab.events == ["open"] and not lab.entity.mic_open
        # The Talk to Assist button is refused meanwhile, as during any start.
        with pytest.raises(HomeAssistantError) as error:
            await lab.entity.async_listen()
        assert _key(error) == "assist_busy"
        lab.api.open_gate.set()
        await lab.opened()
        lab.api.mics[0].send(_sound(1))
        await lab.listening()
        lab.entity.async_stop_listening()
        await lab.quiet()

    asyncio.run(run())

    assert answers == [{"ok": True, "action_id": "assist_key", "assist": "listening"}] * 2
    assert shown == ["listening", "listening"]
    # One capture for both taps, and the pipeline heard it.
    assert lab.events == ["open", "stop"] and len(lab.heard) == 1
    assert lab.states == ["listening", "idle"]
    # The start is a task of the entry: it ends when the entry is unloaded.
    assert [task.get_name() for task in lab.entry.tasks][0].endswith("talk key")


def test_unloading_the_entry_ends_a_start_the_microphone_has_not_answered(lab: _Lab) -> None:
    async def run() -> None:
        lab.api.open_gate = asyncio.Event()
        await lab.entity.async_added_to_hass()
        await asyncio.wait_for(async_assist_key(lab.entry), timeout=1)  # type: ignore[arg-type]
        await asyncio.sleep(0)
        assert lab.events == ["open"]
        # What Home Assistant does with the entry's background tasks at unload.
        for task in lab.entry.tasks:
            task.cancel()
        await asyncio.wait(lab.entry.tasks)
        assert not lab.entity.opening and not lab.entity.mic_open

    asyncio.run(run())

    assert lab.events == ["open"] and lab.states == []


def test_a_tap_the_microphone_refuses_brings_the_display_back_to_idle(lab: _Lab) -> None:
    """The refusal comes after the answer: the display is woken and reads the state again."""

    shown: list[str | None] = []

    async def run() -> dict[str, Any]:
        await lab.entity.async_added_to_hass()
        lab.api.starts.append(_refusal(409, "mic_ring_busy"))
        answer = await async_assist_key(lab.entry)  # type: ignore[arg-type]
        assert lab.api.woken == []
        await lab.quiet()
        shown.append(assist_display_state(lab.entry))  # type: ignore[arg-type]
        return answer

    assert asyncio.run(run()) == {"ok": True, "action_id": "assist_key", "assist": "listening"}
    assert shown == ["idle"] and lab.api.woken == ["assist"]
    assert lab.events == ["open"] and lab.states == []


@pytest.mark.parametrize(("stt", "tts"), [(None, "tts.local"), ("stt.local", None), (None, None)])
def test_an_assistant_that_cannot_hear_or_speak_leaves_the_symbol_as_it_was(
    lab: _Lab, stt: str | None, tts: str | None,
) -> None:
    """Home Assistant's default assistant without a speech engine: the tap opened the
    microphone, the run ended at once and the display kept a green dot for good."""

    lab.pipelines[:] = [_pipeline("Home Assistant", stt=stt, tts=tts)]

    async def run() -> None:
        await lab.entity.async_added_to_hass()
        # No `assist` in the state read: the tap opens the Integration tab on the station.
        assert assist_display_state(lab.entry) is None and assist_display_status(lab.entry) == {}  # type: ignore[arg-type]
        with pytest.raises(KeyError):
            await async_execute_dashboard_action(lab.hass, lab.entry, "assist_key")  # type: ignore[arg-type]
        # The next read after the assistant got its engines has the key.
        lab.pipelines[:] = [_pipeline("Home Assistant")]
        assert assist_display_status(lab.entry) == {"assist": "idle"}  # type: ignore[arg-type]

    asyncio.run(run())

    assert lab.events == []


def test_the_talk_key_follows_the_assistant_chosen_for_the_station(lab: _Lab) -> None:
    lab.pipelines[:] = [_pipeline("Home Assistant", stt=None), _pipeline("Voice")]
    lab.registry[f"select.bticino_c300x.{SATELLITE_ID}-pipeline"] = "select.c300x_assistant"

    async def run() -> None:
        await lab.entity.async_added_to_hass()
        seen = []
        for chosen in ("preferred", "Voice", "Home Assistant", "Removed"):
            lab.hass.state_values["select.c300x_assistant"] = chosen
            seen.append(assist_display_status(lab.entry))  # type: ignore[arg-type]
        # A name no assistant has runs the preferred one, as the satellite does.
        assert seen == [{}, {"assist": "idle"}, {}, {}]
        # Without the select the preferred assistant counts.
        lab.hass.state_values["select.c300x_assistant"] = "unavailable"
        assert assist_display_status(lab.entry) == {}  # type: ignore[arg-type]
        lab.pipelines[:] = []
        assert assist_display_status(lab.entry) == {}  # type: ignore[arg-type]

    asyncio.run(run())


def test_a_run_that_ends_without_listening_takes_the_mark_off_the_display(lab: _Lab) -> None:
    """The run of a tap ended with an error before it listened: no state changed, nothing told the display."""

    shown: list[str | None] = []

    async def script(emit: Any, _audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.ERROR, {"code": "stt-provider-missing"}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> dict[str, Any]:
        lab.script = script
        await lab.entity.async_added_to_hass()
        answer = await async_assist_key(lab.entry)  # type: ignore[arg-type]
        await lab.quiet()
        shown.append(assist_display_state(lab.entry))  # type: ignore[arg-type]
        return answer

    assert asyncio.run(run()) == {"ok": True, "action_id": "assist_key", "assist": "listening"}
    # The satellite never left idle; the display was told once to read the state again.
    assert "listening" not in lab.states and shown == ["idle"]
    assert lab.api.woken == ["assist"]


def test_without_a_satellite_the_key_is_no_display_action(lab: _Lab) -> None:
    """A station without Assist answers as before: the name is looked up among its own actions."""

    lab.entry.capabilities.pop("mic_capture")

    async def run() -> None:
        with pytest.raises(KeyError):
            await async_execute_dashboard_action(lab.hass, lab.entry, "assist_key")  # type: ignore[arg-type]

    asyncio.run(run())

    assert lab.events == []


def _state_change(old: str | None, new: str | None) -> SimpleNamespace:
    def state(value: str | None) -> SimpleNamespace | None:
        return None if value is None else SimpleNamespace(state=value)

    return SimpleNamespace(data={"old_state": state(old), "new_state": state(new)})


def test_each_change_of_the_satellites_state_wakes_the_display(
    lab: _Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        await lab.entity.async_added_to_hass()
        (entity_id, changed), = lab.watches
        assert entity_id == lab.entity.entity_id
        for old, new in (("idle", "listening"), ("listening", "processing"), ("processing", "responding"),
                         ("responding", "idle")):
            changed(_state_change(old, new))
        # An attribute alone, and the removal of the entity, change nothing on the display.
        changed(_state_change("idle", "idle"))
        changed(_state_change("idle", None))
        await lab.quiet()
        assert lab.api.woken == ["assist"] * 4
        # A station that does not take the event is not asked again: the home page reads when it is shown.
        lab.api.wake_error = C300XAgentApiConnectionError("no route")
        changed(_state_change("idle", "listening"))
        await lab.quiet()
        assert lab.api.woken == ["assist"] * 5
        # Without the display pages nobody listens.
        monkeypatch.setattr(assist_display, "entry_device_ui_enabled", lambda _entry: False)
        changed(_state_change("listening", "idle"))
        await lab.quiet()
        assert lab.api.woken == ["assist"] * 5
        lab.entity._remove_callback()  # type: ignore[attr-defined]

    asyncio.run(run())

    assert lab.unwatched == [lab.entity.entity_id]


def test_panel_voice_tracks_only_its_own_pipeline(lab: _Lab) -> None:
    from io import BytesIO

    from custom_components.bticino_c300x.panel_voice import PanelVoice

    async def script(emit: Any, audio: Any) -> None:
        emit(_event(PipelineEventType.RUN_START))
        emit(_event(PipelineEventType.STT_START))
        await anext(audio)
        emit(_event(PipelineEventType.STT_END, {"stt_output": {"text": "Wie\nspaet?"}}))
        emit(_event(PipelineEventType.INTENT_START))
        answer = {"response": {"speech": {"plain": {"speech": "12 Uhr"}}}}
        emit(_event(PipelineEventType.INTENT_END, {"intent_output": answer}))
        emit(_event(PipelineEventType.TTS_START))
        emit(_event(PipelineEventType.TTS_END, {"tts_output": {"url": ANSWER_URL}}))
        emit(_event(PipelineEventType.RUN_END))

    async def run() -> None:
        output = BytesIO()
        assert not PanelVoice(lab.entry, output).enabled
        await lab.entity.async_added_to_hass()
        lab.script = script
        lab.api.starts.append(_Mic(_sound(1600, 3200)))
        voice = PanelVoice(lab.entry, output)
        voice.start()
        voice.start()
        await voice.task
        assert lab.events.count("open") == 1
        assert output.getvalue().splitlines() == [
            b"ASSIST 1 0", b"ASSIST 1 20", b"ASSIST 2 0", b"SAID 0 Wie spaet?",
            b"ASSIST 3 0", b"SAID 1 12 Uhr", b"ASSIST 0 0",
        ]
        await lab.quiet()

    asyncio.run(run())


@pytest.mark.parametrize("opening", [True, False])
def test_panel_disconnect_releases_its_microphone(lab: _Lab, opening: bool) -> None:
    from io import BytesIO

    from custom_components.bticino_c300x.panel_voice import PanelVoice

    async def run() -> None:
        await lab.entity.async_added_to_hass()
        lab.script = _listens_until_the_microphone_closes
        if opening:
            lab.api.open_gate = asyncio.Event()
        voice = PanelVoice(lab.entry, BytesIO())
        voice.start()
        await asyncio.sleep(0)
        if not opening:
            await lab.opened()
        await voice.close()
        await lab.quiet()
        assert not lab.entity.opening and not lab.entity.mic_open
        assert lab.entity.state == "idle"
        assert lab.events == (["open"] if opening else ["open", "stop"])
        lab.api.open_gate = None
        await lab.entity.async_listen()
        await voice.close()
        assert lab.entity.mic_open
        lab.entity.async_stop_listening()
        await lab.quiet()

    asyncio.run(run())

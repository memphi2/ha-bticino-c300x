"""A sound for the station survives a request the agent did not answer."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import pytest
from aiohttp import ServerDisconnectedError

from custom_components.bticino_c300x import _api_media
from custom_components.bticino_c300x.api import (
    C300XAgentApi,
    C300XAgentApiConnectionError,
)

ROOT = "/api/v1/announcements"
# Three pieces.
SOUND = bytes(range(256)) * 40
# The request reached the agent and was done, only its answer got lost.
ANSWER_LOST = "answer lost"
# The agent closed the connection before it read the request.
NOT_TAKEN = "not taken"


class _Response:
    charset = "utf-8"

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status = status
        self._raw = json.dumps(body).encode()
        self.content_length = len(self._raw)
        self.content = self

    async def read(self, _size: int = -1) -> bytes:
        return self._raw

    async def iter_chunked(self, _size: int) -> Any:
        yield self._raw

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _Agent:
    """The agent's announcement routes: one file, appended to only at its end.

    `lost` names what happens to a request by its number, counted from 0;
    `timeout` raises a timeout instead of a closed connection.
    """

    def __init__(self, lost: dict[int, str] | None = None, *, timeout: bool = False,
                 mic_busy: bool = False, sound_seconds: float = 60.0) -> None:
        self.lost = lost or {}
        self.timeout = timeout
        self.mic_busy = mic_busy
        self.file: bytes | None = None
        self.playing = False
        # The sounds the speaker played.
        self.played: list[bytes] = []
        self.paths: list[str] = []
        self.sound_seconds = sound_seconds

    def request(self, method: str, url: str, **kwargs: Any) -> _Response:
        path = url.removeprefix("http://agent.local:8080")
        number = len(self.paths)
        self.paths.append(path.removeprefix(ROOT) or "status")
        fate = self.lost.get(number)
        if fate == NOT_TAKEN:
            raise self._no_answer()
        status, body = self._answer(method, path, kwargs.get("json") or {})
        if fate == ANSWER_LOST:
            raise self._no_answer()
        return _Response(status, body)

    def _no_answer(self) -> Exception:
        return TimeoutError() if self.timeout else ServerDisconnectedError()

    def _status(self) -> dict[str, Any]:
        return {"ok": True, "supported": True, "playing": self.playing, "started": self.playing,
                "busy": self.playing, "result": "", "duration_ms": 0}

    def _answer(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if method == "GET" and path == ROOT:
            if self.playing and self.sound_seconds == 0:
                # A sound so short that it is over, and its file removed, at the first look.
                self.playing, self.file = False, None
            return 200, self._status()
        if path == ROOT + "/audio":
            if self.playing:
                return 409, {"ok": False, "error": "announcement_busy"}
            data = base64.b64decode(body["data"])
            if body["offset"] == 0:
                self.file = b""
            if self.file is None or len(self.file) != body["offset"]:
                return 400, {"ok": False, "error": "announcement_invalid_audio"}
            self.file += data
            return 200, self._status()
        assert path == ROOT + "/actions/play"
        if self.playing or self.mic_busy:
            return 409, {"ok": False, "error": "announcement_busy"}
        if not self.file:
            return 400, {"ok": False, "error": "announcement_invalid_audio"}
        self.playing = True
        self.played.append(self.file)
        return 200, {**self._status(), "duration_ms": 1000}


@pytest.fixture(autouse=True)
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses before a request is made up for; none of them is slept."""

    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(_api_media.asyncio, "sleep", sleep)
    return slept


def _play(agent: _Agent) -> dict[str, Any]:
    api = C300XAgentApi(agent, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    return asyncio.run(api.async_play_announcement(SOUND, 60))


@pytest.mark.parametrize("timeout", [False, True])
@pytest.mark.parametrize("fate", [NOT_TAKEN, ANSWER_LOST])
@pytest.mark.parametrize("piece", [0, 1, 2])
def test_a_piece_without_an_answer_sends_the_whole_sound_again(
    piece: int, fate: str, timeout: bool, pauses: list[float],
) -> None:
    """Seen on a station: `Server disconnected` for one piece lost the whole sound."""

    agent = _Agent({piece: fate}, timeout=timeout)

    assert _play(agent)["playing"] is True

    # From the start again: the agent takes a piece only at the end of its file.
    assert agent.paths == ["/audio"] * (piece + 1) + ["/audio"] * 3 + ["/actions/play"]
    assert agent.played == [SOUND]
    assert pauses == [_api_media._ANNOUNCEMENT_RETRY_SECONDS]


def test_a_play_the_agent_never_got_is_sent_again_after_a_look_at_the_status() -> None:
    agent = _Agent({3: NOT_TAKEN})

    assert _play(agent)["playing"] is True

    assert agent.paths == ["/audio"] * 3 + ["/actions/play", "status", "/actions/play"]
    assert agent.played == [SOUND]


def test_a_play_whose_answer_got_lost_is_not_sent_again() -> None:
    agent = _Agent({3: ANSWER_LOST})

    assert _play(agent)["playing"] is True

    assert agent.paths == ["/audio"] * 3 + ["/actions/play", "status"]
    assert agent.played == [SOUND]


def test_a_sound_that_is_already_over_is_not_played_a_second_time() -> None:
    """The agent removed the file after the sound: the second play is refused."""

    agent = _Agent({3: ANSWER_LOST}, sound_seconds=0)

    with pytest.raises(C300XAgentApiConnectionError, match="announcement_invalid_audio"):
        _play(agent)

    assert agent.played == [SOUND]


def test_a_status_without_an_answer_is_read_again_before_any_second_play() -> None:
    agent = _Agent({3: ANSWER_LOST, 4: NOT_TAKEN})

    assert _play(agent)["playing"] is True

    assert agent.paths == ["/audio"] * 3 + ["/actions/play", "status", "status"]
    assert agent.played == [SOUND]


def test_gives_up_with_the_first_error_text_after_the_retries(pauses: list[float]) -> None:
    agent = _Agent(dict.fromkeys(range(20), NOT_TAKEN))

    with pytest.raises(C300XAgentApiConnectionError) as error:
        _play(agent)

    assert str(error.value) == "Server disconnected"
    assert agent.paths == ["/audio"] * (1 + _api_media._ANNOUNCEMENT_RETRIES)
    assert len(pauses) == _api_media._ANNOUNCEMENT_RETRIES and agent.played == []


def test_a_play_that_stays_unknown_raises_its_own_error_and_is_not_repeated() -> None:
    agent = _Agent({3: ANSWER_LOST, 4: NOT_TAKEN, 5: NOT_TAKEN})

    with pytest.raises(C300XAgentApiConnectionError) as error:
        _play(agent)

    assert str(error.value) == "Server disconnected"
    assert agent.paths == ["/audio"] * 3 + ["/actions/play", "status", "status"]
    assert agent.played == [SOUND]


def test_a_refusal_of_the_agent_is_not_tried_again(pauses: list[float]) -> None:
    agent = _Agent(mic_busy=True)

    with pytest.raises(C300XAgentApiConnectionError, match="announcement_busy") as error:
        _play(agent)

    assert error.value.http_status == 409
    assert agent.paths == ["/audio"] * 3 + ["/actions/play"] and pauses == []


def test_a_caller_that_gives_up_during_the_pause_sends_nothing_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = _Agent({1: NOT_TAKEN})

    async def run() -> None:
        resting = asyncio.Event()

        async def sleep(_seconds: float) -> None:
            resting.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(_api_media.asyncio, "sleep", sleep)
        api = C300XAgentApi(agent, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
        task = asyncio.ensure_future(api.async_play_announcement(SOUND, 60))
        waiter = asyncio.ensure_future(resting.wait())
        await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        assert not task.done(), task.exception()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert agent.paths == ["/audio"] * 2 and agent.played == []

"""The station microphone: its sound for an Assist pipeline, and the agent's routes."""

from __future__ import annotations

import asyncio
import json
import struct
from typing import Any

import pytest
from aiohttp import (
    ClientConnectionError,
    ClientOSError,
    ClientTimeout,
    ServerDisconnectedError,
)

from custom_components.bticino_c300x import _api_mic, assist_audio
from custom_components.bticino_c300x._api_mic import (
    C300XMicNoAnswerError,
    MicCapture,
    normalize_mic_status,
)
from custom_components.bticino_c300x.api import (
    C300XAgentApi,
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
    C300XAgentApiUnsupportedError,
)
from custom_components.bticino_c300x.assist_audio import (
    MicConverter,
    MicFormat,
    mic_format,
)

STEREO_8K = "audio/L16;rate=8000;channels=2"


def _stereo(*mic: int, other: int = 999) -> bytes:
    """Frames with the microphone on channel 0 and something else on channel 1."""

    return b"".join(struct.pack("<hh", sample, other) for sample in mic)


def _mono(data: bytes) -> list[int]:
    return list(struct.unpack(f"<{len(data) // 2}h", data))


@pytest.fixture
def plain_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """The stream from its first sample on: what the routes carry, without the silent start."""

    monkeypatch.setattr(assist_audio, "MIC_START_SILENT_SECONDS", 0)
    monkeypatch.setattr(assist_audio, "_MIC_START_RISE_SECONDS", 0)


def test_the_format_comes_from_the_content_type() -> None:
    assert mic_format(STEREO_8K) == MicFormat(8000, 2)
    assert mic_format("audio/l16; channels=1; rate=16000") == MicFormat(16000, 1)
    assert mic_format(STEREO_8K).bytes_per_second == 32000


def test_a_content_type_without_parameters_has_the_defaults() -> None:
    assert mic_format("audio/L16") == MicFormat(8000, 2)
    assert mic_format("audio/L16;channels=1") == MicFormat(8000, 1)


@pytest.mark.parametrize("content_type", [
    None, "", "application/json", "audio/wav;rate=8000",
    "audio/L16;rate=11025", "audio/L16;rate=4000", "audio/L16;rate=0", "audio/L16;rate=x",
    "audio/L16;rate=-8000", "audio/L16;channels=0", "audio/L16;channels=9",
])
def test_a_stream_the_conversion_cannot_take_is_refused(content_type: str | None) -> None:
    with pytest.raises(ValueError):
        mic_format(content_type)


def test_takes_channel_0_and_doubles_the_rate_by_interpolation() -> None:
    converter = MicConverter(MicFormat(8000, 2))

    assert _mono(converter.feed(_stereo(100, 300, -100))) == [100, 100, 200, 300, 100, -100]


def test_interpolates_across_two_pieces() -> None:
    converter = MicConverter(MicFormat(8000, 2))

    first = converter.feed(_stereo(0, 1000))
    second = converter.feed(_stereo(2000))

    assert _mono(first) == [0, 0, 500, 1000]
    assert _mono(second) == [1500, 2000]


@pytest.mark.parametrize("cut", range(1, 12))
def test_a_piece_that_ends_inside_a_sample_loses_nothing(cut: int) -> None:
    sound = _stereo(10, -20, 30000, -30000)
    whole = MicConverter(MicFormat(8000, 2)).feed(sound)
    converter = MicConverter(MicFormat(8000, 2))

    pieces = converter.feed(sound[:cut]) + converter.feed(sound[cut:])

    assert pieces == whole
    assert len(whole) == 4 * 2 * 2


def test_single_bytes_give_the_same_sound() -> None:
    sound = _stereo(1, 2, 3, 4, 5)
    converter = MicConverter(MicFormat(8000, 2))

    pieces = b"".join(converter.feed(bytes([byte])) for byte in sound)

    assert pieces == MicConverter(MicFormat(8000, 2)).feed(sound)
    assert converter.feed(b"") == b""


def test_the_loudest_samples_do_not_overflow() -> None:
    converter = MicConverter(MicFormat(8000, 1))

    assert _mono(converter.feed(struct.pack("<hh", 32767, -32768))) == [32767, 32767, -1, -32768]


def test_sound_at_the_pipeline_rate_only_loses_its_other_channels() -> None:
    converter = MicConverter(MicFormat(16000, 2))

    assert _mono(converter.feed(_stereo(7, 8, 9))) == [7, 8, 9]


def test_the_start_of_a_capture_is_silence_then_the_sound_rises() -> None:
    start = assist_audio.MicStart()
    loud = struct.pack("<2h", 20000, -20000) * 4000  # half a second at 16 kHz

    heard = _mono(start.feed(loud))

    assert len(heard) == 8000
    # 200 ms: where the microphone clicks when the station switches it on.
    assert heard[:3200] == [0] * 3200
    rise = [abs(sample) for sample in heard[3200:3520]]
    assert rise == sorted(rise) and 0 < rise[0] < 200 and 19000 < rise[-1] < 20000
    assert heard[3520:] == [20000, -20000] * 2240
    # Later pieces pass as they are.
    assert start.feed(loud) == loud


@pytest.mark.parametrize("size", [2, 318, 640, 6400, 7000])
def test_the_silent_start_does_not_depend_on_how_the_pieces_are_cut(size: int) -> None:
    loud = struct.pack("<h", -12345) * 8000
    start = assist_audio.MicStart()

    pieces = [start.feed(loud[at:at + size]) for at in range(0, len(loud), size)]

    assert b"".join(pieces) == assist_audio.MicStart().feed(loud)
    assert [len(piece) for piece in pieces] == [len(loud[at:at + size]) for at in range(0, len(loud), size)]
    assert start.feed(b"") == b""


def test_a_click_when_the_microphone_is_switched_on_does_not_reach_the_pipeline() -> None:
    # 150 ms of click at full level, then a quiet room, as the station sends it.
    click, room = _stereo(*([30000, -30000] * 600)), _stereo(*([3] * 4000))
    response = _Response(200, STEREO_8K, [click[:1000], click[1000:] + room[:5], room[5:]])
    api, _session = _api(response)

    async def run() -> list[bytes]:
        return await _all(await api.async_open_mic())

    heard = _mono(b"".join(asyncio.run(run())))

    # As long as it came, so the pipeline's time stays the capture's.
    assert len(heard) == (1200 + 4000) * 2
    assert heard[:3200] == [0] * 3200
    assert max(abs(sample) for sample in heard) == 3
    assert heard[3520:] == [3] * (len(heard) - 3520)


class _Content:
    """The body of an answer: pieces, then its end or a failure."""

    def __init__(self, pieces: list[bytes | BaseException], response: _Response) -> None:
        self._pieces = pieces
        self._response = response

    async def iter_any(self) -> Any:
        for piece in self._pieces:
            await asyncio.sleep(0)
            if self._response.closed:
                raise ClientConnectionError("Connection closed")
            if isinstance(piece, BaseException):
                raise piece
            yield piece

    async def iter_chunked(self, _size: int) -> Any:
        async for piece in self.iter_any():
            yield piece


class _Response:
    def __init__(self, status: int, content_type: str, pieces: list[bytes | BaseException]) -> None:
        self.status = status
        self.headers = {"Content-Type": content_type}
        self.content_length = None
        self.charset = None
        self.closed = False
        self.content = _Content(pieces, self)

    def close(self) -> None:
        self.closed = True


class _Session:
    """An agent whose answers are held open, like aiohttp's awaited request."""

    def __init__(self, *responses: _Response | BaseException) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    async def request(self, method: str, url: str, **kwargs: Any) -> _Response:
        self.requests.append({"method": method, "url": url, **kwargs})
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def _api(*responses: _Response | BaseException) -> tuple[C300XAgentApi, _Session]:
    session = _Session(*responses)
    return C300XAgentApi(session, "http://agent", "key", timeout=4.0), session  # type: ignore[arg-type]


async def _all(capture: MicCapture) -> list[bytes]:
    return [sound async for sound in capture.audio()]


@pytest.mark.usefixtures("plain_start")
def test_the_capture_is_read_as_long_as_it_lasts_with_a_short_read_timeout() -> None:
    response = _Response(200, STEREO_8K, [_stereo(100), _stereo(300)[:3], _stereo(300)[3:]])
    api, session = _api(response)

    async def run() -> list[bytes]:
        capture = await api.async_open_mic()
        assert capture.format == MicFormat(8000, 2)
        return await _all(capture)

    sounds = asyncio.run(run())

    assert _mono(b"".join(sounds)) == [100, 100, 200, 300]
    [request] = session.requests
    assert (request["method"], request["url"]) == ("POST", "http://agent/api/v1/mic/actions/start")
    assert request["headers"] == {"Authorization": "Bearer key"}
    # The start takes no fields.
    assert "json" not in request and "data" not in request
    timeout = request["timeout"]
    assert isinstance(timeout, ClientTimeout)
    assert timeout.total is None
    assert timeout.sock_connect == 4.0
    # The answer's head comes after up to about three seconds, then sound without a pause.
    assert 3 < timeout.sock_read == _api_mic._MIC_READ_SECONDS <= 10
    # The connection is given up once the capture is over.
    assert response.closed


def test_a_start_with_the_listening_tone_says_so_in_its_body() -> None:
    api, session = _api(_Response(200, STEREO_8K, []), _Response(200, STEREO_8K, []))

    async def run() -> None:
        (await api.async_open_mic(cue=True)).close()
        (await api.async_open_mic(cue=False)).close()

    asyncio.run(run())

    with_tone, without = session.requests
    assert with_tone["json"] == {"cue": True} and "data" not in with_tone
    # Without a body there is no tone.
    assert "json" not in without and "data" not in without
    assert with_tone["url"] == without["url"] == "http://agent/api/v1/mic/actions/start"
    assert with_tone["headers"] == {"Authorization": "Bearer key"}


def test_a_refused_start_tells_the_agents_reason_and_closes_the_answer() -> None:
    response = _Response(
        409, "application/json", [json.dumps({"ok": False, "error": "mic_ring_busy"}).encode()],
    )
    api, _session = _api(response)

    with pytest.raises(C300XAgentApiConnectionError) as refused:
        asyncio.run(api.async_open_mic())

    assert refused.value.http_status == 409
    assert refused.value.agent_state == "mic_ring_busy" in _api_mic.MIC_REFUSALS
    assert response.closed


def test_an_agent_without_the_route_is_unsupported() -> None:
    api, _session = _api(_Response(501, "application/json", [b'{"error":"not_implemented"}']))

    with pytest.raises(C300XAgentApiUnsupportedError):
        asyncio.run(api.async_open_mic())


@pytest.mark.parametrize("content_type", ["application/json", "audio/L16;rate=44100;channels=2"])
def test_an_answer_that_is_not_the_known_stream_is_refused(content_type: str) -> None:
    response = _Response(200, content_type, [b"{}"])
    api, _session = _api(response)

    with pytest.raises(C300XAgentApiResponseError):
        asyncio.run(api.async_open_mic())

    assert response.closed


@pytest.mark.parametrize("failure", [TimeoutError(), ClientConnectionError("refused")])
def test_an_agent_that_does_not_answer_the_start_is_a_connection_error(failure: Exception) -> None:
    api, _session = _api(failure)

    with pytest.raises(C300XAgentApiConnectionError) as error:
        asyncio.run(api.async_open_mic())

    assert not isinstance(error.value, C300XMicNoAnswerError)


@pytest.mark.parametrize("failure", [ServerDisconnectedError(), ClientOSError(104, "Connection reset by peer")])
def test_a_connection_the_agent_closes_without_an_answer_is_told_apart(failure: Exception) -> None:
    # The capture gave way to the station before it could answer.
    api, _session = _api(failure)

    with pytest.raises(C300XMicNoAnswerError):
        asyncio.run(api.async_open_mic())


@pytest.mark.usefixtures("plain_start")
@pytest.mark.parametrize("failure", [TimeoutError(), ClientConnectionError("reset")])
def test_a_stream_that_breaks_is_a_connection_error_after_what_came(failure: Exception) -> None:
    response = _Response(200, STEREO_8K, [_stereo(5), failure])
    api, _session = _api(response)
    sounds: list[bytes] = []

    async def run() -> None:
        capture = await api.async_open_mic()
        async for sound in capture.audio():
            sounds.append(sound)

    with pytest.raises(C300XAgentApiConnectionError):
        asyncio.run(run())

    assert _mono(b"".join(sounds)) == [5, 5]
    assert response.closed


@pytest.mark.usefixtures("plain_start")
def test_closing_the_capture_ends_the_stream_without_an_error() -> None:
    response = _Response(200, STEREO_8K, [_stereo(1), _stereo(2), _stereo(3)])
    api, _session = _api(response)

    async def run() -> list[bytes]:
        capture = await api.async_open_mic()
        sounds = []
        async for sound in capture.audio():
            sounds.append(sound)
            capture.close()
        return sounds

    assert _mono(b"".join(asyncio.run(run()))) == [1, 1]
    assert response.closed


def test_more_than_the_longest_capture_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_api_mic, "MIC_MAX_SECONDS", 1)
    monkeypatch.setattr(_api_mic, "_MIC_SPARE_SECONDS", 0)
    second = _stereo(*([1] * 8000))
    response = _Response(200, STEREO_8K, [second, second, second])
    api, _session = _api(response)

    async def run() -> list[bytes]:
        return await _all(await api.async_open_mic())

    assert len(b"".join(asyncio.run(run()))) == 16000 * 2
    assert response.closed


class _JsonSession:
    """An agent that answers every request with the same JSON."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.requests: list[tuple[str, str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        self.requests.append((method, url, kwargs.get("json")))
        return _JsonAnswer(self.text)


class _JsonAnswer:
    status = 200
    content_length = None
    charset = None

    def __init__(self, text: str) -> None:
        self.closed = False
        self.content = _Content([text.encode()], self)  # type: ignore[arg-type]

    async def __aenter__(self) -> _JsonAnswer:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


def test_status_keeps_the_four_fields_and_stop_asks_the_agent() -> None:
    session = _JsonSession(json.dumps({
        "ok": True, "supported": True, "capturing": False, "busy": True, "result": "yielded",
        "rate": 8000, "channels": 2, "max_seconds": 20,
    }))
    api = C300XAgentApi(session, "http://agent", "key")  # type: ignore[arg-type]

    status = asyncio.run(api.async_mic_status())
    stopped = asyncio.run(api.async_stop_mic())

    assert status == {"supported": True, "capturing": False, "busy": True, "last_result": "yielded"}
    # The stop answers like the status.
    assert stopped == status
    assert session.requests == [
        ("GET", "http://agent/api/v1/mic", None),
        ("POST", "http://agent/api/v1/mic/actions/stop", None),
    ]


@pytest.mark.parametrize("answer", [None, [], {}, {"supported": "yes", "busy": 1, "result": 7}])
def test_a_status_without_usable_fields_reads_as_off(answer: Any) -> None:
    assert normalize_mic_status(answer) == {
        "supported": False, "capturing": False, "busy": False, "last_result": "",
    }


@pytest.mark.usefixtures("plain_start")
def test_a_real_connection_streams_refuses_and_closes_like_the_stand_ins() -> None:
    """The same client against a real HTTP server: aiohttp's own stream and close."""

    from aiohttp import ClientSession, web

    served: list[str] = []

    async def start(request: web.Request) -> web.StreamResponse:
        assert request.headers["Authorization"] == "Bearer key"
        assert await request.read() == b""
        if served.count("start") == 2 and "gave way" not in served:
            # The capture gave way before its answer: the connection ends without one.
            served.append("gave way")
            assert request.transport is not None
            request.transport.close()
            return web.Response()
        if served.count("start") >= 2:
            served.append("refused")
            return web.json_response({"ok": False, "error": "mic_device_busy"}, status=409)
        served.append("start")
        response = web.StreamResponse(headers={"Content-Type": STEREO_8K, "Connection": "close"})
        await response.prepare(request)
        try:
            for sample in range(1, 2000):
                await response.write(_stereo(sample))
                await asyncio.sleep(0.01)
        except (ConnectionError, asyncio.CancelledError):
            served.append("client closed")
            raise
        return response

    async def run() -> list[int]:
        app = web.Application()
        app.router.add_post("/api/v1/mic/actions/start", start)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        heard: list[int] = []
        try:
            async with ClientSession() as session:
                api = C300XAgentApi(session, f"http://127.0.0.1:{port}", "key")
                capture = await api.async_open_mic()
                async for sound in capture.audio():
                    heard += _mono(sound)
                    if len(heard) >= 6:
                        # What the satellite does when the pipeline has heard enough.
                        capture.close()
                # A capture closed while its next piece is awaited ends without an error.
                waiting = await api.async_open_mic()
                reader = asyncio.ensure_future(_all(waiting))
                await asyncio.sleep(0.05)
                waiting.close()
                assert await asyncio.wait_for(reader, 2)
                with pytest.raises(C300XMicNoAnswerError):
                    await api.async_open_mic()
                with pytest.raises(C300XAgentApiConnectionError) as refused:
                    await api.async_open_mic()
                assert refused.value.http_status == 409
                assert refused.value.agent_state == "mic_device_busy"
                for _round in range(100):
                    if served.count("client closed") == 2:
                        break
                    await asyncio.sleep(0.01)
        finally:
            await runner.cleanup()
        return heard

    heard = asyncio.run(run())

    assert heard[:6] == [1, 1, 1, 2, 2, 3]
    # Both captures ended on the server because the client closed its connection.
    assert sorted(served) == ["client closed", "client closed", "gave way", "refused", "start", "start"]

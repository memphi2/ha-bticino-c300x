"""The agent's microphone routes: status, the capture as a stream, stop.

Everything Home Assistant assumes about these routes is in this module:

- ``GET /api/v1/mic`` answers ``supported``, ``capturing``, ``busy`` and
  ``result``, how the last capture ended (``yielded`` when the station took
  its sound path back for a ring, a call, a view or a touch tone).
- ``POST /api/v1/mic/actions/start`` answers 200 with the sound itself,
  ``Content-Type: audio/L16;rate=8000;channels=2``, until the capture ends
  after at most 20 seconds; a refusal is a JSON error, 409 while the station
  uses its sound path.
- ``POST /api/v1/mic/actions/stop`` ends the capture.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any, TypedDict

from aiohttp import ClientError, ClientTimeout

from ._api_core import _C300XApiCore, _decode_text
from .api_errors import C300XAgentApiConnectionError, C300XAgentApiResponseError
from .assist_audio import MicConverter, MicFormat, mic_format
from .http_body import read_capped_body

MIC_STATUS_PATH = "/api/v1/mic"
MIC_START_PATH = "/api/v1/mic/actions/start"
MIC_STOP_PATH = "/api/v1/mic/actions/stop"
# The agent ends a capture by itself after this long.
MIC_MAX_SECONDS = 20
# How a capture ended that the station cut off for its own sound.
MIC_RESULT_YIELDED = "yielded"
# The stream has no end time of its own, but the sound comes without a pause:
# an agent that sends nothing for this long is gone. The answer's first line
# comes once the station has switched its microphone on.
_MIC_READ_SECONDS = 5.0
# More than the agent sends in its longest capture is not read.
_MIC_SPARE_SECONDS = 2
_MAX_ERROR_BYTES = 64 * 1024


class MicStatus(TypedDict):
    """What the agent says about its microphone."""

    supported: bool
    capturing: bool
    # Capturing, or still setting the sound path back: no capture can start.
    busy: bool
    last_result: str


def normalize_mic_status(data: Any) -> MicStatus:
    """Keep the four fields of the status; a missing one reads as off or empty."""

    values = data if isinstance(data, dict) else {}
    result = values.get("result")
    return MicStatus(
        supported=values.get("supported") is True,
        capturing=values.get("capturing") is True,
        busy=values.get("busy") is True,
        last_result=result if isinstance(result, str) else "",
    )


class MicCapture:
    """A running capture: the open answer of the start request."""

    def __init__(self, response: Any, source: MicFormat) -> None:
        self._response = response
        self.format = source
        self._closed = False

    def close(self) -> None:
        """Stop reading; the connection is closed, which also ends the capture."""

        if not self._closed:
            self._closed = True
            self._response.close()

    async def audio(self) -> AsyncGenerator[bytes]:
        """The microphone's sound as 16 kHz mono PCM, until the capture ends.

        Ends silently after `close`. Raises C300XAgentApiConnectionError when
        the agent stops sending or the connection breaks.
        """

        converter = MicConverter(self.format)
        left = self.format.bytes_per_second * (MIC_MAX_SECONDS + _MIC_SPARE_SECONDS)
        try:
            async for piece in self._response.content.iter_any():
                left -= len(piece)
                sound = converter.feed(piece)
                if sound:
                    yield sound
                if left <= 0:
                    return
        except TimeoutError as err:
            if not self._closed:
                raise C300XAgentApiConnectionError("the microphone stream stopped") from err
        except ClientError as err:
            if not self._closed:
                raise C300XAgentApiConnectionError(str(err)) from err
        finally:
            self.close()


class _ApiMicMixin(_C300XApiCore):
    """The station microphone for Assist."""

    async def async_mic_status(self) -> MicStatus:
        """Return whether the microphone captures and how the last capture ended."""

        return normalize_mic_status(await self._request_json("GET", MIC_STATUS_PATH))

    async def async_stop_mic(self) -> None:
        """End the running capture; without one nothing happens."""

        await self._request_json("POST", MIC_STOP_PATH, json_data={})

    async def async_open_mic(self) -> MicCapture:
        """Start a capture and return it once the agent has answered.

        A refusal raises C300XAgentApiConnectionError with the HTTP status
        and the agent's error code in ``agent_state``. The caller closes the
        capture it got.
        """

        try:
            response = await self._session.request(
                "POST",
                f"{self._base_url}{MIC_START_PATH}",
                allow_redirects=False,
                headers=self._auth_headers(None),
                json={},
                # No total: the request lasts as long as the capture.
                timeout=ClientTimeout(
                    total=None, sock_connect=self._timeout, sock_read=_MIC_READ_SECONDS,
                ),
            )
        except TimeoutError as err:
            raise C300XAgentApiConnectionError("device-agent request timed out") from err
        except ClientError as err:
            raise C300XAgentApiConnectionError(str(err)) from err
        try:
            if response.status != 200:
                raw = await read_capped_body(
                    response.content, response.content_length, _MAX_ERROR_BYTES,
                )
                self._raise_for_agent_status(
                    response.status, _decode_text(raw or b"", response.charset), MIC_START_PATH,
                )
                raise C300XAgentApiResponseError(
                    f"device agent answered the microphone start with HTTP {response.status}"
                )
            try:
                source = mic_format(response.headers.get("Content-Type"))
            except ValueError as err:
                raise C300XAgentApiResponseError(
                    f"device agent sent an unknown microphone stream: {err}"
                ) from err
        except TimeoutError as err:
            response.close()
            raise C300XAgentApiConnectionError("device-agent request timed out") from err
        except ClientError as err:
            response.close()
            raise C300XAgentApiConnectionError(str(err)) from err
        except BaseException:
            response.close()
            raise
        return MicCapture(response, source)

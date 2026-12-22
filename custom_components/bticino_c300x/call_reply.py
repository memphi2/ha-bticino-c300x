"""Speak one sentence at the outdoor unit of an answered ring call.

Home Assistant's text-to-speech makes the sentence, the talkback sender
(ring_talkback) sends it to the agent in the codec the station runs, and the
agent relays it to the unit. The agent takes talkback only from a host that
plays the call's stream, so a listener plays that stream to nowhere while
the sentence is spoken. Nothing is recorded.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .exceptions import home_assistant_error, service_validation_error
from .media_readiness import media_readiness
from .notify_speech import SpeechUnavailableError, speech_media_id
from .reply_support import async_reply_encodable
from .ring_capture import (
    _async_run_ffmpeg_command,
    _async_wait_rtsp_ready,
    _rtsp_url_from_status,
)
from .ring_talkback import TalkbackNotReadyError, async_play_talkback_when_ready
from .talkback_session import agent_host, async_talkback_codec_is_pcmu

_LOGGER = logging.getLogger(__name__)

# A sentence of the longest message takes about 15 seconds to say.
_SPEECH_TIMEOUT_SECONDS = 20.0
_PLAY_TIMEOUT_SECONDS = 40.0
_MAX_SPEECH_BYTES = 8 * 1024 * 1024
# Silence after the sentence: the unit plays its last word before the call ends.
_TAIL_SECONDS = 1.0


def ensure_reply_media_ready(entry: Any) -> None:
    """Refuse while the station's media setup is blocked or the agent is away."""

    if media_readiness(entry)["status"] not in ("ready", "warning"):
        raise service_validation_error("reply_media_not_ready", entry=entry)


async def async_reply_speech(
    hass: HomeAssistant, entry: Any, message: str, *, engine: str | None, language: str | None,
) -> bytes:
    """The sentence as sound, as the text-to-speech engine returns it."""

    try:
        media_id = speech_media_id(hass, entry, message, engine=engine, language=language)
    except SpeechUnavailableError as err:
        if err.language is not None:
            raise service_validation_error(
                "reply_language_unsupported", {"language": err.language}, entry=entry,
            ) from err
        raise service_validation_error("reply_speech_unavailable", entry=entry) from err
    try:
        # Loaded only when used: text-to-speech is an optional part of Home Assistant.
        from homeassistant.components import tts  # noqa: PLC0415

        async with asyncio.timeout(_SPEECH_TIMEOUT_SECONDS):
            _extension, speech = await tts.async_get_media_source_audio(hass, media_id)
    except Exception as err:  # noqa: BLE001 - whatever the engine raises, nothing was sent
        raise home_assistant_error("reply_speech_unavailable", entry=entry) from err
    if not speech or len(speech) > _MAX_SPEECH_BYTES:
        raise home_assistant_error("reply_speech_unavailable", entry=entry)
    return bytes(speech)


async def async_reply_codec_is_pcmu(entry: Any, status: Mapping[str, Any]) -> bool:
    """The codec the sentence is sent in; an error while Home Assistant cannot encode it."""

    try:
        codec_pcmu = await async_talkback_codec_is_pcmu(entry, status)
    except HomeAssistantError as err:
        raise home_assistant_error("agent_command_failed", entry=entry) from err
    if not await async_reply_encodable(codec_pcmu):
        raise home_assistant_error(
            "reply_codec_unavailable", {"codec": "PCMU" if codec_pcmu else "Speex"}, entry=entry,
        )
    return codec_pcmu


async def async_speak_reply(
    entry: Any, status: Mapping[str, Any], speech: bytes, *, codec_pcmu: bool,
    before_play: Callable[[], Awaitable[None]] | None = None,
) -> float:
    """Play the sentence into the answered call; the seconds of it that were sent."""

    try:
        rtsp_url = _rtsp_url_from_status(entry, status, include_audio=True)
        host = agent_host(entry)
    except HomeAssistantError as err:
        raise home_assistant_error("agent_command_failed", entry=entry) from err
    stop = threading.Event()
    listener = asyncio.create_task(_async_listen(rtsp_url))
    try:
        async with asyncio.timeout(_PLAY_TIMEOUT_SECONDS):
            return await async_play_talkback_when_ready(
                entry, host, speech, stop, codec_pcmu=codec_pcmu, tail_seconds=_TAIL_SECONDS,
                before_play=before_play,
            )
    except ServiceValidationError:
        raise
    except TalkbackNotReadyError as err:
        cause = listener.exception() if listener.done() and not listener.cancelled() else None
        raise home_assistant_error("reply_talkback_not_ready", entry=entry) from (cause or err)
    except (HomeAssistantError, TimeoutError) as err:
        raise home_assistant_error("reply_not_played", entry=entry) from err
    finally:
        stop.set()
        listener.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await listener


async def _async_listen(rtsp_url: str) -> None:
    """Play the call's sound to nowhere until cancelled."""

    await _async_wait_rtsp_ready(rtsp_url)
    seconds = int(_PLAY_TIMEOUT_SECONDS) + 10
    await _async_run_ffmpeg_command(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp",
            "-timeout", "5000000", "-t", str(seconds), "-i", rtsp_url,
            "-map", "0", "-c", "copy", "-f", "null", "-",
        ],
        command_timeout=seconds + 10,
        error_prefix="C300X reply listener failed",
    )

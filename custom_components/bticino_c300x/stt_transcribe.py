"""Write down what is said in a recording with the speech-to-text entity the user chose.

Provider-neutral: the sound goes to a speech-to-text entity of Home Assistant,
never to a service of this integration's own. Nothing is sent while no entity
is chosen.
"""

from __future__ import annotations

import asyncio
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import language as language_util

MAX_TRANSCRIPT = 500
TRANSCRIBE_TIMEOUT = 60
SAMPLE_RATE = 16000
# Two minutes of 16 kHz mono 16-bit sound; a longer recording is cut there.
MAX_PCM_BYTES = 120 * SAMPLE_RATE * 2
_CHUNK_BYTES = 4096


class TranscriptionFailed(Exception):
    """Why no text came back; the cause is a short word for the log, never content."""

    def __init__(self, cause: str) -> None:
        super().__init__(cause)
        self.cause = cause


def transcript_text(value: Any) -> str | None:
    """One line of at most 500 printable characters, or None when nothing is left."""

    if not isinstance(value, str):
        return None
    text = " ".join("".join(char if char.isprintable() else " " for char in value).split())
    if len(text) > MAX_TRANSCRIPT:
        text = text[:MAX_TRANSCRIPT - 1].rstrip() + "…"
    return text or None


def entity_language(hass: Any, supported: list[str]) -> str | None:
    """Home Assistant's language as the entity names it, or None when it cannot hear it."""

    config = getattr(hass, "config", None)
    language = getattr(config, "language", None)
    if not isinstance(language, str) or not language:
        language = "en"
    if language in supported:
        return language
    found = language_util.matches(language, supported, getattr(config, "country", None))
    return found[0] if found else None


def read_capture_pcm(path: Path) -> bytes:
    """The sound of a ring recording: 16 kHz mono 16-bit, as the capture writes it."""

    try:
        with wave.open(str(path), "rb") as wav:
            if (wav.getsampwidth(), wav.getnchannels(), wav.getframerate()) != (2, 1, SAMPLE_RATE):
                raise TranscriptionFailed("audio_format")
            return wav.readframes(min(wav.getnframes(), MAX_PCM_BYTES // 2))
    except (OSError, EOFError, wave.Error) as err:
        # Missing, truncated or not a WAV file.
        raise TranscriptionFailed("audio_unreadable") from err


async def _chunks(pcm: bytes) -> AsyncIterator[bytes]:
    for offset in range(0, len(pcm), _CHUNK_BYTES):
        yield pcm[offset:offset + _CHUNK_BYTES]


async def async_transcribe_pcm(hass: Any, entity_id: str, pcm: bytes) -> str | None:
    """Return what the entity heard in 16 kHz mono 16-bit sound; None when it heard no words.

    Raises TranscriptionFailed when the entity cannot be asked or does not answer in time.
    """

    if not pcm:
        raise TranscriptionFailed("no_audio")
    try:
        # Loaded only when used: speech-to-text is an optional part of Home Assistant.
        from homeassistant.components import stt  # noqa: PLC0415

        entity = stt.async_get_speech_to_text_entity(hass, entity_id)
    except (ImportError, KeyError) as err:
        # Not installed, or not set up in this Home Assistant.
        raise TranscriptionFailed("stt_unavailable") from err
    if entity is None:
        raise TranscriptionFailed("entity_missing")
    language = entity_language(hass, list(entity.supported_languages))
    if language is None:
        raise TranscriptionFailed("language_unsupported")
    metadata = stt.SpeechMetadata(
        language=language, format=stt.AudioFormats.WAV, codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    if not entity.check_metadata(metadata):
        raise TranscriptionFailed("audio_unsupported")
    try:
        async with asyncio.timeout(TRANSCRIBE_TIMEOUT):
            result = await entity.internal_async_process_audio_stream(metadata, _chunks(pcm[:MAX_PCM_BYTES]))
    except TimeoutError as err:
        raise TranscriptionFailed("timeout") from err
    except HomeAssistantError as err:
        raise TranscriptionFailed(f"refused:{type(err).__name__}") from err
    except Exception as err:  # noqa: BLE001 - the entity is somebody else's code
        raise TranscriptionFailed(f"error:{type(err).__name__}") from err
    if getattr(result, "result", None) != stt.SpeechResultState.SUCCESS:
        raise TranscriptionFailed("no_result")
    return transcript_text(getattr(result, "text", None))

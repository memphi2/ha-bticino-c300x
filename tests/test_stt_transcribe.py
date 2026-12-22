"""A recording is transcribed by the speech-to-text entity the user chose, in Home Assistant's language."""

from __future__ import annotations

import asyncio
import wave
from collections.abc import AsyncIterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components import stt
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import stt_transcribe
from custom_components.bticino_c300x.stt_transcribe import (
    MAX_PCM_BYTES,
    TranscriptionFailed,
    async_transcribe_pcm,
    entity_language,
    read_capture_pcm,
    transcript_text,
)

ENTITY = "stt.faster_whisper"


class Whisper(stt.SpeechToTextEntity):
    """Home Assistant's own entity class with a stand-in for the provider."""

    def __init__(self, answer: Any = "Paket für Sie.", **supported: Any) -> None:
        self.answer = answer
        self.heard: list[tuple[stt.SpeechMetadata, bytes, list[int]]] = []
        self._supported = {
            "languages": ["de-DE", "en-US", "it"], "formats": [stt.AudioFormats.WAV],
            "codecs": [stt.AudioCodecs.PCM], "bit_rates": [stt.AudioBitRates.BITRATE_16],
            "sample_rates": [stt.AudioSampleRates.SAMPLERATE_16000],
            "channels": [stt.AudioChannels.CHANNEL_MONO], **supported,
        }
        # The entity is not added to a running Home Assistant.
        self.async_write_ha_state = lambda: None  # type: ignore[method-assign]

    supported_languages = property(lambda self: self._supported["languages"])
    supported_formats = property(lambda self: self._supported["formats"])
    supported_codecs = property(lambda self: self._supported["codecs"])
    supported_bit_rates = property(lambda self: self._supported["bit_rates"])
    supported_sample_rates = property(lambda self: self._supported["sample_rates"])
    supported_channels = property(lambda self: self._supported["channels"])

    async def async_process_audio_stream(
        self, metadata: stt.SpeechMetadata, stream: AsyncIterable[bytes],
    ) -> stt.SpeechResult:
        chunks = [chunk async for chunk in stream]
        self.heard.append((metadata, b"".join(chunks), [len(chunk) for chunk in chunks]))
        answer = self.answer
        if callable(answer):
            answer = await answer()
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, stt.SpeechResult):
            return answer
        return stt.SpeechResult(answer, stt.SpeechResultState.SUCCESS)


def hass_with(entity: Any, *, language: str = "de", country: str | None = "DE") -> SimpleNamespace:
    entities = {ENTITY: entity} if entity is not None else {}
    return SimpleNamespace(
        config=SimpleNamespace(language=language, country=country),
        data={stt.DATA_COMPONENT: SimpleNamespace(get_entity=entities.get)},
    )


def write_wav(path: Path, *, seconds: float = 0.5, rate: int = 16000, channels: int = 1, width: int = 2) -> bytes:
    pcm = b"\x01\x02" * int(seconds * rate) * channels * (width // 2)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return pcm


@pytest.mark.parametrize(("raw", "text"), [
    ("  Paket\nfür  Sie.\t", "Paket für Sie."),
    ("line\x00one\x1b[0m", "line one [0m"),
    ("", None), (" \n ", None), (None, None), (17, None), ({"text": "x"}, None),
    ("x" * 500, "x" * 500),
    ("word " * 200, ("word " * 200)[:499].rstrip() + "…"),
])
def test_a_transcript_is_one_bounded_line(raw: Any, text: str | None) -> None:
    assert transcript_text(raw) == text
    assert text is None or (len(text) <= 500 and transcript_text(text) == text)


@pytest.mark.parametrize(("language", "country", "supported", "expected"), [
    ("de", "DE", ["en-US", "de-DE", "de-CH"], "de-DE"),
    ("de", "CH", ["en-US", "de-DE", "de-CH"], "de-CH"),
    ("de-DE", None, ["de"], "de"),
    ("it", None, ["it"], "it"),
    ("fr", "FR", ["de-DE", "en-US"], None),
    (None, None, ["en-US"], "en-US"),
    ("", None, ["de-DE"], None),
])
def test_home_assistants_language_is_named_as_the_entity_names_it(language, country, supported, expected) -> None:
    hass = SimpleNamespace(config=SimpleNamespace(language=language, country=country))
    assert entity_language(hass, supported) == expected


def test_the_sound_of_a_capture_is_read_as_16_khz_mono_pcm(tmp_path: Path) -> None:
    pcm = write_wav(tmp_path / "latest.raw.wav")
    assert read_capture_pcm(tmp_path / "latest.raw.wav") == pcm

    for name, options in (("rate.wav", {"rate": 8000}), ("stereo.wav", {"channels": 2}), ("wide.wav", {"width": 4})):
        write_wav(tmp_path / name, **options)
        with pytest.raises(TranscriptionFailed) as failed:
            read_capture_pcm(tmp_path / name)
        assert failed.value.cause == "audio_format"
    (tmp_path / "broken.wav").write_bytes(b"RIFF")
    for name in ("broken.wav", "missing.wav"):
        with pytest.raises(TranscriptionFailed) as failed:
            read_capture_pcm(tmp_path / name)
        assert failed.value.cause == "audio_unreadable"


def test_a_long_recording_is_cut_at_two_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stt_transcribe, "MAX_PCM_BYTES", 16000)
    write_wav(tmp_path / "long.wav", seconds=2)
    assert len(read_capture_pcm(tmp_path / "long.wav")) == 16000
    assert MAX_PCM_BYTES == 120 * 16000 * 2

    whisper = Whisper()
    assert asyncio.run(async_transcribe_pcm(hass_with(whisper), ENTITY, b"\x00" * 40000)) == "Paket für Sie."
    assert len(whisper.heard[0][1]) == 16000


def test_the_entity_hears_the_sound_as_a_stream_in_its_own_language_name() -> None:
    whisper = Whisper("  Paket\nfür Sie.  ")
    pcm = bytes(range(256)) * 40

    assert asyncio.run(async_transcribe_pcm(hass_with(whisper), ENTITY, pcm)) == "Paket für Sie."

    metadata, heard, sizes = whisper.heard[0]
    assert metadata == stt.SpeechMetadata(
        language="de-DE", format=stt.AudioFormats.WAV, codec=stt.AudioCodecs.PCM,
        bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO,
    )
    assert heard == pcm
    assert len(sizes) == 3 and max(sizes) == 4096


@pytest.mark.parametrize("answer", ["", "  \n ", None])
def test_a_recording_without_words_has_no_transcript(answer: Any) -> None:
    assert asyncio.run(async_transcribe_pcm(hass_with(Whisper(answer)), ENTITY, b"\x00" * 64)) is None


@pytest.mark.parametrize(("entity", "language", "pcm", "cause"), [
    (None, "de", b"\x00" * 64, "entity_missing"),
    (Whisper(), "fr", b"\x00" * 64, "language_unsupported"),
    (Whisper(), "de", b"", "no_audio"),
    (Whisper(sample_rates=[stt.AudioSampleRates.SAMPLERATE_8000]), "de", b"\x00" * 64, "audio_unsupported"),
    (Whisper(formats=[stt.AudioFormats.OGG]), "de", b"\x00" * 64, "audio_unsupported"),
    (Whisper(HomeAssistantError("quota: secret account")), "de", b"\x00" * 64, "refused:HomeAssistantError"),
    (Whisper(RuntimeError("provider said: secret")), "de", b"\x00" * 64, "error:RuntimeError"),
    (Whisper(stt.SpeechResult(None, stt.SpeechResultState.ERROR)), "de", b"\x00" * 64, "no_result"),
    (Whisper(stt.SpeechResult("half a text", stt.SpeechResultState.ERROR)), "de", b"\x00" * 64, "no_result"),
])
def test_a_failure_names_its_cause_and_never_the_providers_words(entity, language, pcm, cause) -> None:
    with pytest.raises(TranscriptionFailed) as failed:
        asyncio.run(async_transcribe_pcm(hass_with(entity, language=language), ENTITY, pcm))
    assert failed.value.cause == cause and "secret" not in str(failed.value)


def test_speech_to_text_that_is_not_set_up_is_a_named_failure() -> None:
    hass = SimpleNamespace(config=SimpleNamespace(language="de", country=None), data={})
    with pytest.raises(TranscriptionFailed) as failed:
        asyncio.run(async_transcribe_pcm(hass, ENTITY, b"\x00" * 64))
    assert failed.value.cause == "stt_unavailable"


def test_a_slow_entity_is_given_up_after_the_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stt_transcribe, "TRANSCRIBE_TIMEOUT", 0.01)
    cancelled: list[bool] = []

    async def never() -> str:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return "late"

    with pytest.raises(TranscriptionFailed) as failed:
        asyncio.run(async_transcribe_pcm(hass_with(Whisper(never)), ENTITY, b"\x00" * 64))
    assert failed.value.cause == "timeout" and cancelled == [True]

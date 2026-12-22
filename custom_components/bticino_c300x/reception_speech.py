"""One-way Wyoming speech engines only. Never send a visitor to an intent handler."""

import asyncio
import re
from collections.abc import AsyncGenerator
from contextlib import aclosing, suppress
from dataclasses import dataclass
from importlib import import_module
from typing import Any

from .exceptions import home_assistant_error, service_validation_error


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def matches(text: str, phrase: str) -> bool:
    heard, expected = words(text), words(phrase)
    return bool(expected) and any(
        heard[i:i + len(expected)] == expected for i in range(len(heard))
    )


async def _audio(url: str, seconds: int) -> AsyncGenerator[bytes]:
    """Bound both wall time and decoded samples. Keep visitor audio off disk."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp",
        "-timeout", "5000000", "-i", url, "-map", "0:a:0", "-t", str(seconds),
        "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        assert proc.stdout is not None
        deadline = asyncio.get_running_loop().time() + seconds
        for _ in range(seconds * 100):
            try:
                async with asyncio.timeout_at(deadline):
                    chunk = await proc.stdout.readexactly(320)
            except TimeoutError:
                return
            except asyncio.IncompleteReadError:
                if await proc.wait():
                    raise ValueError("No call audio") from None
                return
            yield chunk
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
        await proc.communicate()


@dataclass(frozen=True)
class Speech:
    """Hold the actual entities, not just IDs which can be reassigned."""

    pipeline: Any
    mic: Any
    speaker: Any
    metadata: Any

    def check(self, hass: Any) -> None:
        current = _selected(hass, self.pipeline.id)
        if current.pipeline != self.pipeline or current.mic is not self.mic or current.speaker is not self.speaker:
            raise service_validation_error("reception_unavailable")

    async def prompt(self, text: str) -> bytes:
        options = {"voice": self.pipeline.tts_voice} if self.pipeline.tts_voice else {}
        _, audio = await self.speaker.async_get_tts_audio(
            text, self.pipeline.tts_language or self.pipeline.language, options,
        )
        if not audio or len(audio) > 8 * 1024 * 1024:
            raise ValueError("Invalid prompt")
        return bytes(audio)

    async def listen(self, hass: Any, url: str, seconds: int, phrase: str) -> bool:
        from homeassistant.components import stt

        self.check(hass)
        try:
            async with aclosing(_audio(url, seconds)) as stream, asyncio.timeout(seconds + 15):
                result = await self.mic.async_process_audio_stream(self.metadata, stream)
            if result.result != stt.SpeechResultState.SUCCESS:
                raise ValueError
            return matches(result.text or "", phrase)
        except TimeoutError:
            return False
        except Exception:
            raise home_assistant_error("reception_unavailable") from None


def _selected(hass: Any, pipeline_id: str) -> Speech:
    from homeassistant.components import stt
    from homeassistant.components.assist_pipeline.pipeline import async_get_pipeline
    from homeassistant.components.tts.helper import get_engine_instance

    try:
        pipeline = async_get_pipeline(hass, pipeline_id)
        if not pipeline.stt_engine or not pipeline.tts_engine or pipeline.id != pipeline_id:
            raise ValueError
        mic = stt.async_get_speech_to_text_entity(hass, pipeline.stt_engine)
        speaker = get_engine_instance(hass, pipeline.tts_engine)
        if not all(
            getattr(getattr(entity, "platform", None), "platform_name", None) == "wyoming"
            and getattr(entity, "available", False)
            for entity in (mic, speaker)
        ):
            raise ValueError
        metadata = stt.SpeechMetadata(
            language=pipeline.stt_language or pipeline.language,
            format=stt.AudioFormats.WAV,
            codec=stt.AudioCodecs.PCM,
            bit_rate=stt.AudioBitRates.BITRATE_16,
            sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
            channel=stt.AudioChannels.CHANNEL_MONO,
        )
        if not mic or not mic.check_metadata(metadata):
            raise ValueError
        return Speech(pipeline, mic, speaker, metadata)
    except Exception:
        raise service_validation_error("reception_unavailable") from None


async def prepare(hass: Any, pipeline_id: str, texts: tuple[str, ...]) -> tuple[Speech, dict[str, bytes]]:
    if "assist_pipeline" not in hass.config.components or pipeline_id.startswith("conversation."):
        raise service_validation_error("reception_unavailable")
    try:
        await hass.async_add_executor_job(import_module, "homeassistant.components.assist_pipeline")
        speech = _selected(hass, pipeline_id)
        async with asyncio.timeout(20), asyncio.TaskGroup() as group:
            prompts = {text: group.create_task(speech.prompt(text)) for text in dict.fromkeys(texts)}
        return speech, {text: task.result() for text, task in prompts.items()}
    except Exception:
        raise service_validation_error("reception_unavailable") from None

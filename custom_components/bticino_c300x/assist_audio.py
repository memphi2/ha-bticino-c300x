"""The station microphone's sound in the format of an Assist pipeline.

The agent sends signed 16 bit little endian PCM with the microphone on
channel 0; a pipeline takes 16 kHz mono. Pure functions and two small state
objects, no I/O.
"""

from __future__ import annotations

import sys
from array import array
from dataclasses import dataclass

# What an Assist pipeline takes: signed 16 bit little endian, mono.
PIPELINE_RATE = 16000
MIC_MEDIA_TYPE = "audio/l16"
MIC_DEFAULT_RATE = 8000
MIC_DEFAULT_CHANNELS = 2
_SAMPLE_BYTES = 2
_MAX_CHANNELS = 8
# The microphone clicks when the station switches it on: this much of a
# capture's start is silence for the pipeline, which would take the click for
# speech, and the sound then rises over a moment instead of setting in at once.
MIC_START_SILENT_SECONDS = 0.2
_MIC_START_RISE_SECONDS = 0.02


@dataclass(frozen=True)
class MicFormat:
    """Sample rate and channel count of a microphone stream."""

    rate: int = MIC_DEFAULT_RATE
    channels: int = MIC_DEFAULT_CHANNELS

    @property
    def frame_bytes(self) -> int:
        """Bytes of one sample of every channel."""

        return self.channels * _SAMPLE_BYTES

    @property
    def bytes_per_second(self) -> int:
        return self.rate * self.frame_bytes


def mic_format(content_type: str | None) -> MicFormat:
    """Read the format from a Content-Type such as ``audio/L16;rate=8000;channels=2``.

    A parameter that is left out has its default. Raises ValueError for
    another media type or a value the conversion cannot take.
    """

    media_type, *parameters = (content_type or "").split(";")
    if media_type.strip().lower() != MIC_MEDIA_TYPE:
        raise ValueError(f"not a PCM stream: {media_type.strip() or 'no content type'}")
    values = {"rate": MIC_DEFAULT_RATE, "channels": MIC_DEFAULT_CHANNELS}
    for parameter in parameters:
        name, _, value = parameter.partition("=")
        name = name.strip().lower()
        if name in values:
            text = value.strip()
            if not text.isascii() or not text.isdigit():
                raise ValueError(f"invalid {name}: {text!r}")
            values[name] = int(text)
    found = MicFormat(values["rate"], values["channels"])
    if found.rate <= 0 or PIPELINE_RATE % found.rate or PIPELINE_RATE // found.rate > 2:
        raise ValueError(f"unsupported sample rate: {found.rate}")
    if not 0 < found.channels <= _MAX_CHANNELS:
        raise ValueError(f"unsupported channel count: {found.channels}")
    return found


def _samples(data: bytes) -> array[int]:
    samples = array("h")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def _pcm(samples: array[int]) -> bytes:
    if sys.byteorder != "little":
        samples = array("h", samples)
        samples.byteswap()
    return samples.tobytes()


class MicConverter:
    """Makes 16 kHz mono of a microphone stream that comes in pieces.

    A piece may end inside a sample; the rest is kept for the next piece. At
    8 kHz every sample is preceded by the mean of it and the one before
    (linear interpolation), also across two pieces.
    """

    def __init__(self, source: MicFormat) -> None:
        self._format = source
        self._double = PIPELINE_RATE // source.rate == 2
        self._rest = b""
        self._last: int | None = None

    def feed(self, data: bytes) -> bytes:
        """Take the next piece; returns the converted sound, which may be empty."""

        data = self._rest + data
        usable = len(data) - len(data) % self._format.frame_bytes
        self._rest = data[usable:]
        if not usable:
            return b""
        mono = _samples(data[:usable])[:: self._format.channels]
        if not self._double:
            return _pcm(mono)
        before = array("h", [mono[0] if self._last is None else self._last])
        before.extend(mono[:-1])
        self._last = mono[-1]
        out = array("h", bytes(len(mono) * 2 * _SAMPLE_BYTES))
        out[0::2] = array("h", [(a + b) >> 1 for a, b in zip(before, mono, strict=True)])
        out[1::2] = mono
        return _pcm(out)


class MicStart:
    """Silences the start of a capture's converted sound, where the microphone clicks.

    Takes the 16 kHz mono pieces in order and returns them as long as they
    came: the time of the sound stays what it was.
    """

    def __init__(self) -> None:
        self._silent = int(PIPELINE_RATE * MIC_START_SILENT_SECONDS)
        self._rise = int(PIPELINE_RATE * _MIC_START_RISE_SECONDS)
        self._at = 0

    def feed(self, sound: bytes) -> bytes:
        """Take the next converted piece; returns it with the start silenced."""

        end = self._silent + self._rise
        if self._at >= end or not sound:
            return sound
        samples = _samples(sound)
        count = min(len(samples), end - self._at)
        for index in range(count):
            risen = self._at + index - self._silent + 1
            samples[index] = 0 if risen <= 0 else samples[index] * risen // (self._rise + 1)
        self._at += count
        return _pcm(samples)

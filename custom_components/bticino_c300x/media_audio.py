"""The sound of a stored video message as 16 kHz mono 16-bit PCM, for speech-to-text.

Decoding runs in an executor job, never on the event loop.
"""

from __future__ import annotations

from io import BytesIO
from time import monotonic
from typing import Any, cast

from .stt_transcribe import MAX_PCM_BYTES, SAMPLE_RATE

_DECODE_SECONDS = 30


def message_pcm(content: bytes) -> bytes:
    """Decode the audio track of an answering-machine message; empty when it has none.

    A message longer than two minutes is cut there. Raises ValueError for
    content that is no readable media file and ImportError without PyAV.
    """

    import av  # noqa: PLC0415 - loaded only when a message is transcribed
    from av.audio.resampler import AudioResampler  # noqa: PLC0415

    pcm = bytearray()
    deadline = monotonic() + _DECODE_SECONDS
    try:
        with av.open(BytesIO(content), mode="r") as container:
            stream = next((item for item in container.streams if item.type == "audio"), None)
            if stream is None:
                return b""
            resampler = AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for packet in container.demux(stream):
                if monotonic() > deadline:
                    raise ValueError("audio decoding exceeded its time limit")
                for frame in packet.decode():
                    for resampled in resampler.resample(cast(Any, frame)):
                        pcm += _frame_bytes(resampled)
                if len(pcm) >= MAX_PCM_BYTES:
                    break
            else:
                for resampled in resampler.resample(None):
                    pcm += _frame_bytes(resampled)
    except av.FFmpegError as err:
        raise ValueError("video message audio could not be decoded") from err
    return bytes(pcm[:MAX_PCM_BYTES])


def _frame_bytes(frame: Any) -> bytes:
    """The samples of a packed mono 16-bit frame, without the padding of its buffer."""

    return bytes(frame.planes[0])[:frame.samples * 2]

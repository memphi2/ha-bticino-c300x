"""Home Assistant's copy of the audio codec the station runs.

Ring capture talkback falls back to it when the agent's media status names no
codec. It holds only a codec the station runs now, as the agent reported it:
its answer to a codec switch (the settings, a new installation) or to a codec
read. A switch that waits for its station restart clears it, and so does an
agent restart; the next reading then asks the agent again.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

CODECS = ("speex", "pcmu")


def _event_state(entry: Any) -> Any:
    return getattr(getattr(entry, "runtime_data", None), "event_state", None)


def cached_audio_codec(entry: Any) -> str | None:
    """The codec the station runs, as last reported; None when not known."""

    codec = getattr(_event_state(entry), "audio_codec", None)
    return codec if codec in CODECS else None


def remember_audio_codec(entry: Any, codec: str | None) -> None:
    """Keep a codec the agent reported as running; anything else forgets it."""

    event_state = _event_state(entry)
    if event_state is not None:
        event_state.audio_codec = codec if codec in CODECS else None


def note_audio_codec_status(entry: Any, status: Any) -> None:
    """Keep the running codec of an agent's codec answer, or forget it while a switch waits."""

    if not isinstance(status, Mapping):
        return
    running = status.get("running_state", status.get("state"))
    remember_audio_codec(entry, None if status.get("reboot_required") is True else running)


def forget_audio_codec(entry: Any) -> None:
    """A restarted agent may run another codec: the next reading asks it."""

    remember_audio_codec(entry, None)

"""What a talker of Home Assistant needs of the station besides the call itself.

The talkback sender (ring_talkback) sends encoded sound to the agent, which
relays it to the outdoor unit as it is: the sound must be in the codec the
station runs. A ring capture holds the call's sound open with it and plays
an announcement; a reply to a call speaks one sentence.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from .audio_codec_cache import cached_audio_codec, remember_audio_codec
from .const import CONF_AGENT_HOST
from .entry_config import entry_config_value
from .error_text import compact_error_text
from .value_parsing import optional_mapping


def agent_host(entry: Any) -> str:
    """The host the talkback sound is sent to."""

    host = str(entry_config_value(entry, CONF_AGENT_HOST, "") or "").strip()
    if not host:
        raise HomeAssistantError("C300X agent host is not configured")
    return host


def _normalized_audio_codec(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    codec = value.strip().lower()
    if codec in {"pcmu", "speex"}:
        return codec
    if codec.startswith("pcmu/"):
        return "pcmu"
    if codec.startswith("speex/"):
        return "speex"
    return None


def _status_talkback_codec(status: Mapping[str, Any]) -> str | None:
    bridge = optional_mapping(status.get("bridge"))
    for value in (
        bridge.get("device_audio_codec"),
        status.get("device_audio_codec"),
        bridge.get("running_audio_codec"),
        status.get("running_audio_codec"),
        bridge.get("talkback_codec"),
        status.get("talkback_codec"),
    ):
        codec = _normalized_audio_codec(value)
        if codec is not None:
            return codec
    return None


def known_talkback_codec(entry: Any, status: Mapping[str, Any]) -> str | None:
    """The codec the station runs as the status or Home Assistant's copy names it, else None."""

    return _status_talkback_codec(status) or cached_audio_codec(entry)


async def async_talkback_codec_is_pcmu(
    entry: Any,
    status: Mapping[str, Any],
) -> bool:
    """Whether the station runs PCMU; Speex otherwise. Unknown is an error, never a guess."""

    codec = known_talkback_codec(entry, status)
    if codec is None:
        api = getattr(getattr(entry, "runtime_data", None), "api", None)
        status_fn = getattr(api, "async_audio_codec_status", None)
        if not callable(status_fn):
            raise HomeAssistantError("C300X talkback codec is unknown")
        try:
            refreshed = await status_fn()
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(
                f"C300X talkback codec is unknown: {compact_error_text(err)}"
            ) from err
        if isinstance(refreshed, Mapping):
            codec = _normalized_audio_codec(
                refreshed.get("running_state")
            )
    if codec is None:
        raise HomeAssistantError("C300X talkback codec is unknown")
    remember_audio_codec(entry, codec)
    return codec == "pcmu"

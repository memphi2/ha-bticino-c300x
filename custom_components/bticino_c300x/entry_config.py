"""Config-entry option helpers for BTicino C300X."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .const import (
    CONF_AI_INSTRUCTIONS,
    CONF_AI_TASK_ENTITY,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_STT_ENTITY,
    CONF_VIDEO_ENABLED,
    SPEECH_OPTION_KEYS,
)

NON_BLANK_DATA_FALLBACK_KEYS = {
    "agent_host",
    "agent_token",
    "webhook_id",
    "shared_secret",
    "event_webhook_id",
    "event_webhook_token",
}


def entry_config_value(entry: Any, key: str, default: Any = None) -> Any:
    """Return an option override when present, otherwise setup data."""

    data = getattr(entry, "data", {})
    options = getattr(entry, "options", {})
    if isinstance(options, Mapping) and key in options:
        value = options[key]
        if value in (None, ""):
            if key in NON_BLANK_DATA_FALLBACK_KEYS and isinstance(data, Mapping):
                data_value = data.get(key)
                if data_value not in (None, ""):
                    return data_value
            return default
        if isinstance(value, str) and not value.strip():
            if key in NON_BLANK_DATA_FALLBACK_KEYS and isinstance(data, Mapping):
                data_value = data.get(key)
                if isinstance(data_value, str) and data_value.strip():
                    return data_value
                if data_value not in (None, ""):
                    return data_value
            return default
        return value

    return data.get(key, default) if isinstance(data, Mapping) else default


def entry_video_enabled(entry: Any) -> bool:
    """Return the effective HA video setting for this entry."""

    return bool(entry_config_value(entry, CONF_VIDEO_ENABLED, False))


def entry_create_homeassistant_user(entry: Any) -> bool:
    """Whether the entry manages the station's access for Home Assistant.

    Only a stored True does: an entry that never chose leaves the station's
    users and routes alone, and its form shows the same.
    """

    return entry_config_value(entry, CONF_CREATE_HOMEASSISTANT_USER) is True


def normalized_update_options(data: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    """Return options that cannot hide required setup data with blank values."""

    updated = dict(options)
    for key in NON_BLANK_DATA_FALLBACK_KEYS:
        if key not in updated:
            continue
        value = updated[key]
        data_value = data.get(key)
        if value in (None, "") and data_value not in (None, "") or (
            isinstance(value, str)
            and not value.strip()
            and (
                (isinstance(data_value, str) and data_value.strip())
                or data_value not in (None, "")
            )
        ):
            updated.pop(key)
    return updated


def speech_settings(entry: Any) -> tuple[str | None, str | None]:
    """Return the engine and language chosen for speech; None where nothing is chosen."""

    options = getattr(entry, "options", {})
    values = [options.get(key) if isinstance(options, Mapping) else None for key in SPEECH_OPTION_KEYS]
    engine, language = (value if isinstance(value, str) and value else None for value in values)
    return engine, language



def ai_settings(entry: Any) -> tuple[str | None, str | None]:
    """Return the AI Task entity and the instructions; None where nothing is chosen."""

    return _text_option(entry, CONF_AI_TASK_ENTITY), _text_option(entry, CONF_AI_INSTRUCTIONS)


def _text_option(entry: Any, key: str) -> str | None:
    options = getattr(entry, "options", {})
    value = options.get(key) if isinstance(options, Mapping) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def visitor_ai_configured(entry: Any) -> bool:
    """Whether visitor images are described: an AI Task entity is chosen."""

    return ai_settings(entry)[0] is not None


def stt_entity(entry: Any) -> str | None:
    """The speech-to-text entity that transcribes recordings; None while none is chosen."""

    return _text_option(entry, CONF_STT_ENTITY)


def stt_configured(entry: Any) -> bool:
    """Whether ring recordings and answering-machine messages are transcribed."""

    return stt_entity(entry) is not None

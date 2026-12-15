"""Shared service field names and validators for BTicino C300X services."""

from __future__ import annotations

from typing import Any

from .api import C300XAgentApiResponseError, normalize_text_memo_text
from .const import MAX_HOME_CALL_DURATION_SECONDS
from .schema_compat import vol
from .validation_patterns import ACTIVATION_ID_RE, STAIR_LIGHT_ADDRESS_RE

ATTR_ACTION_ID = "action_id"
ATTR_AUDIO = "audio"
ATTR_CALL_ID = "call_id"
ATTR_CODE = "code"
ATTR_COMMAND = "command"
ATTR_FORCE = "force"
ATTR_DURATION_SECONDS = "duration_seconds"
ATTR_MEDIA_PLAYER_ENTITY_ID = "media_player_entity_id"
ATTR_OUTPUT_PATH = "output_path"
ATTR_INCLUDE_AUDIO = "include_audio"
ATTR_WAV_OUTPUT_DIR = "wav_output_dir"
ATTR_ANNOUNCEMENT_PATH = "announcement_path"
ATTR_CAPTURE_MODE = "capture_mode"
ATTR_CAPTURE_PATH = "capture_path"
ATTR_EXPECTED_PHRASE = "expected_phrase"
ATTR_DECISION_PATH = "decision_path"
ATTR_UNLOCK_ON_MATCH = "unlock_on_match"
ATTR_READ = "read"
ATTR_TEXT = "text"
ATTR_MESSAGE = "message"
ATTR_TTS_ENGINE = "tts_engine"
ATTR_LANGUAGE = "language"
MAX_REPLY_MESSAGE = 200


def boolean_service_value(value: Any) -> bool:
    """Validate service booleans without relying on HA-private helper names."""

    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on", "enable", "enabled"}:
            return True
        if lowered in {"0", "false", "no", "off", "disable", "disabled"}:
            return False
    raise vol.Invalid("expected boolean")


def stair_light_address(value: str) -> str:
    """Validate service-level OpenWebNet stair-light address input."""

    address = _service_string(value).strip()
    if not STAIR_LIGHT_ADDRESS_RE.fullmatch(address):
        raise vol.Invalid("invalid staircase light address")
    return address


def activation_id(value: str) -> str:
    """Validate service-level C300X activation id input."""

    value = _service_string(value).strip()
    if not ACTIVATION_ID_RE.fullmatch(value):
        raise vol.Invalid("invalid activation id")
    return value


def home_call_duration_seconds(value: Any) -> int:
    """Validate optional home-call duration."""

    try:
        duration_seconds = int(value)
    except (TypeError, ValueError) as err:
        raise vol.Invalid("invalid duration seconds") from err
    if duration_seconds < 0 or duration_seconds > MAX_HOME_CALL_DURATION_SECONDS:
        raise vol.Invalid("invalid duration seconds")
    return duration_seconds


def capture_duration_seconds(value: Any) -> int:
    """Validate service-level capture duration."""

    try:
        duration_seconds = int(value)
    except (TypeError, ValueError) as err:
        raise vol.Invalid("invalid duration seconds") from err
    if duration_seconds < 1 or duration_seconds > 15:
        raise vol.Invalid("invalid duration seconds")
    return duration_seconds


def text_memo_text(value: Any) -> str:
    """Validate service-level text memo content."""

    try:
        return normalize_text_memo_text(value)
    except C300XAgentApiResponseError as err:
        raise vol.Invalid(str(err)) from err


def reply_message(value: Any) -> str:
    """One sentence to say to a visitor: a line of 1 to 200 printable characters."""

    if not isinstance(value, str):
        raise vol.Invalid("the message is not text")
    message = " ".join("".join(char if char.isprintable() else " " for char in value).split())
    if not message or len(message) > MAX_REPLY_MESSAGE:
        raise vol.Invalid(f"the message needs 1 to {MAX_REPLY_MESSAGE} characters")
    return message


def _service_string(value: Any) -> str:
    if value is None:
        raise vol.Invalid("string value is None")
    return str(value)

"""Audio level option validation helpers for C300X config flows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .const import (
    AUDIO_FINE_GAIN_DB_MAX,
    AUDIO_FINE_GAIN_DB_MIN,
    DOOR_AUDIO_LEVELS_DB,
    HUM_FILTERS,
)
from .schema_compat import vol


def _whole_db(value: Any) -> int:
    if isinstance(value, bool):
        raise vol.Invalid("invalid audio level")
    try:
        number = float(value)
    except (TypeError, ValueError) as err:
        raise vol.Invalid("invalid audio level") from err
    # NaN and infinities fail is_integer(); 6.0 from a slider counts as 6.
    if not number.is_integer():
        raise vol.Invalid("invalid audio level")
    return int(number)


def valid_door_audio_level_db(value: Any) -> int:
    """Validate the door level: stock (0), +3, +6, +9 or +12 dB."""

    level = _whole_db(value)
    if level not in DOOR_AUDIO_LEVELS_DB:
        raise vol.Invalid("invalid audio level")
    return level


def valid_audio_fine_gain_db(value: Any) -> int:
    """Validate the fine adjustment: whole dB from -10 to +10."""

    gain = _whole_db(value)
    if not AUDIO_FINE_GAIN_DB_MIN <= gain <= AUDIO_FINE_GAIN_DB_MAX:
        raise vol.Invalid("invalid audio level")
    return gain


def door_audio_level_db_or_default(value: Any, default: int) -> int:
    """Return a valid door level for persisted options."""

    try:
        return valid_door_audio_level_db(value)
    except vol.Invalid:
        return default


def audio_fine_gain_db_or_default(value: Any, default: int) -> int:
    """Return a valid fine adjustment for persisted options."""

    try:
        return valid_audio_fine_gain_db(value)
    except vol.Invalid:
        return default


def hum_filter_or_default(value: Any, default: str) -> str:
    """Return a known hum filter: off, mild, strong or learned."""

    return value if isinstance(value, str) and value in HUM_FILTERS else default


def hum_notch(value: Any) -> dict[str, int] | None:
    """Return the notches of a hum profile or of the agent's report, None without hum.

    The spacing of the hum lines in mHz and the highest line in Hz.
    """

    if not isinstance(value, Mapping):
        return None
    step, top = value.get("step_mhz"), value.get("top_hz")
    if type(step) is not int or type(top) is not int or step <= 0 or top <= 0:
        return None
    return {"step_mhz": step, "top_hz": top}

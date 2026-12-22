"""OpenWebNet activation address helpers."""

from __future__ import annotations

from typing import Any

from .const import (
    DEFAULT_STAIR_LIGHT_N,
    DEFAULT_STAIR_LIGHT_P,
    DEVICE_ACTIVATION_MODE_MANUAL,
)
from .schema_compat import vol


def normalize_stair_light_part(value: Any, *, default: str) -> str:
    """Return a two-digit P/N value used by the firmware UI."""

    raw = str(default if value in (None, "") else value).strip()
    # isdigit() also accepts a superscript two or an Arabic-Indic digit, which
    # int() cannot read; only the ASCII digits are an address part.
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 2:
        raise vol.Invalid("invalid staircase light address part")
    return f"{int(raw):02d}"


def stair_light_part_or_default(value: Any, *, default: str) -> str:
    """The stored part, or the default where it is no valid part (a form default)."""

    try:
        return normalize_stair_light_part(value, default=default)
    except vol.Invalid:
        return normalize_stair_light_part(default, default=default)


def stair_light_where_from_parts(p_value: Any, n_value: Any) -> str:
    """Return the OpenWebNet where segment for firmware P/N values."""

    p_part = normalize_stair_light_part(p_value, default=DEFAULT_STAIR_LIGHT_P)
    n_part = normalize_stair_light_part(n_value, default=DEFAULT_STAIR_LIGHT_N)
    return f"{int(p_part)}{int(n_part)}"


def stair_light_where_from_entry_values(
    p_value: Any,
    n_value: Any,
) -> str:
    """Return the configured OpenWebNet where segment from firmware P/N values."""

    return stair_light_where_from_parts(p_value, n_value)


def user_stair_light_where(mode: Any, p_value: Any, n_value: Any) -> str | None:
    """The stair light's address the user set (manual mode), else None.

    Without one the agent uses its own: its configured default, else the
    station's own address from conf.xml.
    """

    if str(mode or "").strip() != DEVICE_ACTIVATION_MODE_MANUAL:
        return None
    return stair_light_where_from_parts(p_value, n_value)

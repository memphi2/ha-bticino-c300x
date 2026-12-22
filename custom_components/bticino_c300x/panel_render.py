"""Attribute and time texts that a tile shows next to or instead of its state."""

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from homeassistant.core import State
from homeassistant.util import dt

from .panel_controls import playback_position, position_stamp
from .panel_details import clock_text, number, timer_times
from .panel_language import LabelLookup
from .panel_status import local_time

WEATHER_UNITS = {
    "temperature": "temperature_unit",
    "apparent_temperature": "temperature_unit",
    "dew_point": "temperature_unit",
    "pressure": "pressure_unit",
    "visibility": "visibility_unit",
    "wind_speed": "wind_speed_unit",
    "wind_gust_speed": "wind_speed_unit",
    "humidity": "%",
    "cloud_coverage": "%",
    "uv_index": "",
    "wind_bearing": "°",
}
FORECAST_FIELDS = ("forecast_summary", "extrema", "precipitation")
# Only display attributes. Never expose arbitrary URLs, access tokens or PINs.
DOMAIN_FIELDS = {
    **dict.fromkeys(FORECAST_FIELDS, "weather"),
    **dict.fromkeys(
        (k for k in WEATHER_UNITS if k not in ("temperature", "humidity")), "weather"
    ),
    "minimum": "counter",
    "maximum": "counter",
    "initial": "counter",
    "step": "counter",
    "finishes_at": "timer",
    "next_event": "schedule",
    "current_activity": "remote",
    "away_mode": "water_heater",
    "fan_speed": "vacuum",
    "media_album_name": "media_player",
    "media_track": "media_player",
    "media_duration": "media_player",
    "media_position": "media_player",
    "source": "media_player",
    "sound_mode": "media_player",
    "is_volume_muted": "media_player",
    "shuffle": "media_player",
    "repeat": "media_player",
    "color_temp_kelvin": "light",
    "effect": "light",
    "oscillating": "fan",
    "direction": "fan",
    "mode": "humidifier",
    "swing_mode": "climate",
    "swing_horizontal_mode": "climate",
    "installed_version": "update",
    "latest_version": "update",
}


def weather_reading(state: State, key: str, rounded: bool) -> str | None:
    value = state.attributes.get(key)
    if key == "wind_bearing" and isinstance(value, str):
        return value if value.isalpha() and len(value) <= 3 else None
    if not number(value):
        return None
    unit = WEATHER_UNITS[key]
    if rounded and unit == "temperature_unit":
        value = math.floor(value + 0.5)
    if unit.endswith("_unit"):
        unit = state.attributes.get(unit) or ""
    return f"{value:g} {unit}".strip()


type Style = Mapping[str, Any] | None


def time_text(value: datetime, mode: str) -> str:
    if mode == "relative":
        minutes = max(0, int((dt.utcnow() - value).total_seconds() // 60))
        return (
            f"{minutes} min"
            if minutes < 60
            else f"{minutes // 60} h {minutes % 60} min"
        )
    return dt.as_local(value).strftime(
        {"date": "%Y-%m-%d", "time": "%H:%M", "datetime": "%Y-%m-%d %H:%M"}[mode]
    )


def attribute(state: State, key: str, de: bool, lookup: LabelLookup | None) -> object:
    if key in DOMAIN_FIELDS and DOMAIN_FIELDS[key] != state.domain:
        return None
    part = state.attributes.get(key)
    if key == "remaining" and state.domain == "timer":
        return clock_text(timer_times(state)[1])
    if key in ("next_event", "finishes_at"):
        return local_time(part)
    if type(part) is bool or (key == "away_mode" and part in ("on", "off")):
        enabled = part is True or part == "on"
        if key == "is_volume_muted":
            return (
                ("Stumm" if de else "Muted")
                if enabled
                else ("Ton an" if de else "Sound on")
            )
        return ("Ein" if de else "On") if enabled else ("Aus" if de else "Off")
    if key in ("media_duration", "media_position"):
        if not number(part) or not 0 <= part <= 999999:
            return None
        if key == "media_position":
            duration = state.attributes.get("media_duration")
            end = (
                duration if number(duration) and part <= duration <= 999999 else 999999
            )
            # A playing track's position advances from when HA last reported it.
            part = playback_position(part, end, position_stamp(state))
        minutes, seconds = divmod(int(part), 60)
        return (
            f"{minutes // 60}:{minutes % 60:02}:{seconds:02}"
            if minutes >= 60
            else f"{minutes}:{seconds:02}"
        )
    if key == "volume_level" and number(part) and 0 <= part <= 1:
        return f"{round(part * 100)}%"
    if key == "color_temp_kelvin" and number(part) and 0 < part < 100000:
        return f"{round(part)} K"
    if key in (
        "repeat",
        "direction",
        "swing_mode",
        "swing_horizontal_mode",
        "hvac_action",
        "preset_mode",
        "operation_mode",
        "fan_mode",
        "mode",
    ) and isinstance(part, str):
        if lookup and (label := lookup(part, key)):
            return label
        if key == "repeat":
            return (
                {"off": "Aus", "one": "Ein Titel", "all": "Alle"}.get(part, part)
                if de
                else part.capitalize()
            )
        if key == "direction" and de:
            return {"forward": "Vorwärts", "reverse": "Rückwärts"}.get(part, part)
    return part

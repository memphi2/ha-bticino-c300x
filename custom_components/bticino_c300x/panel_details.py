"""Presentation and bounded adjustments for the local panel."""

import math
from typing import TypeGuard

from homeassistant.core import State
from homeassistant.util import dt

from .panel_status import ACTIVITY, binary_status, local_time, secondary

WEATHER = "smart_home_weather"
ICONS = {
    "house": "home home-outline home-variant home-variant-outline",
    "fan": "fan fan-off fan-auto",
    "lock": "lock lock-open lock-outline",
    "lamp": "ceiling-light pendant-light ceiling-light-outline chandelier lamp lightbulb-group",
    "bulb": "lightbulb lightbulb-outline lightbulb-on lightbulb-on-outline",
    "shades": "blinds blinds-horizontal roller-shade window-shutter window-shutter-open blinds-open",
    "temp": "thermometer thermometer-lines thermostat radiator",
    "garage": "garage garage-open garage-variant",
    "leaf": "leaf flower tree outdoor-lamp sprout",
    "music": "music music-note speaker cast audio-video",
    "bolt": "flash flash-outline lightning-bolt transmission-tower",
    "shield": "shield shield-check shield-check-outline shield-home security",
    "bed": "bed bed-outline bed-king",
    "bath": "bathtub shower shower-head bathtub-outline",
    "pot": "pot pot-outline chef-hat stove",
    "sofa": "sofa sofa-outline seat",
    "drop": "water water-percent water-outline",
    "window": "window-open window-closed window-open-variant window-closed-variant",
    "door": "door door-open door-closed",
    "battery": "battery battery-outline battery-charging",
    "plug": "power-plug power-socket-eu power-socket",
    "chart": "chart-line chart-bar gauge",
    "wifi": "wifi wifi-strength-1 wifi-strength-2 wifi-strength-3 wifi-strength-4",
    "chip": "chip cpu-64-bit cpu-32-bit",
    "memory": "memory harddisk sd micro-sd",
    "link": "lan lan-connect connection link",
    "bell": "bell bell-ring doorbell doorbell-video",
    "sun": "weather-sunny white-balance-sunny solar-power brightness-6 brightness-7",
    "clock": "clock clock-outline timer timer-outline",
    "camera": "camera cctv video webcam",
    "warning": "alert alert-outline alert-circle",
    "sound": "volume-low volume-medium volume-high volume-off",
    "tag": "tag tag-outline nfc",
    "phone": "phone phone-in-talk",
    "hangup": "phone-hangup",
}
SYMBOLS = {s: name for name, items in ICONS.items() for s in items.split()}
DEFAULTS = {
    "alert": "warning",
    "configurator": "sliders",
    "plant": "leaf",
    "remember_the_milk": "checklist",
    "tag": "tag",
    "ai_task": "star",
    "air_quality": "air",
    "assist_satellite": "assist",
    "automation": "bolt",
    "conversation": "chat",
    "date": "calendar",
    "datetime": "calendar",
    "device_tracker": "pin",
    "event": "bell",
    "geo_location": "pin",
    "group": "house",
    "humidifier": "drop",
    "image": "image",
    "image_processing": "image",
    "infrared": "remote",
    "input_datetime": "clock",
    "input_text": "text",
    "lawn_mower": "leaf",
    "notify": "bell",
    "persistent_notification": "bell",
    "proximity": "pin",
    "radio_frequency": "remote",
    "remote": "remote",
    "schedule": "calendar",
    "siren": "bell",
    "stt": "chat",
    "sun": "sun",
    "text": "text",
    "time": "clock",
    "tts": "music",
    "update": "update",
    "valve": "valve",
    "wake_word": "chat",
    "zone": "pin",
    "sensor": "chart",
    "camera": "camera",
    "calendar": "calendar",
    "weather": "temp",
    "timer": "clock",
    "timer_list": "clock",
    "person": "person",
    "vacuum": "vacuum",
    "counter": "chart",
    "todo": "checklist",
    "light": "lamp",
    "lock": "lock",
    "fan": "fan",
    "scene": "star",
    "script": "bolt",
    "button": "bolt",
    "input_button": "bolt",
    "number": "sliders",
    "input_number": "sliders",
    "select": "sliders",
    "input_select": "sliders",
    "cover": "shades",
    "climate": "temp",
    "water_heater": "drop",
    "media_player": "music",
    "alarm_control_panel": "shield",
    "switch": "plug",
    "input_boolean": "plug",
    "binary_sensor": "toggle",
}


# Class names are scoped to a domain. A light sensor is not a lamp.
def _class_icons(groups):
    return {kind: icon for icon, kinds in groups.items() for kind in kinds.split()}


BINARY_ICONS = _class_icons(
    {
        "battery": "battery battery_charging",
        "warning": "carbon_monoxide gas glass_break problem smoke tamper",
        "temp": "cold heat",
        "link": "connectivity",
        "door": "door opening",
        "garage": "garage_door",
        "sun": "light",
        "lock": "lock",
        "drop": "moisture",
        "person": "motion occupancy presence",
        "activity": "moving running vibration",
        "plug": "plug",
        "bolt": "power",
        "shield": "safety",
        "sound": "sound",
        "update": "update",
        "window": "window",
    }
)
SENSOR_ICONS = _class_icons(
    {
        "calendar": "date",
        "sliders": "enum",
        "clock": "timestamp uptime duration",
        "bolt": "apparent_power current energy energy_distance power_factor power reactive_energy reactive_power voltage",
        "air": "aqi carbon_monoxide carbon_dioxide gas nitrogen_dioxide nitrogen_monoxide nitrous_oxide ozone pm1 pm10 pm25 pm4 radon sulphur_dioxide volatile_organic_compounds volatile_organic_compounds_parts wind_speed wind_direction",
        "drop": "absolute_humidity humidity moisture ph volume volume_storage volume_flow_rate water",
        "chart": "area atmospheric_pressure blood_glucose_concentration conductivity distance monetary pressure weight",
        "activity": "data_rate frequency speed",
        "memory": "data_size",
        "battery": "battery energy_storage",
        "sun": "illuminance irradiance",
        "rain": "precipitation precipitation_intensity",
        "signal": "signal_strength",
        "sound": "sound_pressure",
        "temp": "temperature temperature_delta",
    }
)


# One condition table for the weather tile, the header and the forecast.
WEATHER_SYMBOLS = {
    "sunny": "sun",
    "clear-night": "moon",
    "partlycloudy": "partly",
    "cloudy": "cloud",
    "fog": "cloud",
    "rainy": "rain",
    "pouring": "rain",
    "lightning": "bolt",
    "lightning-rainy": "bolt",
    "snowy": "snow",
    "snowy-rainy": "snow",
    "hail": "snow",
    "windy": "fan",
    "windy-variant": "fan",
    "exceptional": "warning",
}


def weather_symbol(condition: str) -> str:
    return WEATHER_SYMBOLS.get(condition, DEFAULTS["weather"])


THERMOSTATS = ("climate", "water_heater")


def feature_mask(value: object) -> int:
    """Normalize HA IntFlag instances before rendering or dispatching actions."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return int(value)
    return 0


def number(value: object) -> TypeGuard[float | int]:
    return (type(value) is float or type(value) is int) and math.isfinite(value)


def header(state):
    clock = dt.now().strftime("%H:%M")
    icon = unit = value = "-"
    if state and state.state not in ("unknown", "unavailable"):
        a = state.attributes
        if state.domain == "weather":
            raw = a.get("temperature")
            unit = a.get("temperature_unit")
            icon = weather_symbol(state.state)
        else:
            raw = state.state
            unit = a.get("unit_of_measurement")
            icon = "temp"
        try:
            if unit in ("°C", "°F", "K") and -999 <= float(raw) <= 999:
                value = f"{float(raw):.1f}".removesuffix(".0") + " " + unit
        except (ValueError, TypeError):
            pass
    return f"@\t{clock}\t{icon}\t{value}\n".encode()


def climate_range(state):
    """Return both target temperatures, step and allowed interval together."""
    a = state.attributes
    flags = feature_mask(a.get("supported_features"))
    if (
        state.domain != "climate"
        or state.state in ("off", "unknown", "unavailable")
        or not flags & 2
        or (state.state != "heat_cool" and flags & 1 and number(a.get("temperature")))
    ):
        return None
    low, high = a.get("target_temp_low"), a.get("target_temp_high")
    minimum, maximum = a.get("min_temp"), a.get("max_temp")
    step = a.get("target_temp_step", 0.5)
    if (
        all(number(x) for x in (low, high, minimum, maximum, step))
        and -200 <= minimum <= low <= high <= maximum <= 500
        and 0.001 <= step <= maximum - minimum
    ):
        return low, high, step, minimum, maximum
    return None


def target_pair(low: float, high: float) -> dict[str, float]:
    return {"target_temp_low": low, "target_temp_high": high}


def limits(state):
    a = state.attributes
    features = feature_mask(a.get("supported_features"))
    if state.state in ("unknown", "unavailable"):
        return None
    if state.domain == "light" and state.state in ("on", "off"):
        modes = a.get("supported_color_modes")
        if not isinstance(modes, (tuple, list, set, frozenset)):
            modes = ()
        if (
            number(a.get("brightness"))
            and 0 <= a["brightness"] <= 255
            or any(
                m in modes
                for m in (
                    "brightness",
                    "color_temp",
                    "rgb",
                    "rgbw",
                    "rgbww",
                    "hs",
                    "xy",
                    "white",
                )
            )
        ):
            return 0, 100, 1
    if state.domain == "fan" and state.state == "on" and features & 1:
        speed = a.get("percentage")
        if number(speed) and 0 <= speed <= 100:
            return 0, 100, 1
    if (
        state.domain in ("cover", "valve")
        and features & 4
        and number(a.get("current_position"))
        and 0 <= a["current_position"] <= 100
    ):
        return 0, 100, 1
    if state.domain == "climate" and state.state == "heat_cool" and features & 2:
        return None
    if state.domain in THERMOSTATS and state.state != "off" and features & 1:
        low, high, step, target = (
            a.get("min_temp"),
            a.get("max_temp"),
            a.get("target_temp_step", 1 if state.domain == "water_heater" else 0.5),
            a.get("temperature"),
        )
        if (
            all(number(x) for x in (low, high, step, target))
            and -200 <= low <= target <= high <= 500
            and 0.001 <= step <= high - low
        ):
            return low, high, step
    return None


def adjust(state, percent):
    bounds = limits(state) if state else None
    if not bounds or not 0 <= percent <= 1000:
        raise ValueError("Invalid panel adjustment")
    low, high, step = bounds
    value = round(
        min(high, low + step * round((high - low) * percent / 1000 / step)), 3
    )
    if state.domain == "light":
        return ("turn_on", {"brightness_pct": value}) if value else ("turn_off", {})
    if state.domain == "fan":
        return "set_percentage", {"percentage": value}
    if state.domain in ("cover", "valve"):
        return f"set_{state.domain}_position", {"position": value}
    return "set_temperature", {"temperature": value}


def masked(state: State) -> bool:
    return (
        state.domain in ("text", "input_text")
        and state.attributes.get("mode") == "password"
    )


def unavailable(state: State | None) -> bool:
    """Momentary actions can be used before their first press."""
    return (
        state is None
        or masked(state)
        or state.state == "unavailable"
        or (
            state.state == "unknown"
            and state.domain not in ACTIVITY
            and state.domain
            not in (
                "tag",
                "scene",
                "button",
                "input_button",
                "event",
                "input_text",
                "text",
                "date",
                "datetime",
                "time",
                "input_datetime",
            )
        )
    )


_LABEL_DOMAINS = ACTIVITY | {
    "tag",
    "alert",
    "plant",
    "configurator",
    "remember_the_milk",
    "binary_sensor",
    "event",
    "assist_satellite",
    "update",
    "button",
    "input_button",
    "scene",
    "date",
    "datetime",
    "input_datetime",
    "time",
}


def display_value(state, value, fields):
    """Use a readable label for event-like states instead of a raw timestamp."""
    if (
        state
        and state.domain == "fan"
        and state.state == "on"
        and fields[1].endswith("%")
    ):
        return fields[1]
    return fields[1] if state and state.domain in _LABEL_DOMAINS else value


def timer_times(state: State) -> tuple[int | None, int | None]:
    """Return duration and live remaining seconds, keeping missing data unknown."""
    attrs = state.attributes

    def seconds(key: str) -> int | None:
        try:
            delta = dt.parse_duration(str(attrs.get(key, "")))
            return max(0, int(delta.total_seconds())) if delta is not None else None
        except (OverflowError, ValueError):
            return None

    remaining = None
    if state.state == "active":
        try:
            end = dt.parse_datetime(str(attrs.get("finishes_at", "")))
            if end and end.tzinfo:
                remaining = max(
                    0, int((end - dt.utcnow().replace(microsecond=0)).total_seconds())
                )
        except (OverflowError, ValueError):
            pass
    elif state.state == "paused":
        remaining = seconds("remaining")
    return seconds("duration"), remaining


def clock_text(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def details(state, area=None, *, de=False):
    """Symbol, status, secondary label, slider position, bounds and raw state."""
    if unavailable(state):
        return "warning", "Unavailable", "-", -1, 0, 0, "-", "-"
    a = state.attributes
    domain = state.domain
    raw = state.state
    kind = a.get("device_class")
    icon = SYMBOLS.get(str(a.get("icon", "")).removeprefix("mdi:"))
    if not icon:
        icon = DEFAULTS.get(domain, "chart")
        if domain in ("vacuum", "lawn_mower") and raw == "error":
            icon = "warning"
        elif domain == "assist_satellite":
            icon = {"listening": "mic", "responding": "sound"}.get(raw, icon)
        elif domain == "weather":
            icon = weather_symbol(raw)
        elif domain == "binary_sensor":
            icon = BINARY_ICONS.get(kind, icon)
        elif domain == "sensor":
            icon = SENSOR_ICONS.get(kind, icon)
        elif domain == "cover":
            icon = {
                "garage": "garage",
                "gate": "door",
                "door": "door",
                "window": "window",
            }.get(kind, icon)
        elif domain == "event":
            icon = {
                "opened": "unlocked",
                "activated": "bulb",
                "door_unlock": "unlocked",
                "unlock_requested": "unlocked",
                "door_opened": "door",
                "door_closed": "door",
                "stair_light": "bulb",
                "camera_view": "camera",
            }.get(a.get("event_type"), icon)
    status = raw.replace("_", " ").capitalize()
    extra = "Since " + dt.as_local(state.last_changed).strftime("%H:%M")
    pos = -1
    low = high = 0
    bounds = limits(state)
    if domain in ("text", "input_text"):
        status = raw
    elif domain == "event":
        status = str(a.get("event_type") or "-").replace("_", " ")
    elif domain == "update":
        status = "Update available" if raw == "on" else "Up to date"
        extra = str(a.get("installed_version") or "-") + (
            " > " + str(a["latest_version"])
            if raw == "on" and a.get("latest_version")
            else ""
        )
    elif domain == "humidifier":
        status = (
            f"{a['current_humidity']}%" if number(a.get("current_humidity")) else status
        )
        extra = (
            f"{a['humidity']}% / {a.get('mode') or raw}"
            if number(a.get("humidity"))
            else extra
        )
    elif domain == "remote":
        extra = a.get("current_activity") or extra
    elif domain == "sun":
        icon = "sun" if raw == "above_horizon" else "moon"
        if number(a.get("elevation")):
            extra = f"{a['elevation']:.1f} degrees"
    elif domain == "zone":
        extra = "People"
    elif domain in ("date", "datetime", "time", "input_datetime"):
        status = raw.replace("T", " ")
        when = dt.parse_datetime(raw) if domain == "datetime" else None
        if when and when.tzinfo:
            status = dt.as_local(when).strftime("%d.%m.%Y %H:%M")
    elif domain == "device_tracker" and number(a.get("battery_level")):
        extra = f"{a['battery_level']}%"
    elif domain == "siren":
        status = "Alarm" if raw == "on" else "Off"
    elif domain == "calendar":
        status = a.get("message") or "No events"
        start = str(a.get("start_time") or "-")
        when = dt.parse_datetime(start)
        if when and when.tzinfo:
            when = dt.as_local(when)
        extra = (
            when.strftime("%d.%m." if a.get("all_day") else "%d.%m. %H:%M")
            if when
            else start[:16]
        )
    elif domain == "weather":
        status = (
            f"{a['temperature']} {a.get('temperature_unit', '')}"
            if "temperature" in a
            else "-"
        )
        extra = raw.replace("-", " ").capitalize()
    elif domain == "timer":
        duration, remaining = timer_times(state)
        extra = clock_text(duration if raw == "idle" else remaining) or "-"
    elif domain in ("vacuum", "lawn_mower") and number(a.get("battery_level")):
        extra = f"{a['battery_level']}%"
    elif domain in ("button", "input_button", "scene"):
        status = "Activate scene" if domain == "scene" else "Press"
        extra = "Last used " + when if (when := local_time(raw)) else "Ready"
    if domain in ("number", "input_number"):
        status = f"{raw} {a.get('unit_of_measurement', '')}".strip()
    if domain in ("select", "input_select"):
        status = raw
    if domain == "fan" and raw == "on":
        speed = a.get("percentage")
        if number(speed):
            status = f"{speed:g}%"
            if bounds:
                pos = round(speed * 10)
        extra = a.get("preset_mode") or extra
    if domain == "light":
        kelvin = a.get("color_temp_kelvin")
        if raw == "on" and number(kelvin):
            status = (
                "Warm white"
                if kelvin < 3300
                else "Neutral white"
                if kelvin < 5300
                else "Cool white"
            )
        if raw == "on" and a.get("effect") not in (None, "off", "none"):
            status = a["effect"]
        if bounds:
            b = a.get("brightness")
            pos = (
                round(1000 * max(0, min(255, b)) / 255)
                if raw == "on" and number(b)
                else 0
                if raw == "off"
                else -1
            )
    if domain in ("cover", "valve"):
        if bounds:
            pos = round(a["current_position"] * 10)
        if area:
            status = area
        if kind == "garage":
            status = "Door " + raw
    if domain in THERMOSTATS:
        status = str(a.get("hvac_action") or raw).replace("_", " ").capitalize()
        extra = str(a.get("preset_mode") or raw).replace("_", " ").capitalize()
        if bounds:
            low, high, step = bounds
            target = a["temperature"]
            pos = round((target - low) * 1000 / (high - low))
            high = f"{high:.9g}:{step:.9g}:{target:.9g}"
    if domain == "media_player":
        status = a.get("media_title") or status
        extra = a.get("media_artist") or a.get("source") or extra
    if domain == "binary_sensor" and raw in ("on", "off"):
        status = binary_status(kind, raw == "on", de) or status
    status, extra = secondary(state, status, extra, de)
    if domain == "alarm_control_panel":
        opened = a.get("open_sensors")
        if isinstance(opened, (list, dict, tuple)):
            extra = "All closed" if not opened else "Open sensors: " + str(len(opened))
    current = a.get("current_temperature")
    return icon, status, extra, pos, low, high, raw, current if number(current) else "-"


def accent(state):
    """Choose one readable accent for icon, gradient and active controls."""
    if not state or state.state in ("unknown", "unavailable"):
        return "8591a5"
    domain, value, a = state.domain, state.state, state.attributes
    neutral = "aebacc"
    if domain in ("vacuum", "lawn_mower", "timer"):
        return {
            "error": "ff727d",
            "cleaning": "72e2b7",
            "mowing": "72e2b7",
            "active": "72e2b7",
            "returning": "86dbfa",
            "charging": "86dbfa",
            "paused": "ffd17c",
        }.get(value, neutral)
    if domain == "assist_satellite":
        return {
            "listening": "72e2b7",
            "processing": "ffd17c",
            "responding": "c5a5ff",
        }.get(value, neutral)
    if domain in (
        "weather",
        "calendar",
        "person",
        "counter",
        "todo",
    ):
        if value in ("home", "on"):
            return "72e2b7"
        return {"calendar": "c5a5ff", "weather": "ffd17c"}.get(domain, "86dbfa")
    if domain == "timer_list":
        return "ffa77e" if value == "0" else "72e2b7"
    if domain in ("siren", "update") and value == "on":
        return "ff727d" if domain == "siren" else "ffd17c"
    if domain == "device_tracker":
        return "72e2b7" if value == "home" else neutral
    if domain == "sun":
        return "ffd17c" if value == "above_horizon" else "9ebaff"
    if domain in ("valve", "humidifier", "air_quality"):
        return "86dbfa" if value not in ("closed", "off") else neutral
    if domain in (
        "event",
        "notify",
        "conversation",
        "remote",
        "text",
        "input_text",
    ):
        return "c5a5ff"
    if domain == "lock":
        return {
            "locked": "72e2b7",
            "jammed": "ff727d",
            "unlocked": "ffb66d",
            "open": "ff727d",
        }.get(value, neutral)
    if domain == "alarm_control_panel":
        return {
            "disarmed": "72e2b7",
            "triggered": "ff727d",
            "pending": "ffb66d",
            "arming": "ffb66d",
        }.get(value, "88baff")
    if domain == "alert":
        return {"on": "ff727d", "off": "ffd17c"}.get(value, neutral)
    if domain == "plant":
        return "ff727d" if value == "problem" else "72e2b7"
    if domain == "binary_sensor" and a.get("device_class") == "connectivity":
        return "72e2b7" if value == "on" else "ff727d"
    if domain == "binary_sensor" and a.get("device_class") in (
        "door",
        "garage_door",
        "opening",
        "window",
        "smoke",
        "moisture",
        "problem",
        "safety",
        "gas",
    ):
        if value == "off":
            return neutral
        return (
            "ffb16e"
            if a["device_class"] in ("door", "garage_door", "opening", "window")
            else "ff727d"
        )
    if domain == "media_player" and value == "paused":
        return "ffd17c"
    if domain == "fan" and value == "on":
        return "86dbfa" if a.get("oscillating") else "72e2b7"
    if value in ("off", "closed", "standby", "paused"):
        return neutral
    if domain == "light":
        rgb = a.get("rgb_color")
        if (
            a.get("color_mode") in ("rgb", "rgbw", "rgbww", "hs", "xy")
            and isinstance(rgb, (tuple, list))
            and len(rgb) == 3
            and all(number(x) and 0 <= x <= 255 for x in rgb)
        ):
            return "".join(f"{round(110 + 145 * x / 255):02x}" for x in rgb)
        if a.get("effect") not in (None, "off", "none"):
            return "ffa77e"
        kelvin = a.get("color_temp_kelvin")
        if number(kelvin) and kelvin >= 3300:
            return "86dbfa" if kelvin < 5300 else "9ebaff"
        return "ffd17c"
    if domain == "water_heater":
        return neutral if value == "off" else "86dbfa" if value == "eco" else "ffa77e"
    if domain == "climate":
        return {
            "heating": "ffa77e",
            "heat": "ffa77e",
            "cooling": "86dbfa",
            "cool": "86dbfa",
            "drying": "ffd17c",
            "fan": "72e2b7",
        }.get(a.get("hvac_action") or value, neutral)
    if domain == "media_player":
        return "cbaafa" if value == "playing" else neutral
    if domain == "cover":
        return "ffbf80" if value in ("opening", "closing") else "8bc5ff"
    if domain == "sensor" and a.get("device_class") == "power":
        try:
            return "72e2b7" if float(value) < 0 else "86dbfa"
        except ValueError:
            return neutral
    if domain == "sensor" and a.get("device_class") == "energy":
        return "ffd17c"
    if a.get("device_class") == "battery":
        try:
            if float(value) <= 20:
                return "ff727d"
        except ValueError:
            pass
    return {"temperature": "ffa77e", "humidity": "86dbfa", "illuminance": "ffd17c"}.get(
        a.get("device_class"), "72e2b7"
    )

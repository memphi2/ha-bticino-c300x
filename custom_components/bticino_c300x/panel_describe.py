"""Panel text and the actions a state allows; a leaf module for the tiles."""

import unicodedata
from typing import Any

from . import panel_choices, panel_entry
from .panel_details import (
    THERMOSTATS,
    climate_range,
    feature_mask,
    limits,
    number,
    target_pair,
    unavailable,
)


def _text(value: Any, limit: int = 48) -> str:
    """Keep German letters, which the panel fonts carry, within a byte limit."""
    text = str(value).replace("°", " deg ")
    if not text.isascii():
        text = "".join(
            c
            if c.isascii() or c in panel_entry.LETTERS
            else unicodedata.normalize("NFKD", c).encode("ascii", "ignore").decode()
            for c in unicodedata.normalize("NFC", text)
        )
    clean = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return panel_entry.clipped(clean, limit) or "-"


def describe(state):
    """Return display text and the only actions allowed for this state."""
    if unavailable(state):
        return "Unavailable", {}
    domain, value, attrs = state.domain, state.state, state.attributes
    features = feature_mask(attrs.get("supported_features"))
    actions = {}
    if domain in ("input_boolean", "switch", "light") and value in ("on", "off"):
        actions["power"] = ("turn_off" if value == "on" else "turn_on", {})
        brightness = attrs.get("brightness")
        if domain == "light" and value == "on" and number(brightness):
            pct = round(100 * brightness / 255)
            value = f"{pct}%"
            for step, name in ((-10, "less"), (10, "more")):
                actions[name] = (
                    "turn_on",
                    {"brightness_pct": max(1, min(100, pct + step))},
                )
    elif domain in ("automation", "remote", "humidifier") and value in ("on", "off"):
        actions["power"] = ("turn_off" if value == "on" else "turn_on", {})
    elif domain == "siren" and value == "on" and features & 2:
        actions["power"] = ("turn_off", {})
    elif domain == "fan":
        if value in ("on", "off") and features & (16 if value == "on" else 32):
            actions["power"] = ("turn_off" if value == "on" else "turn_on", {})
    elif domain in ("cover", "valve"):
        pos = attrs.get("current_position")
        if number(pos) and 0 <= pos <= 100:
            value = f"{pos}% open"
        for flag, action in ((1, "open"), (8, "stop"), (2, "close")):
            if features & flag:
                actions[action] = (action + "_" + domain, {})
    elif domain in THERMOSTATS:
        current = attrs.get("current_temperature")
        target = attrs.get("temperature")
        if number(current):
            value = str(current)
        if band := climate_range(state):
            low, high, step, minimum, maximum = band
            value = (f"{current} / " if number(current) else "") + f"{low}-{high}"
            for delta, name in ((-step, "less"), (step, "more")):
                new_low, new_high = round(low + delta, 3), round(high + delta, 3)
                if minimum <= new_low <= new_high <= maximum:
                    actions[name] = ("set_temperature", target_pair(new_low, new_high))
        elif number(target):
            value += f" / {target}"
            if bounds := limits(state):
                low, high, step = bounds
                for delta, name in ((-step, "less"), (step, "more")):
                    new = round(target + delta, 3)
                    if low <= new <= high:
                        actions[name] = ("set_temperature", {"temperature": new})
    elif domain == "media_player":
        if value in ("playing", "paused"):
            if features & 16:
                actions["less"] = ("media_previous_track", {})
            if features & 32:
                actions["more"] = ("media_next_track", {})
        if service := panel_choices.playback(value, features):
            actions["media"] = (service, {})
    unit = attrs.get("unit_of_measurement", "")
    return _text(f"{value} {unit}"), actions

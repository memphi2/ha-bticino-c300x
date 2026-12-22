"""Bind tile controls to the same current capabilities as the detail view."""

import math
import re
from collections.abc import Mapping
from itertools import islice
from typing import Any

from . import panel_choices, panel_gauge
from .panel_controls import (
    COLOR_MODES,
    Control,
    controls,
    counter_allowed,
    light_modes,
    timer_binding,
    timer_change,
    track_buttons,
)
from .panel_details import feature_mask, limits, number, timer_times
from .panel_entry import clipped

RANGES = {
    "light-color-temp": ("light", "color_temp_kelvin"),
    "cover-tilt-position": ("cover", "tilt_position"),
    "media-player-volume-slider": ("media_player", "volume_level"),
    "target-humidity": (("climate", "humidifier"), "humidity"),
}
MODES = {
    "number-steps": (("number", "input_number"), "value"),
    "media-player-seek": ("media_player", "seek_position"),
    "select-neighbors": (("select", "input_select"), "option"),
    "select-buttons": (("select", "input_select"), "option"),
    "remote-activities": ("remote", "activity"),
    "media-player-mute": ("media_player", "is_volume_muted"),
    "media-player-shuffle": ("media_player", "shuffle"),
    "media-player-repeat": ("media_player", "repeat"),
    "water-heater-away": ("water_heater", "away_mode"),
    "automation-run": ("automation", "skip_condition"),
    "climate-hvac-modes": ("climate", "hvac_mode"),
    "climate-preset-modes": ("climate", "preset_mode"),
    "climate-fan-modes": ("climate", "fan_mode"),
    "climate-swing-modes": ("climate", "swing_mode"),
    "climate-swing-horizontal-modes": ("climate", "swing_horizontal_mode"),
    "fan-direction": ("fan", "direction"),
    "fan-oscillate": ("fan", "oscillating"),
    "fan-preset-modes": ("fan", "preset_mode"),
    "humidifier-modes": ("humidifier", "mode"),
    "light-effect": ("light", "effect"),
    "media-player-source": ("media_player", "source"),
    "media-player-sound-mode": ("media_player", "sound_mode"),
    "vacuum-fan-speed": ("vacuum", "fan_speed"),
    "water-heater-operation-modes": ("water_heater", "operation_mode"),
}
BUTTONS = {
    "device-power": (
        ("climate", "water_heater", "media_player"),
        ("turn_on", "turn_off"),
    ),
    "fan-speed-buttons": ("fan", ("decrease_speed", "increase_speed")),
    "media-player-stop": ("media_player", ("media_stop",)),
    "image-scan": ("image_processing", ("scan",)),
    "cover-tilt": ("cover", ("open_cover_tilt", "stop_cover_tilt", "close_cover_tilt")),
    "media-player-volume-buttons": ("media_player", ("volume_down", "volume_up")),
    "counter-actions": ("counter", ("decrement", "increment", "reset")),
    "timer-actions": ("timer", ("start", "pause", "cancel")),
    "vacuum-commands": (
        "vacuum",
        ("start", "pause", "stop", "return_to_base", "locate", "clean_spot"),
    ),
    "lawn-mower-commands": ("lawn_mower", ("start_mowing", "pause", "stop", "dock")),
}
PRESETS = {
    "counter-presets": ("counter", "value", "set_value"),
    "cover-position-favorite": ("cover", "position", "set_cover_position"),
    "cover-tilt-favorite": ("cover", "tilt_position", "set_cover_tilt_position"),
    "valve-position-favorite": ("valve", "position", "set_valve_position"),
    "timer-presets": ("timer", "duration", "start"),
    "light-brightness-presets": ("light", "brightness_pct", "turn_on"),
    "fan-speed-presets": ("fan", "percentage", "set_percentage"),
    "media-player-volume-presets": ("media_player", "volume_level", "volume_set"),
    "humidity-presets": ("humidifier", "humidity", "set_humidity"),
    "temperature-presets": (
        ("climate", "water_heater"),
        "temperature",
        "set_temperature",
    ),
    "number-presets": (("number", "input_number"), "value", "set_value"),
}
DETAIL = {
    "notify-message": ("notify", "Send message", "Nachricht senden"),
    "satellite-announce": ("assist_satellite", "Announce", "Durchsage"),
    "timer-duration": ("timer", "Set duration", "Dauer einstellen"),
    "counter-value": ("counter", "Set value", "Wert setzen"),
    "siren-controls": ("siren", "Siren controls", "Sirene bedienen"),
    "lock-commands": ("lock", "Lock", "Schloss"),
    "lock-open-door": ("lock", "Open door", "Tür öffnen"),
    "date-set": (("date", "datetime", "input_datetime"), "Date", "Datum"),
    "time-set": (("time", "datetime", "input_datetime"), "Time", "Uhrzeit"),
    "text-set": (("text", "input_text"), "Edit text", "Text ändern"),
    "calendar-add": ("calendar", "New event", "Neuer Termin"),
    "todo-add": ("todo", "New task", "Neue Aufgabe"),
    "light-color": ("light", "Color", "Farbe"),
    "update-actions": ("update", "Version", "Version"),
}
DOMAINS = {
    key: {domain} if isinstance(domain, str) else set(domain)
    for key, (domain, *_) in (RANGES | MODES | BUTTONS | PRESETS | DETAIL).items()
}


FORECAST_PERIODS = {"daily": 1, "hourly": 2, "twice_daily": 4}
FORECASTS = {"temperature-forecast", "precipitation-forecast"}
DOMAINS.update({name: {"weather"} for name in sorted(FORECASTS)})
DOMAINS["timer-progress"] = {"timer"}
DOMAINS["timer-adjust"] = {"timer"}
DOMAINS["counter-range"] = {"counter"}
DOMAINS["select-step"] = {"select", "input_select"}
DOMAINS["media-player-tracks"] = {"media_player"}
DOMAINS["gauge"] = DOMAINS["bar-gauge"] = {"sensor", "number", "input_number"}
DOMAINS["light-color-favorites"] = {"light"}


def slider(state, feature):
    field = RANGES[feature][1]
    return next((c for c in controls(state) if c.scale and c.field == field), None)


def preset_values(feature: str, raw: object) -> list[float]:
    """Validate the saved values independently of changing device limits."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
        raise ValueError
    decimal = feature in ("temperature-presets", "number-presets")
    pattern = (
        r"-?[0-9]{1,9}(?:[.][0-9]{1,3})?"
        if decimal
        else r"-?[0-9]{1,9}"
        if feature == "counter-presets"
        else r"[0-9]{1,5}"
    )
    result: list[float] = []
    for text in raw:
        if not isinstance(text, str) or not re.fullmatch(pattern, text):
            raise ValueError
        n = float(text) if decimal else int(text)
        if feature == "timer-presets":
            if not 1 <= n <= 86400:
                raise ValueError
        elif not decimal and feature != "counter-presets" and not 0 <= n <= 100:
            raise ValueError
        if n in result:
            raise ValueError
        result.append(n)
    return result


def _favorites(state, feature, presets):
    """Use the same fan levels as the slider and show the actual target."""
    _, field, service = PRESETS[feature]
    attrs = state.attributes
    if feature == "counter-presets":
        for n in presets:
            if counter_allowed(state, n):
                yield Control(str(n), service, field, n, state.state == str(n))
        return
    if field == "duration":
        if state.state == "idle":
            for n in presets:
                yield Control(f"{n} s", service, field, n)
        return
    suffix = "%"
    if field in ("brightness_pct", "temperature"):
        bounds = limits(state)
        if not bounds:
            return
        if field == "temperature":
            current = attrs.get(field)
            suffix = ""
        else:
            brightness = attrs.get("brightness")
            current = (
                0
                if state.state == "off"
                else round(brightness * 100 / 255)
                if number(brightness)
                else None
            )
    elif field in ("position", "tilt_position"):
        if not feature_mask(attrs.get("supported_features")) & (
            128 if field == "tilt_position" else 4
        ):
            return
        current = attrs.get("current_" + field)
        bounds = (0, 100, 1)
    else:
        slider_control = next(
            (c for c in controls(state) if c.field == field and c.scale), None
        )
        if not slider_control:
            return
        current = slider_control.value
        bounds = slider_control.scale
        if field == "value":
            suffix = str(attrs.get("unit_of_measurement") or "")[:8]
        elif field == "humidity":
            bounds = (*bounds, slider_control.humidity_step)
    low, high, *steps = bounds
    seen = set()
    for n in presets:
        target = n / 100 if field == "volume_level" else n
        if field == "percentage":
            _, data = slider_control.resolve(n * 10)
            target = data[field]
            if n and not target:
                continue
        elif (
            not low <= target <= high
            or steps
            and not math.isclose(
                (target - low) / steps[0],
                round((target - low) / steps[0]),
                rel_tol=0,
                abs_tol=1e-6,
            )
        ):
            continue
        if target in seen:
            continue
        seen.add(target)
        selected = number(current) and math.isclose(
            current, target, rel_tol=0, abs_tol=1e-7
        )
        if field == "brightness_pct" and not target:
            yield Control("0%", "turn_off", selected=selected)
        else:
            shown = n if field == "volume_level" else target
            text = f"{shown:.3f}".rstrip("0").rstrip(".")
            yield Control(f"{text}{suffix}", service, field, target, selected)


def buttons(state, feature, presets):
    if feature == "timer-adjust":
        return [
            Control(
                f"{n:+} s",
                "change",
                "duration",
                n,
                binding=timer_binding(state),
            )
            for n in (-30, 30)
            if timer_change(state, n)
        ]
    if feature == "select-step":
        options = state.attributes.get("options")
        if not isinstance(options, (list, tuple)) or state.state not in options:
            return []
        index = options.index(state.state)
        return [
            Control(label, "select_option", "option", options[i], binding=state.state)
            for label, i in (("Previous", index - 1), ("Next", index + 1))
            if 0 <= i < len(options)
            and isinstance(options[i], str)
            and options[i] != state.state
        ]
    if feature == "light-color-favorites":
        if not COLOR_MODES.intersection(light_modes(state)):
            return []
        return [
            Control(
                color,
                "turn_on",
                "rgb_color",
                list(bytes.fromhex(color[1:])),
                color=color[1:],
            )
            for color in presets
        ]
    if feature in PRESETS:
        return list(_favorites(state, feature, presets))
    if feature == "select-neighbors":
        options = state.attributes.get("options")
        if not isinstance(options, (list, tuple)) or state.state not in options:
            return []
        at = options.index(state.state)
        values = options if len(options) <= 3 else (options[at - 1], options[(at + 1) % len(options)])
        return [
            Control("Option / " + value, "select_option", "option", value, value == state.state)
            for value in values if isinstance(value, str) and value.strip()
        ]
    if feature in MODES:
        field = MODES[feature][1]
        modes = (
            c
            for c in controls(state)
            if c.field == field and not c.editor and not c.scale
        )
        choices = list(islice(modes, 4))
        # Reserve one visible button for the active mode on long lists.
        if len(choices) == 4 and not any(c.selected for c in choices[:2]):
            selected = next((c for c in choices[2:] if c.selected), None)
            if selected is None:
                selected = next((c for c in modes if c.selected), None)
            if selected is not None:
                choices[1] = selected
        return choices
    if feature == "media-player-tracks":
        return list(track_buttons(state))
    if feature in BUTTONS:
        services = BUTTONS[feature][1]
        return [c for c in controls(state) if not c.field and c.service in services]
    return []


def inline(feature: object, opts: Mapping[str, Any]) -> bool:
    return feature in DOMAINS or (
        feature == "media-player-playback" and "first_choices" in opts
    )


def visible_choices(state, feature, opts):
    """Use the same capability snapshot rules for drawing and accepting taps."""
    order = opts.get("first_choices")
    dropdown = opts.get("first_display") == "dropdown"
    if feature in panel_choices.MODES and (order or dropdown):
        field = MODES[feature][1]
        modes = {
            c.value: c
            for c in controls(state)
            if c.field == field and not c.editor and not c.scale
        }
        choices = (
            [modes[k] for k in order if k in modes]
            if order
            else list(modes.values())[: panel_choices.MAX_ITEMS]
        )
    elif feature in panel_choices.COMMANDS and order:
        choices = panel_choices.commands(
            state, feature, order, controls(state), track_buttons(state)
        )
    else:
        choices = buttons(state, feature, values(opts, feature))
    dropdown = dropdown or bool(order and len(choices) > 3)
    more = not dropdown and (
        len(choices) > 3
        or (
            feature == "select-neighbors"
            and len(state.attributes.get("options") or ()) > 3
        )
    )
    return choices[:2] if more else choices, dropdown, more


def row(state, feature, label, opts, de, temperature_unit="°C"):
    """Send only the visible actions. Longer lists continue in details."""
    if feature == "timer-progress":
        duration, remaining = timer_times(state)
        if state.state == "idle":
            return "\tG0"
        if not duration or remaining is None:
            return ""
        return f"\tG{round(max(0, duration - remaining) * 1000 / duration)}"
    if feature in ("gauge", "bar-gauge", "counter-range"):
        try:
            value = float(state.state)
        except ValueError:
            return ""
        if not number(value):
            return ""
        if feature == "gauge":
            return panel_gauge.wire(value, opts)
        low, high = opts.get("min", 0), opts.get("max", 100)
        if feature == "counter-range":
            low, high = state.attributes.get("minimum"), state.attributes.get("maximum")
            if not number(low) or not number(high) or high <= low:
                return ""
        color = ""
        if feature == "bar-gauge":
            color = panel_gauge.active(opts.get("segments", []), value).get("color", "")
        return f"\tG{round(max(0, min(1, (value - low) / (high - low))) * 1000)}{color}"
    if feature in DETAIL:
        if feature == "light-color" and not COLOR_MODES.intersection(
            light_modes(state)
        ):
            return ""
        if (
            feature == "lock-open-door"
            and not feature_mask(state.attributes.get("supported_features")) & 1
        ):
            return ""
        if (
            feature in ("date-set", "time-set")
            and state.domain == "input_datetime"
            and not state.attributes.get(
                "has_date" if feature == "date-set" else "has_time"
            )
        ):
            return ""
        if feature == "siren-controls" and not (
            any(controls(state))
            or (
                state.state == "on"
                and feature_mask(state.attributes.get("supported_features")) & 2
            )
        ):
            return ""
        if feature in (
            "calendar-add",
            "todo-add",
            "text-set",
            "notify-message",
            "satellite-announce",
            "timer-duration",
            "counter-value",
        ) and not any(c.editor for c in controls(state)):
            return ""
        if feature == "update-actions" and not any(controls(state)):
            return ""
        return "\tD" + DETAIL[feature][1 + int(de)]
    if feature in RANGES:
        control = slider(state, feature)
        if not control:
            return ""
        low, high = control.scale
        pos = (
            round(1000 * (control.value - low) / (high - low))
            if number(control.value) and low <= control.value <= high
            else -1
        )
        return f"\tR{pos}" if pos >= 0 else ""
    choices, dropdown, more = visible_choices(state, feature, opts)
    if not choices:
        return ""
    cells = []
    for item in choices:
        if item.color != "-":
            cells.append(f"\tC{item.key}{item.color.lower()}")
            continue
        title = label(item)
        title = title.partition(" / ")[2] or title
        if feature == "temperature-presets":
            title += " F" if temperature_unit == "°F" else " C"
        elif feature == "automation-run":
            title = "Mit Bedingungen" if de else "Run if conditions met"
        elif item.service == "reset":
            title = "Reset"
        elif item.service == "set_direction":
            title = (
                ("Vor" if item.value == "forward" else "Zurück")
                if de
                else item.value.capitalize()
            )
        elif item.service in ("volume_down", "decrement", "decrease_speed"):
            title = "-"
        elif item.service in ("volume_up", "increment", "increase_speed"):
            title = "+"
        cells.append(
            f"\t{'S' if item.selected else 'B'}{item.key}{clipped(title, 24) or '-'}"
        )
    if dropdown:
        cells[0] = "\tP" + cells[0][1:]
    return "".join(cells) + ("\t+" if more else "")


def values(opts, feature):
    if feature == "light-color-favorites":
        return opts.get("colors", [])
    if feature not in PRESETS:
        return ()
    try:
        return preset_values(feature, opts.get("presets"))
    except ValueError:
        # The wall editor previews a newly selected feature before its values exist.
        return ()


def resolve(state, feature, command, opts):
    if not inline(feature, opts) or state.domain not in DOMAINS.get(
        feature, ("media_player",)
    ):
        raise ValueError
    if feature in RANGES:
        value = command.removeprefix("range ")
        control = slider(state, feature)
        if (
            not command.startswith("range ")
            or not control
            or not value.isascii()
            or not value.isdecimal()
            or len(value) > 4
        ):
            raise ValueError
        return control.resolve(int(value))
    choices, _, _ = visible_choices(state, feature, opts)
    for item in choices:
        if command == "!" + item.key:
            return item.resolve(None)
    raise ValueError

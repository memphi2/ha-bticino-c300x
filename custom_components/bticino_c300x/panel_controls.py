"""Generate bounded controls for one expanded card, using current HA capabilities."""

import json
import re
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime, timedelta
from fractions import Fraction
from hashlib import blake2s
from itertools import islice

from homeassistant.core import State
from homeassistant.util import dt
from homeassistant.util.percentage import ranged_value_to_percentage

from . import panel_entry
from .panel_details import (
    climate_range,
    feature_mask,
    limits,
    number,
    target_pair,
    timer_times,
    unavailable,
)


def counter_allowed(state: State, value: int) -> bool:
    a = state.attributes
    low, high = a.get("minimum", value), a.get("maximum", value)
    return type(low) is int and type(high) is int and low <= value <= high


def timer_change(state: State, delta: int) -> bool:
    duration, remaining = timer_times(state)
    return bool(
        state.state == "active"
        and duration
        and remaining
        and delta
        and 0 < remaining + delta <= duration
    )


def timer_binding(state):
    """Reject input for a replaced or restarted countdown."""
    return str(state.attributes.get("finishes_at"))


@dataclass(frozen=True)
class Control:
    label: str
    service: str
    field: str = ""
    value: object = None
    selected: bool = False
    color: str = "-"
    scale: tuple[float, float] | tuple[float, float, float] | None = None
    editor: bool = False
    humidity_step: int = 1
    binding: str = ""
    initial: str = dataclass_field(default="", repr=False)
    unit: str = ""

    @property
    def key(self) -> str:
        # A reordered list must never redirect a press to a different source.
        target = self.scale or self.value
        if self.field == "humidity":
            target = (target, self.humidity_step)
        if self.service == "media_seek":
            if not isinstance(self.value, tuple) or len(self.value) != 5:
                raise ValueError("Invalid seek target")
            target = self.value[:2]  # Track and offset stay stable during playback.
        if self.binding:
            target = (target, self.binding)
        data = (self.service, self.field, target, self.editor)
        return blake2s(json.dumps(data).encode(), digest_size=5).hexdigest()

    def typed(self, state: State, value: str) -> tuple[str, dict[str, object]]:
        if not self.editor or len(value) > 96 or not panel_entry.printable(value):
            raise ValueError("Invalid input")
        if state.domain == "siren":
            parts = value.split()
            fields = self.field.split()
            if len(parts) != len(fields) or not all(v.isdecimal() for v in parts):
                raise ValueError("Invalid siren settings")
            params: dict[str, object] = {}
            for field, part in zip(fields, parts, strict=True):
                amount = int(part)
                if field == "duration" and 1 <= amount <= 3600:
                    params[field] = amount
                elif field == "volume_level" and 1 <= amount <= 100:
                    params[field] = amount / 100
                else:
                    raise ValueError("Siren setting out of range")
            return self.service, params
        if self.service == "create_event":
            size = 10 if self.field == "date" else 16
            pattern = "%Y-%m-%d" if size == 10 else "%Y-%m-%d %H:%M"
            start = datetime.strptime(value[:size], pattern)
            summary = value[size:].strip()
            if (
                value[size : size + 1] != " "
                or start.year == 9999
                or not summary
                or start.strftime(pattern) != value[:size]
            ):
                raise ValueError("Invalid calendar entry")
            if size == 10:
                return self.service, {
                    "summary": summary,
                    "start_date": start.date().isoformat(),
                    "end_date": (start.date() + timedelta(days=1)).isoformat(),
                }
            end = start + timedelta(hours=1)
            if self.field == "range":
                clock, _, summary = summary.partition(" ")
                parsed = datetime.strptime(clock, "%H:%M")
                summary = summary.strip()
                end = start.replace(hour=parsed.hour, minute=parsed.minute)
                if clock != parsed.strftime("%H:%M") or not summary or end == start:
                    raise ValueError("Invalid calendar range")
                if end < start:
                    end += timedelta(days=1)
            return self.service, {
                "summary": summary,
                "start_date_time": start.isoformat(),
                "end_date_time": end.isoformat(),
            }
        if self.field in ("date", "time", "datetime"):
            fmt = {"date": "%Y-%m-%d", "time": "%H:%M", "datetime": "%Y-%m-%d %H:%M"}[
                self.field
            ]
            try:
                parsed = datetime.strptime(value, fmt)
            except ValueError:
                raise ValueError("Invalid date or time") from None
            if value != parsed.strftime(fmt):
                raise ValueError("Invalid date or time")
            if self.field != "date":
                value += ":00"
        elif self.unit or state.domain in ("number", "input_number"):
            if not re.fullmatch(r"-?[0-9]+(?:[.,][0-9]+)?", value):
                raise ValueError("Invalid number")
            entered = Fraction(value.replace(",", "."))
            low, high, step = (
                Fraction(str(v)) for v in panel_entry.number_bounds(self.value)
            )
            if not low <= entered <= high or (entered - low) % step:
                raise ValueError("Invalid range or step")
            number = float(entered)
            if Fraction(str(number)) != entered:
                raise ValueError("Number loses precision")
            if self.field == "volume_level":
                number /= 100
            elif self.field == "brightness_pct" and not number:
                return "turn_off", {}
            elif self.unit and entered.denominator == 1:
                number = int(entered)
            return self.service, {self.field: number}
        elif state.domain in ("counter", "timer", "timer_list"):
            if not value.removeprefix("-").isdecimal():
                raise ValueError("Expected whole number")
            amount = int(value)
            if self.service in ("start", "create_timer"):
                if not 1 <= amount <= 86400:
                    raise ValueError("Invalid timer duration")
            elif state.domain == "counter":
                if not counter_allowed(state, amount):
                    raise ValueError("Counter out of range")
            elif not timer_change(state, amount):
                raise ValueError("Timer out of range")
            return self.service, {self.field: amount}
        elif self.field == "value":
            low, high = state.attributes.get("min", 0), state.attributes.get("max", 255)
            if type(low) is not int or type(high) is not int or not low <= len(value) <= high:
                raise ValueError("Invalid length")
        elif not value.strip():
            raise ValueError("Empty input")
        return self.service, {self.field: value}

    def resolve(self, position: int | None) -> tuple[str, dict[str, object]]:
        value: object
        if self.editor:
            raise ValueError("Input required")
        if self.scale:
            if position is None or not 0 <= position <= 1000:
                raise ValueError("Invalid slider position")
            low, high, *steps = self.scale
            value = low + (high - low) * position / 1000
            if self.field == "humidity":
                step = self.humidity_step
                level = ((high - low) * position + 500 * step) // (1000 * step)
                value = min(high, low + step * level)
            elif steps and self.field == "percentage":
                levels = round(100 / steps[0])
                level = (position * levels + 500) // 1000
                value = ranged_value_to_percentage((1, levels), level)
            elif steps:
                value = round(
                    max(
                        low, min(high, low + steps[0] * round((value - low) / steps[0]))
                    ),
                    9,
                )
            else:
                value = (
                    round(value, 3) if self.field == "volume_level" else round(value)
                )
        elif position is not None:
            raise ValueError("Unexpected slider position")
        else:
            value = self.value
        if self.service == "media_seek":
            if not isinstance(value, tuple) or len(value) != 5:
                raise ValueError("Invalid seek target")
            _, delta, start, duration, updated = value
            value = min(
                duration, max(0, playback_position(start, duration, updated) + delta)
            )
        if self.field in ("target_temp_low", "target_temp_high"):
            if not isinstance(value, tuple) or len(value) != 2:
                raise ValueError("Invalid temperature pair")
            return self.service, {**target_pair(*value)}
        return self.service, {self.field: value} if self.field else {}


def playback_position(start: float, duration: float, updated: str | None) -> float:
    if updated:
        try:
            stamp = dt.parse_datetime(updated)
        except (ValueError, OverflowError):
            stamp = None
        if stamp and stamp.tzinfo:
            start += max(0, (dt.utcnow() - stamp).total_seconds())
    return min(duration, max(0, start))


def position_stamp(state: State) -> str | None:
    updated = (
        state.attributes.get("media_position_updated_at")
        if state.state == "playing"
        else None
    )
    if isinstance(updated, datetime):
        return updated.isoformat()
    return updated if isinstance(updated, str) else None


def track_buttons(state):
    if state.state not in ("playing", "paused"):
        return
    flags = feature_mask(state.attributes.get("supported_features"))
    if flags & 16:
        yield Control("Previous", "media_previous_track")
    if flags & 32:
        yield Control("Next", "media_next_track")


def seek_track(state):
    """Bind the slider to the displayed track without sending provider IDs."""
    if (
        not state
        or state.domain != "media_player"
        or state.state not in ("playing", "paused")
    ):
        return None
    attrs = state.attributes
    flags = feature_mask(attrs.get("supported_features"))
    duration, position = attrs.get("media_duration"), attrs.get("media_position")
    if not (
        flags & 2
        and number(duration)
        and 1 <= duration <= 999999
        and number(position)
        and 0 <= position <= duration
    ):
        return None
    updated = position_stamp(state)
    identity = [
        state.entity_id,
        duration,
        *(
            attrs.get(k)
            for k in (
                "media_content_id",
                "media_title",
                "media_artist",
                "media_album_name",
                "media_track",
                "source",
            )
        ),
    ]
    token = blake2s(
        json.dumps(identity, default=str).encode(), digest_size=5
    ).hexdigest()
    return token, position, duration, updated


def timeline(state):
    if track := seek_track(state):
        token, position, duration, updated = track
        seconds = int(playback_position(position, duration, updated))
        return f"?~{token} {seconds} {int(duration)} {int(state.state == 'playing')}\n"
    return ""


COLOR_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}


def light_modes(state):
    if not state or state.domain != "light" or state.state not in ("on", "off"):
        return set()
    modes = state.attributes.get("supported_color_modes")
    if not isinstance(modes, (tuple, list, set, frozenset)):
        return set()
    return {m for m in modes if isinstance(m, str)}


def color_wheel(state):
    if not COLOR_MODES.intersection(light_modes(state)):
        return ""
    attrs = state.attributes
    hs = attrs.get("hs_color")
    if (
        state.state == "on"
        and isinstance(attrs.get("color_mode"), str)
        and attrs["color_mode"] in COLOR_MODES
        and isinstance(hs, (list, tuple))
        and len(hs) == 2
        and all(number(v) for v in hs)
        and 0 <= hs[0] <= 360
        and 0 <= hs[1] <= 100
    ):
        return f"?@{round(hs[0]) % 360} {round(hs[1])}\n"
    return "?@-\n"


def fan_speed(state):
    """Use the same speed levels for the tile and the expanded slider."""
    step = state.attributes.get("percentage_step")
    scale = (0, 100)
    if number(step) and 1 < step <= 100 and abs(round(100 / step) * step - 100) < 0.01:
        scale = (0, 100, step)
    return Control(
        "Speed",
        "set_percentage",
        "percentage",
        state.attributes.get("percentage"),
        scale=scale,
    )


def controls(state):
    if unavailable(state):
        return
    a = state.attributes
    flags = feature_mask(a.get("supported_features", 0))

    def choices(title, service, field, items, current):
        if isinstance(items, (tuple, list)):
            for item in items:
                if isinstance(item, str) and item.strip():
                    yield Control(
                        title + " / " + item.replace("_", " "),
                        service,
                        field,
                        item,
                        current == item,
                    )

    if state.domain == "humidifier" or (state.domain == "climate" and flags & 4):
        low, high = a.get("min_humidity"), a.get("max_humidity")
        if number(low) and number(high) and 0 <= round(low) < round(high) <= 100:
            step = a.get("target_humidity_step")
            if not (number(step) and 1 <= step <= high - low and step == int(step)):
                step = 1
            yield Control(
                "Humidity",
                "set_humidity",
                "humidity",
                a.get("humidity"),
                scale=(round(low), round(high)),
                humidity_step=int(step),
            )
    if state.domain == "humidifier":
        if flags & 1:
            yield from choices(
                "Mode", "set_mode", "mode", a.get("available_modes"), a.get("mode")
            )
    elif state.domain == "lawn_mower":
        for flag, svc, label in (
            (1, "start_mowing", "Start mowing"),
            (2, "pause", "Pause"),
            (4, "dock", "Return to dock"),
            (8, "stop", "Stop"),
        ):
            if flags & flag and not (svc == "pause" and state.state != "mowing"):
                yield Control(label, svc)
    elif state.domain == "siren":
        if flags & 1 and state.state == "off":
            yield Control("Start siren", "turn_on")
            if flags & 16:
                yield Control("Start / Seconds", "turn_on", "duration", editor=True)
            if flags & 8:
                yield Control(
                    "Start / Volume %", "turn_on", "volume_level", editor=True
                )
            if flags & 24 == 24:
                yield Control(
                    "Start / Seconds %", "turn_on", "duration volume_level", editor=True
                )
            if flags & 4:
                tones = a.get("available_tones")
                if isinstance(tones, dict):
                    for key, label in tones.items():
                        if (
                            type(key) in (str, int)
                            and isinstance(label, str)
                            and label.strip()
                        ):
                            yield Control("Tone / " + label, "turn_on", "tone", key)
                elif isinstance(tones, (list, tuple)):
                    for tone in tones:
                        if type(tone) is int or (
                            isinstance(tone, str) and tone.strip()
                        ):
                            yield Control(
                                "Tone / " + str(tone).replace("_", " "),
                                "turn_on",
                                "tone",
                                tone,
                            )
    elif state.domain == "remote":
        if flags & 4:
            yield from choices(
                "Activity",
                "turn_on",
                "activity",
                a.get("activity_list"),
                a.get("current_activity"),
            )
    elif state.domain == "automation":
        yield Control("Run with conditions", "trigger", "skip_condition", False)
    elif state.domain in ("text", "input_text"):
        yield Control("Edit text", "set_value", "value", editor=True)
    elif state.domain in ("date", "time", "datetime", "input_datetime"):
        kind = state.domain
        if kind == "input_datetime":
            if not (a.get("has_date") or a.get("has_time")):
                return
            kind = (
                "datetime"
                if a.get("has_date") and a.get("has_time")
                else "date"
                if a.get("has_date")
                else "time"
            )
        yield Control(
            {"date": "Set date", "time": "Set time", "datetime": "Set date and time"}[
                kind
            ],
            "set_datetime" if state.domain == "input_datetime" else "set_value",
            kind,
            editor=True,
        )
    elif state.domain == "assist_satellite":
        if flags & 1 and state.state == "idle":
            yield Control("Announce", "announce", "message", editor=True)
    elif state.domain == "image_processing":
        yield Control("Scan image", "scan")
    elif state.domain == "update":
        if a.get("auto_update") or a.get("in_progress"):
            return
        version = a.get("latest_version")
        if (
            not isinstance(version, str)
            or not version
            or version == a.get("installed_version")
        ):
            return
        # Include the version in the button key so a stale tap cannot skip a new release.
        if state.state == "on":
            yield Control("Skip version", "skip", value=version)
        elif state.state == "off" and a.get("skipped_version") == version:
            yield Control("Undo skip", "clear_skipped", value=version)
    elif state.domain == "notify":
        yield Control("Send message", "send_message", "message", editor=True)
    elif state.domain == "calendar" and flags & 1:
        yield Control("One-hour event", "create_event", "datetime", editor=True)
        yield Control("All-day event", "create_event", "date", editor=True)
        yield Control("Set start and end", "create_event", "range", editor=True)
    elif state.domain == "todo" and flags & 1:
        yield Control("Add item", "add_item", "item", editor=True)
    elif state.domain == "vacuum":
        for flag, service, label in (
            (8192, "start", "Start"),
            (4, "pause", "Pause"),
            (8, "stop", "Stop"),
            (16, "return_to_base", "Return to dock"),
            (512, "locate", "Locate"),
            (1024, "clean_spot", "Clean spot"),
        ):
            if flags & flag and not (service == "pause" and state.state != "cleaning"):
                yield Control(label, service)
        if flags & 32:
            yield from choices(
                "Speed",
                "set_fan_speed",
                "fan_speed",
                a.get("fan_speed_list"),
                a.get("fan_speed"),
            )
    elif state.domain == "timer_list" and flags & 1 and state.entity_id != "timer_list.all":
        yield Control("New timer", "create_timer", "duration", editor=True)
    elif state.domain == "timer":
        if state.state in ("idle", "paused"):
            yield Control("Resume" if state.state == "paused" else "Start", "start")
        if state.state == "active":
            yield Control("Pause", "pause")
            yield Control(
                "Change seconds",
                "change",
                "duration",
                editor=True,
                binding=timer_binding(state),
            )
        if state.state in ("idle", "paused", "active"):
            yield Control(
                "Set duration",
                "start",
                "duration",
                value=state.state,
                editor=True,
                binding=timer_binding(state),
            )
        if state.state in ("active", "paused"):
            yield Control("Finish now", "finish")
            yield Control("Cancel", "cancel")
    elif state.domain == "counter":
        if state.state != str(a.get("minimum")):
            yield Control("Decrease", "decrement")
        if state.state != str(a.get("maximum")):
            yield Control("Increase", "increment")
        yield Control("Reset", "reset")
        yield Control("Set value", "set_value", "value", editor=True)
    elif state.domain == "light" and state.state in ("on", "off"):
        modes = light_modes(state)
        low, high = a.get("min_color_temp_kelvin"), a.get("max_color_temp_kelvin")
        if (
            "color_temp" in modes
            and number(low)
            and number(high)
            and 100 < round(low) < round(high) <= 99999
        ):
            yield Control(
                "White temperature",
                "turn_on",
                "color_temp_kelvin",
                a.get("color_temp_kelvin"),
                scale=(round(low), round(high)),
            )
        if "white" in modes:
            yield Control(
                "White",
                "turn_on",
                "white",
                True,
                state.state == "on" and a.get("color_mode") == "white",
                "ffffff",
            )
        if modes.intersection(COLOR_MODES):
            for name, color in (
                ("Red", "ff4242"),
                ("Amber", "ff9d24"),
                ("Yellow", "ffdc33"),
                ("Green", "28dc74"),
                ("Cyan", "36dce9"),
                ("Blue", "4086ff"),
                ("Violet", "aa65ff"),
                ("Pink", "ff63ab"),
                ("White", "ffffff"),
            ):
                if name == "White" and "white" in modes:
                    continue
                rgb = list(bytes.fromhex(color))
                yield Control(
                    name,
                    "turn_on",
                    "rgb_color",
                    rgb,
                    state.state == "on" and a.get("rgb_color") in (rgb, tuple(rgb)),
                    color,
                )
        if flags & 4:
            yield from choices(
                "Effect", "turn_on", "effect", a.get("effect_list"), a.get("effect")
            )
    elif state.domain == "fan":
        if flags & 1:
            yield fan_speed(state)
            if number(speed := a.get("percentage")):
                if speed > 0:
                    yield Control("Slower", "decrease_speed")
                if speed < 100:
                    yield Control("Faster", "increase_speed")
        if flags & 2 and isinstance(a.get("oscillating"), bool):
            active = a["oscillating"]
            yield Control("Oscillation", "oscillate", "oscillating", not active, active)
        if flags & 4:
            yield from choices(
                "Direction",
                "set_direction",
                "direction",
                ("forward", "reverse"),
                a.get("direction"),
            )
        if flags & 8:
            yield from choices(
                "Preset",
                "set_preset_mode",
                "preset_mode",
                a.get("preset_modes"),
                a.get("preset_mode"),
            )
    elif state.domain in ("select", "input_select"):
        yield from choices(
            "Option", "select_option", "option", a.get("options"), state.state
        )
    elif state.domain in ("number", "input_number"):
        try:
            current = float(state.state)
        except ValueError:
            return
        low, high, step = a.get("min"), a.get("max"), a.get("step")
        if (
            all(number(x) for x in (current, low, high, step))
            and low <= current <= high
            and 0 < step <= high - low
            and (high - low) / step <= 1e12
        ):
            yield Control(
                "Range position", "set_value", "value", current, scale=(low, high, step)
            )
            yield Control(
                f"Set value / {low} ... {high}",
                "set_value",
                "value",
                (low, high, step),
                editor=True,
            )
            for sign in (-1, 1):
                target = round(current + sign * step, 9)
                if low <= target <= high and target != current:
                    yield Control(f"{sign * step:+g}", "set_value", "value", target)
    elif state.domain in ("scene", "script", "button", "input_button"):
        if state.domain == "scene":
            yield Control("Activate", "turn_on")
        elif state.domain == "script":
            if state.state in ("on", "off"):
                yield Control(
                    "Stop" if state.state == "on" else "Start",
                    "turn_off" if state.state == "on" else "turn_on",
                )
        else:
            yield Control("Press", "press")
    elif state.domain == "cover":
        if flags & 128:
            yield Control(
                "Slat angle",
                "set_cover_tilt_position",
                "tilt_position",
                a.get("current_tilt_position"),
                scale=(0, 100),
            )
        for flag, verb in ((16, "open"), (64, "stop"), (32, "close")):
            if flags & flag:
                yield Control(verb.capitalize() + " slats", verb + "_cover_tilt")
    elif state.domain == "water_heater":
        if flags & 8:
            if state.state == "off":
                yield Control("Turn on", "turn_on")
            else:
                yield Control("Turn off", "turn_off")
        if flags & 2:
            yield from choices(
                "Mode",
                "set_operation_mode",
                "operation_mode",
                a.get("operation_list"),
                a.get("operation_mode") or state.state,
            )
        if flags & 4 and a.get("away_mode") in ("on", "off"):
            away = a["away_mode"] == "on"
            yield Control("Away", "set_away_mode", "away_mode", not away, away)
    elif state.domain == "climate":
        if band := climate_range(state):
            low, high, step, minimum, maximum = band
            for field, label in (
                ("target_temp_low", "Lower target"),
                ("target_temp_high", "Upper target"),
            ):
                for delta in (-step, step):
                    if field == "target_temp_low":
                        pair = (round(low + delta, 3), high)
                    else:
                        pair = (low, round(high + delta, 3))
                    if minimum <= pair[0] <= pair[1] <= maximum:
                        yield Control(
                            f"{label} / {delta:+g}", "set_temperature", field, pair
                        )
        if flags & (256 if state.state == "off" else 128):
            yield (
                Control("Turn on", "turn_on")
                if state.state == "off"
                else Control("Turn off", "turn_off")
            )
        yield from choices(
            "Mode", "set_hvac_mode", "hvac_mode", a.get("hvac_modes"), state.state
        )
        for flag, label, field in (
            (16, "Preset", "preset_mode"),
            (8, "Fan", "fan_mode"),
            (32, "Swing", "swing_mode"),
            (512, "Horizontal", "swing_horizontal_mode"),
        ):
            if flags & flag:
                yield from choices(
                    label, "set_" + field, field, a.get(field + "s"), a.get(field)
                )
    elif state.domain == "media_player":
        if state.state in ("off", "standby"):
            if flags & 128:
                yield Control("Turn on", "turn_on")
            return
        if flags & 4:
            yield Control(
                "Volume",
                "volume_set",
                "volume_level",
                a.get("volume_level"),
                scale=(0, 1),
            )
        if flags & 8 and type(a.get("is_volume_muted")) is bool:
            muted = a["is_volume_muted"]
            yield Control(
                "Unmute" if muted else "Mute",
                "volume_mute",
                "is_volume_muted",
                not muted,
                muted,
            )
        track = seek_track(state)
        if not track:
            yield from track_buttons(state)
        for flag, name, service in (
            (4096, "Stop", "media_stop"),
            (1024, "Quieter", "volume_down"),
            (1024, "Louder", "volume_up"),
            (256, "Turn off", "turn_off"),
        ):
            if flags & flag:
                yield Control(name, service)
        members = a.get("group_members")
        if (
            flags & 524288
            and isinstance(members, (list, tuple))
            and len(members) > 1
            and all(isinstance(item, str) for item in members)
            and state.entity_id in members
        ):
            yield Control("Leave group", "unjoin", value=members)
        if track:
            token, position, duration, updated = track
            for delta in (-15, 15):
                yield Control(
                    f"{delta:+d} s",
                    "media_seek",
                    "seek_position",
                    (token, delta, position, duration, updated),
                )
        if flags & 32768 and type(a.get("shuffle")) is bool:
            yield Control(
                "Shuffle", "shuffle_set", "shuffle", not a["shuffle"], a["shuffle"]
            )
        if flags & 262144:
            yield from choices(
                "Repeat", "repeat_set", "repeat", ("off", "one", "all"), a.get("repeat")
            )
        if flags & 2048:
            yield from choices(
                "Source",
                "select_source",
                "source",
                a.get("source_list"),
                a.get("source"),
            )
        if flags & 65536:
            yield from choices(
                "Sound",
                "select_sound_mode",
                "sound_mode",
                a.get("sound_mode_list"),
                a.get("sound_mode"),
            )


def _exact_values(state, buttons):
    """Reuse the supported ranges; the keypad never infers capabilities."""
    attrs = state.attributes
    bounds = limits(state)
    if bounds and state.domain != "fan":
        if state.domain == "light":
            current = attrs.get("brightness")
            if number(current) and 0 <= current <= 255:
                yield Control("Brightness %", "turn_on", "brightness_pct", bounds,
                              editor=True, initial=str(round(current * 100 / 255)), unit="%")
        elif state.domain in ("cover", "valve"):
            yield Control("Position %", f"set_{state.domain}_position", "position", bounds,
                          editor=True, initial=str(round(attrs["current_position"])), unit="%")
        else:
            yield Control("Target temperature", "set_temperature", "temperature", bounds,
                          editor=True, initial=str(attrs["temperature"]), unit="deg")
    for item in buttons:
        if not item.scale or not number(item.value):
            continue
        low, high, *steps = item.scale
        if not low <= item.value <= high:
            continue
        unit = "%"
        step = item.humidity_step
        current = round(item.value)
        if item.field == "volume_level":
            high, current = 100, round(100 * item.value)
        elif item.field == "color_temp_kelvin":
            unit = "K"
        elif item.field == "percentage":
            if steps and not float(steps[0]).is_integer():
                continue
            step = int(steps[0]) if steps else 1
        elif item.field not in ("humidity", "tilt_position"):
            continue
        yield Control(item.label + " " + unit, item.service, item.field, (low, high, step),
                      editor=True, initial=str(current), unit=unit)


def options(state):
    buttons = {control.key: control for control in controls(state)}
    if state is not None and state.domain in (
        "climate", "water_heater", "light", "cover", "valve", "fan", "humidifier", "media_player"
    ) and not unavailable(state):
        editors = _exact_values(state, buttons.values())
        buttons.update({editor.key: editor for editor in editors})
    return buttons


def rows(state, clean, extra=None, *, replace=False, catalog=None, readings=()):
    buttons = {} if replace else options(state)
    if extra:
        buttons.update(extra)
    # A range fills both cells in its row on the first page.
    wide = int(bool(buttons and next(iter(buttons.values())).scale))
    pages = max(1, (len(buttons) + len(readings) + wide + 7) // 8)
    page = catalog.paginate(pages) if catalog else 0
    start = max(0, page * 8 - wide)
    stop = (page + 1) * 8 - wide
    lines = [f"?^{page} {pages}\n"] if pages > 1 else []
    for key, c in islice(buttons.items(), start, stop):
        pos = actual = -1
        low = high = 0
        if c.scale:
            low, high, *steps = c.scale
            if number(c.value) and low <= c.value <= high and high > low:
                actual = round(c.value * (100 if c.field == "volume_level" else 1))
                pos = round(1000 * (c.value - low) / (high - low))
            if steps:
                low, high = 0, 100
                actual = round(pos / 10) if pos >= 0 else -1
            if c.field == "volume_level":
                high = 100
        label = clean(c)
        spec = ""
        if c.editor:
            spec = "\t" + panel_entry.metadata(state, c)
            label = "=" + panel_entry.clipped(label, 47)
        elif label.startswith("="):
            label = " " + panel_entry.clipped(label, 47)
        lines.append(
            f"?{key}\t{label}\t{int(c.selected)}\t{c.color}\t{pos}\t{low}\t{high}\t{actual}{spec}\n"
        )
    for reading in readings[max(0, start - len(buttons)) : max(0, stop - len(buttons))]:
        lines.append(f"?-\t{reading}\t0\t-\t-1\t0\t0\t-1\n")
    progress = "" if replace else timeline(state)
    return ("?\n" + color_wheel(state) + progress + "".join(lines)).encode()

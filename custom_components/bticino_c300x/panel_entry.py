"""One editor description per visible input, without service names or credentials."""

import math
from datetime import datetime

from homeassistant.util import dt

LETTERS = "äöüÄÖÜß"


def clipped(text, limit):
    """Fit a UTF-8 field without splitting a character."""
    return text.encode()[:limit].decode("utf-8", "ignore")


def printable(value):
    return value.isprintable() and all(c.isascii() or c in LETTERS for c in value)


def command(line):
    """Keep control commands ASCII. Only the value of an editor may use UTF-8."""
    if not line.endswith(b"\n") or len(line) > 209:
        return None
    prefix, _, action = line[:-1].partition(b" ")
    if action.startswith(b"="):
        key, sep, raw = action.partition(b" ")
        if not (
            prefix.isdigit()
            and len(prefix) <= 3
            and sep
            and key.isascii()
            and len(key) == 11
        ):
            return None
        try:
            value = raw.decode()
        except UnicodeDecodeError:
            return None
        if len(value) > 96 or not printable(value):
            return None
    # Slider lines and map drags with six-digit board serials and offsets.
    elif len(line) > 48 or not line.isascii():
        return None
    return line[:-1].decode()


def _limit(value, default):
    return value if type(value) in (float, int) and math.isfinite(value) else default


def number_bounds(value: object) -> tuple[float, float, float]:
    """Use the same numeric bounds for rendering and accepting edits."""
    if not isinstance(value, tuple) or len(value) != 3:
        raise ValueError("Missing number range")
    low, high, step = value
    if (
        not all(type(v) in (float, int) and math.isfinite(v) for v in value)
        or low > high
        or step <= 0
    ):
        raise ValueError("Invalid number range")
    return low, high, step


def metadata(state, control):
    attrs = state.attributes
    field = control.field
    low: float = 1
    high: float = 96
    step: float = 0
    kind, unit, seed = "text", "", ""
    if control.service == "create_event" or field in (
        "date",
        "time",
        "datetime",
        "due_date",
        "due_datetime",
    ):
        event = control.service == "create_event"
        kind = "event_" + field if event else field.removeprefix("due_")
        when = dt.now()
        if not event:
            raw = control.initial if field.startswith("due_") else state.state
            try:
                if kind == "time":
                    when = datetime.strptime(raw[:5], "%H:%M")
                else:
                    when = datetime.fromisoformat(raw)
                    if when.tzinfo:
                        when = dt.as_local(when)
            except ValueError:
                pass
        seed = when.strftime("%Y-%m-%d %H:%M")
    elif state.domain == "todo" and field in ("rename", "description"):
        seed = control.initial
    elif state.domain in ("text", "input_text"):
        low = max(0, _limit(attrs.get("min"), 0))
        high = min(96, _limit(attrs.get("max"), 96))
        if (
            attrs.get("mode") != "password"
            and printable(state.state)
            and len(state.state) <= high
        ):
            seed = state.state
    elif control.unit or state.domain in ("input_number", "number"):
        kind = "number"
        low, high, step = number_bounds(control.value)
        seed = control.initial if control.unit else state.state
        unit = control.unit or str(attrs.get("unit_of_measurement", "")).replace(
            "°", "deg "
        )
    elif state.domain == "counter":
        kind, step, seed = "integer", 1, state.state
        low = _limit(attrs.get("minimum"), -1e15)
        high = _limit(attrs.get("maximum"), 1e15)
    elif state.domain in ("timer", "timer_list"):
        if control.service in ("start", "create_timer"):
            kind = "duration"
            duration = dt.parse_duration(str(attrs.get("duration", "")))
            seed = str(
                min(86400, max(1, int(duration.total_seconds()) if duration else 60))
            )
        else:
            kind, low, high, step, unit = "delta", -86400, 86400, 1, "s"
    elif state.domain == "siren":
        if field == "duration volume_level":
            kind = "siren"
        else:
            kind, low, high, step, unit = (
                "integer",
                1,
                3600 if field == "duration" else 100,
                1,
                "s" if field == "duration" else "%",
            )
    if not printable(seed) or len(seed) > 96:
        seed = ""
    if not unit.isascii() or not unit.isprintable():
        unit = ""
    return (
        f"{kind}|{low}|{high}|{step}|{unit[:16].encode().hex()}|{seed.encode().hex()}"
    )

"""Draw one active page off the HA event loop. Return an image and local hit boxes."""

import io
import math
import re
import textwrap
from datetime import timedelta

from homeassistant.util import dt
from PIL import Image, ImageOps

from . import panel_gauge
from .panel_conditions import condition
from .panel_drawing import (
    AXIS_SIZE,
    AXIS_WIDTH,
    MUTED,
    WHITE,
    Canvas,
    distinct,
    number,
    ticks,
)
from .panel_language import translate
from .panel_map import draw_map
from .smart_home import describe

ROMAN = ("XII", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI")


def clock(
    c,
    now,
    analog,
    *,
    twelve=False,
    hide_date=False,
    ticks="minute",
    face="plain",
    seconds=False,
    hide_border=False,
):
    def pos(r, angle):
        return (494 + r * math.sin(angle), 212 - r * math.cos(angle))

    if analog:
        c.d.ellipse(
            (298, 16, 690, 408),
            fill="#1b2635",
            outline=None if hide_border else "#36485c",
            width=4,
        )
        if face != "plain":
            for hour in range(12):
                x, y = pos(141, math.tau * hour / 12)
                c.text(x, y, ROMAN[hour] if face == "roman" else hour or 12, 21, 64)
        step = {"minute": 1, "hour": 5, "quarter": 15, "none": 0}[ticks]
        for k in range(0, 60 if step else 0, step or 1):
            a = math.tau * k / 60

            c.d.line(
                [pos(162 if k % 5 == 0 else 178, a), pos(185, a)],
                fill=WHITE,
                width=5 if k % 5 == 0 else 2,
            )
        for value, r, w, color in [
            (now.hour / 12 + now.minute / 720, 101, 12, WHITE),
            (now.minute / 60, 146 if face == "plain" else 121, 7, c.color(0)),
        ]:
            c.d.line([(494, 212), pos(r, value * math.tau)], fill=color, width=w)
        if seconds:
            c.d.line(
                [(494, 212), pos(159, math.tau * now.second / 60)],
                fill="#ff7986",
                width=3,
            )
        c.d.ellipse((484, 202, 504, 222), fill=c.color(0))
    else:
        fmt = "%I:%M" if twelve else "%H:%M"
        if seconds:
            fmt += ":%S"
        display = now.strftime(fmt + (" %p" if twelve else ""))
        size = (112 if twelve else 145) if seconds else (143 if twelve else 158)
        c.text(494, 212 if hide_date else 192, display, size)
        if hide_date:
            return
        c.text(
            494,
            333,
            now.strftime("%d.%m.%Y" if c.de else "%Y-%m-%d"),
            36,
            color=c.color(0),
        )


def calendar(c, now, offset):
    """Show the month offset months from now. The label returns to today."""
    year, month = divmod(now.year * 12 + now.month - 1 + offset, 12)
    first = now.replace(year=year, month=month + 1, day=1)
    for x, label, action in ((80, "<", "previous"), (908, ">", "next")):
        c.box((x - 55, 1, x + 55, 54), action)
        c.text(x, 27, label, 30)
    c.targets.append(((300, 0, 688, 54), "today"))
    c.text(
        494, 27, first.strftime("%m / %Y"), 31, color=c.color(0) if offset else WHITE
    )
    for i, day in enumerate(
        ("Mo Di Mi Do Fr Sa So" if c.de else "Mo Tu We Th Fr Sa Su").split()
    ):
        c.text(80 + 138 * i, 83, day, 21, color=MUTED)
    for n in range(31):
        day = first + timedelta(days=n)
        if day.month != first.month:
            break
        x = 80 + 138 * day.weekday()
        y = 139 + 51 * ((n + first.weekday()) // 7)
        if day.date() == now.date():
            c.box((x - 45, y - 22, x + 45, y + 22), color=c.color(0))
        c.text(x, y, day.day, 24)


def dimensions(kind, count, opts):
    """Keep the same grid on every subpage, including a partial last page."""
    if kind in ("conditional", "entity-filter"):
        kind = opts.get("content_layout", "entities")
    count = max(1, count)
    cols, limit = {
        "entities": (1, 6),
        "alert": (1, 6),
        "activity": (1, 6),
        "area": (2, 2),
        "vertical-stack": (1, 4),
        "horizontal-stack": (min(4, count), 1),
        "picture-glance": (min(4, count), 1),
        "glance": (min(4, count), 2),
        "gauge": (min(4, count), 2),
    }.get(kind, (3, 2))
    cols = opts.get("columns", cols)
    if "columns" in opts:
        limit = min(4, limit)
    levels = opts.get("rows", min(limit, math.ceil(count / cols)))
    return cols, levels


def cells(c, kind, rows, opts, index, offset=0):
    cols, levels = dimensions(kind, len(rows), opts)
    per = cols * levels
    h = ((362 if len(rows) > per else 424) - offset) // levels
    w = 988 // cols
    for k, item in enumerate(c.page(rows, per, index)):
        yield item, k % cols * w, offset + k // cols * h, w, h


def _dial(c, mid, cy, radius, value, opts):
    stroke = min(14, radius // 4)
    rect = (mid - radius, cy - radius, mid + radius, cy + radius)
    c.d.arc(rect, 150, 390, fill="#334458", width=stroke)
    if value is None:
        return
    low, high = opts.get("min", 0), opts.get("max", 100)

    def angle(v):
        return 150 + 240 * max(0, min(1, (v - low) / (high - low)))

    colors = {"green": c.color(1), "yellow": "#ffce71", "red": "#ff7986"}
    levels = sorted((opts[k], color) for k, color in colors.items() if k in opts)
    if opts.get("segments"):
        levels = [(level["from"], level["color"]) for level in opts["segments"]]
    color = (
        c.color(0 if "green" in opts else 1)
        if levels
        else opts.get("color", c.color(1))
    )
    pointer = opts.get("needle")
    start = 150
    for limit, shade in levels:
        if pointer:
            end = angle(limit)
            if end > start:
                c.d.arc(rect, start, end, fill=color, width=stroke)
            start = end
        elif limit > value:
            break
        color = shade
    end = 390 if pointer else angle(value)
    if end > start:
        c.d.arc(rect, start, end, fill=color, width=stroke)
    if pointer:
        # Keep the pointer clear of the value at the center.
        theta = math.radians(angle(value))
        dx, dy = math.cos(theta), math.sin(theta)

        def point(r, side):
            return mid + r * dx - side * dy, cy + r * dy + side * dx

        base = radius - stroke - 7
        c.d.polygon(
            [point(radius + 3, 0), point(base, -stroke // 2), point(base, stroke // 2)],
            fill=WHITE,
            outline="#101923",
        )


def gauges(c, rows, opts, index):
    for (slot, _, name, value, state), x, y, w, h in cells(
        c, "gauge", rows, opts, index
    ):
        c.box((x + 4, y + 4, x + w - 5, y + h - 5), slot)
        compact = h < 176
        radius = min(w // 2 - 24, h // 2 - 16 if compact else (h - 61) * 2 // 3)
        mid = x + radius + 16 if compact else x + w // 2
        cy = y + h // 2 + radius // 4 if compact else y + (h - 38) // 2 + radius // 4
        reading = number(state.state) if state else None
        _dial(c, mid, cy, radius, reading, opts)
        if reading is not None:
            if "unit" in opts:
                value = f"{state.state} {opts['unit']}".strip()
            value = panel_gauge.active(opts.get("segments", []), reading).get(
                "label", value
            )
        if compact:
            left = mid + radius + 14
            available = x + w - left - 16
            c.text(left, y + h // 2 - 15, name, 17, available, MUTED, "lm")
            c.text(left, y + h // 2 + 12, value, 22, available, WHITE, "lm")
        else:
            c.text(mid, cy, value, min(30, radius // 3), radius * 2 - 42)
            c.text(mid, y + h - 25, name, 20, w - 32, MUTED)


def stack(c, kind, rows, opts, index, data, now):
    """Draw each pinned entry as its chosen card, after an optional clock."""
    span = opts.get("hours", 6) * 3600
    items = ([None] if opts.get("clock") else []) + rows
    for row, x, y, w, h in cells(c, kind, items, opts, index):
        rect = (x + 4, y + 4, x + w - 5, y + h - 5)
        cx, cy = x + w // 2, y + h // 2
        if row is None:
            c.box(rect)
            local = dt.as_local(now)
            c.text(cx, cy, local.strftime("%H:%M"), min(72, h // 2), w - 32, c.color(0))
            continue
        slot, key, name, value, state = row
        child = opts.get("children", {}).get(key, "entity")
        color = (
            c.color(slot)
            if state and state.state not in ("unknown", "unavailable", "off")
            else MUTED
        )
        c.box(rect, None if child == "heading" else slot, color)
        if child == "heading":
            c.text(x + 22, cy, name, 26, w - 44, color, "lm")
        elif child == "history-graph":
            points = [
                (s.last_updated.timestamp(), number(s.state)) for s in data.get(key, [])
            ]
            if state:
                points.append((now.timestamp(), number(state.state)))
            values = [v for _, v in points if v is not None]
            c.reading(cx, y + 24, name, value, 18, w - 36)
            if values:
                lo, hi = min(values), max(values)
                line = []
                for t, v in points:
                    if v is None:
                        line = []
                        continue
                    px = (
                        x
                        + 18
                        + (w - 36) * max(0, min(1, 1 + (t - now.timestamp()) / span))
                    )
                    py = y + 42 + (h - 60) * ((hi - v) / (hi - lo) if hi > lo else 0.5)
                    line.append((px, py))
                    if len(line) > 1:
                        c.d.line(line[-2:], color, 3)
                    else:
                        c.d.ellipse((px - 2, py - 2, px + 2, py + 2), fill=color)
        elif child == "gauge":
            radius = min((w - 52) // 2, (h - 42) // 2, 94)
            scale = opts.get("scales", {}).get(key, {})
            _dial(c, cx, cy, radius, number(state.state) if state else None, scale)
            c.reading(cx, y + h - 23, name, value, 18, w - 32)
        elif child == "button":
            c.d.rounded_rectangle(
                (x + 14, y + 14, x + w - 15, y + h - 15), 18, fill=color
            )
            c.text(cx, cy, name, 22, w - 48, "#101923")
        else:
            c.text(cx, cy - 16, name, 19, w - 28, MUTED)
            c.text(cx, cy + 13, value, 24, w - 28, color)


def picture_glance(c, rows, background, index):
    """Up to four live values along the lower edge of an image."""
    if background:
        img = ImageOps.contain(background, (988, 424))
        c.im.paste(img, ((988 - img.width) // 2, (424 - img.height) // 2))
    items = c.page(rows, 4, index)
    width = 988 // len(items)
    bottom = 354 if len(rows) > 4 else 418
    for i, (slot, _, name, value, _) in enumerate(items):
        x = i * width
        c.box((x + 5, bottom - 76, x + width - 6, bottom), slot, c.color(i))
        c.text(x + width // 2, bottom - 51, name, 18, width - 32, MUTED)
        c.text(x + width // 2, bottom - 22, value, 21, width - 32)


def glance(c, opts, state, name, value, color, x, y, w, h):
    """Keep the symbol and requested text centred even on dense grids."""
    labels = []
    if opts.get("show_name", True):
        labels.append((name, 18, MUTED))
    if opts.get("show_state", True):
        labels.append((value, 23, WHITE))
    mid = x + w // 2
    cy = y + h // 2
    width = w - 24
    anchor = "mm"
    if opts.get("show_icon", True):
        side = h < 170 and labels
        cx = x + 36 if side else mid
        iy = cy if side else cy - 16 * len(labels)
        if side:
            mid = x + 68
            width = w - 86
            anchor = "lm"
        elif labels:
            cy += 32
        domain = state.domain if state else ""
        if domain == "light":
            c.d.ellipse((cx - 13, iy - 17, cx + 13, iy + 9), fill=color)
            c.d.rounded_rectangle((cx - 7, iy + 6, cx + 7, iy + 13), 2, fill=color)
            c.d.line((cx - 4, iy + 17, cx + 4, iy + 17), fill=color, width=3)
        elif domain in ("input_boolean", "switch"):
            c.d.rounded_rectangle((cx - 20, iy - 12, cx + 20, iy + 12), 12, fill=color)
            dot = cx + (8 if state.state == "on" else -8)
            c.d.ellipse((dot - 8, iy - 8, dot + 8, iy + 8), fill="#1b2635")
        elif state and state.attributes.get("device_class") == "battery":
            c.d.rounded_rectangle(
                (cx - 10, iy - 15, cx + 10, iy + 16), 3, outline=color, width=3
            )
            c.d.line((cx - 4, iy - 18, cx + 4, iy - 18), fill=color, width=3)
            level = number(state.state)
            if level and level > 0:
                c.d.rectangle(
                    (cx - 5, iy + 11 - round(min(100, level) * 0.22), cx + 5, iy + 11),
                    fill=color,
                )
        elif (
            domain in ("climate", "water_heater")
            or state
            and state.attributes.get("device_class") == "temperature"
        ):
            c.d.rounded_rectangle(
                (cx - 5, iy - 18, cx + 5, iy + 9), 5, outline=color, width=3
            )
            c.d.ellipse((cx - 9, iy, cx + 9, iy + 18), fill=color)
            c.d.line((cx, iy - 6, cx, iy + 6), fill=color, width=3)
        else:
            c.d.ellipse((cx - 19, iy - 19, cx + 19, iy + 19), fill=color)
            c.text(cx, iy, name[:1].upper(), 20, 34, "#1b2635")
    for n, (label, size, shade) in enumerate(labels):
        c.text(
            mid, cy + 28 * n - 14 * (len(labels) - 1), label, size, width, shade, anchor
        )


def lists(c, kind, rows, opts, index):
    if kind == "alert":
        rows = [
            r
            for r in rows
            if r[4]
            and r[4].state in ("on", "active", "problem", "triggered", "notifying")
        ]
        if not rows:
            c.message("Keine Warnungen" if c.de else "No alerts")
            return
    offset = 0
    if kind == "area":
        available = [
            r[4] for r in rows if r[4] and r[4].state not in ("unknown", "unavailable")
        ]
        lights = sum(s.domain == "light" and s.state == "on" for s in available)
        opened = sum(
            s.state == "open" and s.domain in ("cover", "valve") for s in available
        )
        for n, (name, value) in enumerate(
            [
                (
                    "Verfügbar" if c.de else "Available",
                    f"{len(available)} / {len(rows)}",
                ),
                ("Lichter an" if c.de else "Lights on", lights),
                ("Offen" if c.de else "Open", opened),
            ]
        ):
            c.text(164 + 330 * n, 34, f"{name}   {value}", 22, 303, c.color(n))
        offset = 67
    for (slot, key, name, value, state), x, y, w, h in cells(
        c, kind, rows, opts, index, offset
    ):
        color = (
            "#ff8589"
            if kind == "alert"
            else MUTED
            if not state or state.state in ("off", "unavailable", "unknown")
            else c.color(slot)
        )
        c.box((x + 4, y + 4, x + w - 5, y + h - 5), slot, color)
        if (
            kind == "area"
            and key in opts.get("area_controls", [])
            and state
            and "power" in describe(state)[1]
        ):
            on = state.state == "on"
            cx, cy = x + w - 48, y + h // 2
            c.d.rounded_rectangle(
                (cx - 26, cy - 15, cx + 26, cy + 15),
                15,
                fill=c.color(slot) if on else "#586575",
            )
            dot = cx + (11 if on else -11)
            c.d.ellipse(
                (dot - 11, cy - 11, dot + 11, cy + 11), fill="#132234" if on else WHITE
            )
            c.targets.append(
                ((cx - 34, cy - 25, cx + 34, cy + 25), ("power", slot, state.state))
            )
            c.text(x + 19, cy - 13, name, 18, w - 112, MUTED, "lm")
            c.text(x + 19, cy + 12, value, 20, w - 112, color, "lm")
        elif kind == "glance":
            glance(c, opts, state, name, value, color, x, y, w, h)
        elif w == 988:
            c.text(x + 25, y + h // 2, name, 23, 520, anchor="lm")
            c.text(x + w - 25, y + h // 2, value, 24, 390, color, "rm")
        elif h < 116:
            c.text(x + w // 2, y + h // 2 - 14, name, 17, w - 32, MUTED)
            c.text(x + w // 2, y + h // 2 + 12, value, 22, w - 32, color)
        else:
            c.text(x + w // 2, y + h // 2 - 23, name, 21, w - 32, MUTED)
            c.text(x + w // 2, y + h // 2 + 21, value, 30, w - 32, color)


def statistic(c, rows, opts, data, index, end):
    """One value per entity over the completed hours before end."""
    aggregate = opts.get("aggregate", "mean")
    hours = opts.get("hours", 24)
    start = end.timestamp() - hours * 3600
    values = []
    for slot, key, name, _, state in rows:
        since = start - 3600 if aggregate == "change" else start
        samples = [
            item
            for item in data.get(key, [])
            if since <= item["start"] < start + hours * 3600
        ]
        field = "sum" if aggregate == "change" else aggregate
        nums = [v for item in samples if (v := number(item.get(field))) is not None]
        value = "—"
        # A difference needs the sums at both ends of the span.
        if nums and (
            aggregate != "change"
            or (
                len(nums) > 1
                and samples[0]["start"] == since
                and samples[-1]["start"] == start + (hours - 1) * 3600
                and number(samples[0].get("sum")) is not None
                and number(samples[-1].get("sum")) is not None
            )
        ):
            result = {
                "max": max,
                "min": min,
                "mean": lambda a: sum(a) / len(a),
                "change": lambda a: a[-1] - a[0],
            }[aggregate](nums)
            unit = state.attributes.get("unit_of_measurement", "") if state else ""
            value = f"{result:.5g} {unit}".strip()
        names = {"max": "Max", "min": "Min", "mean": "Ø", "change": "Δ"}
        values.append(
            (slot, key, f"{name} · {names[aggregate]} {hours} h", value, state)
        )
    lists(c, "grid", values, {}, index)


def fit_background(background: bytes) -> Image.Image:
    """Keep only the display-sized pixels for the active page."""
    with Image.open(io.BytesIO(background)) as img:
        if img.width * img.height > 16_777_216:
            raise ValueError
        fitted = ImageOps.contain(ImageOps.exif_transpose(img), (988, 424))
        return fitted.convert("RGB")


def elements(c, rows, opts, background):
    if not background:
        c.message("Bild fehlt" if c.de else "Missing image")
        return
    img = background
    left, top = (988 - img.width) // 2, (424 - img.height) // 2
    c.im.paste(img, (left, top))
    for n, (slot, key, name, value, _) in enumerate(rows):
        if pair := opts.get("positions", {}).get(key):
            x = max(100, min(887, round(left + pair[0] * img.width / 100)))
            y = max(38, min(385, round(top + pair[1] * img.height / 100)))
        else:
            # Fit an unconfigured grid to the canvas even on narrow floor plans.
            x, y = 123 + 247 * (n % 4), 106 + 212 * (n // 4)
        c.box((x - 98, y - 36, x + 98, y + 36), slot, c.color(n))
        c.text(x, y - 14, name, 16, 180, MUTED)
        c.text(x, y + 13, value, 20, 180)


MARKDOWN_VALUE = re.compile(
    r"""\{\{\s*states\(\s*['"]([a-z0-9_]+\.[a-z0-9_]+)['"]\s*\)\s*\}\}|\{([a-z0-9_]+\.[a-z0-9_]+)\}"""
)


def markdown(c, rows, opts, index):
    """Literal substitutions only: no template is evaluated."""
    values = {key: value for _, key, _, value, _ in rows}
    states = {
        key: str(state.state) if state else "unknown" for _, key, _, _, state in rows
    }
    content = MARKDOWN_VALUE.sub(
        lambda m: states.get(m[1], "—") if m[1] else values.get(m[2], "—"),
        opts["content"],
    )
    lines = []
    for line in content.splitlines():
        heading = line.startswith("#")
        size = 29 if heading else 22
        for chunk in textwrap.wrap(
            line.lstrip("# ").replace("**", "").replace("- ", "> ", 1),
            width=52 if heading else 68,
        ) or [""]:
            lines.append((chunk, size))
    for n, (label, size) in enumerate(c.page(lines, 8, index)):
        c.text(
            25, 27 + n * 45, label, size, 935, c.color(0) if size == 29 else WHITE, "lm"
        )


def _state_bands(c, bands, project, end, height):
    colors = {}
    for n, (slot, name, points) in enumerate(bands):
        top = 376 - (len(bands) - n) * height
        mid = top + height // 2
        c.box((3, top, 239, top + height - 4), slot)
        c.text(121, mid, name, 17, 218)
        for (t, value), (stop, _) in zip(
            points, [*points[1:], (end, None)], strict=True
        ):
            left, right = project(t), project(stop)
            if value in ("unknown", "unavailable") or right <= left:
                continue
            color = (
                MUTED
                if value == "off"
                else c.color(colors.setdefault(value, len(colors)))
            )
            c.d.rectangle((left, top, right, top + height - 4), fill=color)
            if right - left > 48:
                label = value.replace("_", " ")
                label = label[:1].upper() + label[1:]
                c.text(
                    (left + right) // 2,
                    mid,
                    translate(label) if c.de else label,
                    16,
                    right - left - 8,
                    "#132234",
                )


def hourly_points(samples, field, start, end):
    """Only difference consecutive counter samples. Leave missing hours empty."""
    previous = None
    for item in samples:
        stamp = item["start"]
        value = number(item.get("sum" if field == "change" else field))
        if field == "auto":
            value = number(
                item.get("mean") if item.get("mean") is not None else item.get("sum")
            )
        if field == "change":
            current = value
            value = (
                current - previous[1]
                if current is not None and previous and previous[0] == stamp - 3600
                else None
            )
            previous = (stamp, current) if current is not None else None
        if start <= stamp < end:
            yield stamp, value


def graph(c, kind, rows, data, now, opts):
    series, bands = [], []
    stats = kind == "statistics-graph"
    bars = stats and opts.get("bars")
    end = now.timestamp()
    start = end - 3600 * opts.get("hours", 24 if stats else 6)
    for slot, key, name, _, state in rows:
        pts = []
        if stats:
            pts = list(
                hourly_points(
                    data.get(key, ()), opts.get("aggregate", "auto"), start, end
                )
            )
        else:
            if key.startswith(("text.", "input_text.")):
                continue
            points = []
            for item in [*data.get(key, ()), state]:
                if item and (not points or points[-1][1] != item.state):
                    points.append(
                        (max(start, item.last_updated.timestamp()), item.state)
                    )
            if any(
                number(value) is None and value not in ("unknown", "unavailable")
                for _, value in points
            ):
                bands.append((slot, name, points))
                continue
            pts = [(t, number(value)) for t, value in points]
            if pts and pts[-1][1] is not None:
                pts.append((end, pts[-1][1]))
        if any(v is not None for _, v in pts):
            series.append((slot, name, pts))
    if not series and not bands:
        c.message()
        return
    # Keep the legend chips apart when long names share a device name.
    names = iter(distinct([name for _, name, _ in series + bands], 17, 218))
    series = [(slot, next(names), pts) for slot, _, pts in series]
    bands = [(slot, next(names), pts) for slot, _, pts in bands]

    left = 246 if bands else 96

    def project(t):
        return left + (956 - left) * max(0, min(1, (t - start) / (end - start)))

    band_height = 36 if series else min(72, 352 // len(bands))
    if bands:
        _state_bands(c, bands, project, end, band_height)
    for i in range(5):
        t = start + (end - start) * i / 4
        c.text(
            project(t),
            401,
            dt.as_local(dt.utc_from_timestamp(t)).strftime("%H:%M"),
            17,
        )
    if not series:
        return
    values = [v for _, _, pts in series for _, v in pts if v is not None]
    lo, hi = min(values), max(values)
    if bars:
        lo, hi = min(0, lo), max(0, hi)
    axis = ticks(lo, hi)
    hi, lo = axis[0][0], axis[-1][0]
    top = 45 * math.ceil(len(series) / 4) + 20
    height = 362 - top - band_height * len(bands)
    for i, (_, label) in enumerate(axis):
        y = top + i * height / (len(axis) - 1)
        c.d.line((left, y, 958, y), fill="#324256")
        c.text(left - 13, y, label, AXIS_SIZE, AXIS_WIDTH, MUTED, "rm")
    for n, (slot, name, pts) in enumerate(series):
        x, y = n % 4 * 246, n // 4 * 45
        c.box((x + 3, y + 1, x + 239, y + 43), slot, c.color(n))
        c.text(x + 121, y + 22, name, 17, 220)
        prev = None
        for t, v in pts:
            if v is None:
                prev = None
                continue
            x, y = (
                project(t),
                top + height * ((hi - v) / (hi - lo) if hi != lo else 0.5),
            )
            if bars:
                width = (project(t + 3600) - x) / len(series)
                x += n * width
                baseline = top + height * (hi / (hi - lo) if hi != lo else 1)
                c.d.rectangle(
                    (x + 1, min(y, baseline), x + width - 1, max(y, baseline)),
                    fill=c.color(n),
                )
                continue
            if prev and (not stats or t - prev[0] <= 3600):
                c.d.line((prev[1], prev[2], x, y), fill=c.color(n), width=4)
            c.d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=c.color(n))
            prev = (t, x, y)


def distribution(c, rows, energy):
    values = [number(s.state) if s else None for *_, s in rows]
    total = sum(abs(v or 0) for v in values)
    units = {r[4].attributes.get("unit_of_measurement", "") for r in rows if r[4]}
    if None in values or len(units) > 1:
        c.message(
            ("Einheiten prüfen" if c.de else "Check units") if len(units) > 1 else None
        )
        return
    start = -90
    for i, ((slot, _, name, value, _), v) in enumerate(zip(rows, values, strict=True)):
        amount = abs(v) / total if total else 0
        if amount:
            c.d.arc(
                (38, 34, 394, 390),
                start,
                start + amount * 360,
                fill=c.color(i),
                width=38,
            )
        start += amount * 360
        y = i * 52 + 6
        c.box((425, y, 985, y + 47), slot, c.color(i))
        c.text(444, y + 23, name, 19, 255, anchor="lm")
        c.text(964, y + 23, f"{value}   {amount:.0%}", 20, 236, c.color(i), "rm")
    c.text(
        216,
        189,
        ("Gesamt" if c.de else "Total")
        if not energy
        else ("Bilanz" if c.de else "Balance"),
        21,
        255,
        MUTED,
    )
    net = sum(v or 0 for v in values) if energy else total
    c.text(216, 233, f"{net:.5g} {next(iter(units), '')}", 29, 254)


def selection(c, rows, opts, index, now):
    """Rows that passed a page condition or a filter, in the chosen layout."""
    layout = opts.get("content_layout", "entities")
    if layout == "gauge":
        gauges(c, rows, opts, index)
    elif layout in ("grid", "horizontal-stack", "vertical-stack"):
        stack(c, layout, rows, opts, index, {}, now)
    else:
        lists(c, layout, rows, opts, index)


def render(kind, opts, rows, now, de, data, background, root, zoom, pan, index):
    c = Canvas(de)
    if kind == "clock":
        if name := opts.get("time_zone"):
            zone = dt.get_time_zone(name)
            if zone is None:
                raise ValueError("Invalid clock time zone")
            now = now.astimezone(zone)
        clock(
            c,
            now,
            opts.get("analog", False),
            seconds=opts.get("seconds", False),
            twelve=opts.get("twelve", False),
            hide_date=opts.get("hide_date", False),
            ticks=opts.get("ticks", "minute"),
            face=opts.get("face", "plain"),
            hide_border=opts.get("hide_border", False),
        )
    elif kind == "date":
        calendar(c, now, index)
    elif kind == "markdown":
        markdown(c, rows, opts, index)
    elif not rows and not opts.get("clock"):
        c.message()
    elif kind in ("grid", "horizontal-stack", "vertical-stack"):
        stack(c, kind, rows, opts, index, data, now)
    elif kind == "entity-filter":
        matches = [row for row in rows if condition(opts, row[4])]
        if matches:
            selection(c, matches, opts, index, now)
        else:
            c.message("Keine Treffer" if de else "No matches")
    elif kind == "picture-elements":
        elements(c, rows, opts, background)
    elif kind == "picture-glance":
        picture_glance(c, rows, background, index)
    elif kind == "map":
        draw_map(c, opts, rows, data, root, zoom, pan)
    elif kind == "gauge":
        gauges(c, rows, opts, index)
    elif kind in ("history-graph", "statistics-graph"):
        graph(c, kind, rows, data, now, opts)
    elif kind == "statistic":
        statistic(c, rows, opts, data, index, now)
    elif kind == "activity":
        entries = []
        for slot, key, name, _, state in rows:
            for item in data.get(key, ()):
                if item.attributes.get("mode") == "password" or state is None:
                    continue
                entries.append((item.last_updated, slot, name, item.state))
        if not entries:
            c.message()
        else:
            for (when, slot, name, value), x, y, w, h in cells(
                c, kind, sorted(entries, reverse=True), opts, index
            ):
                c.box((x + 4, y + 4, x + w - 5, y + h - 5), slot)
                time = dt.as_local(when).strftime("%H:%M")
                mid = y + h // 2
                if w == 988:
                    c.text(23, mid, time, 20, 110, c.color(0), "lm")
                    c.text(150, mid, name, 21, 420, anchor="lm")
                    c.text(955, mid, value, 21, 355, MUTED, "rm")
                else:
                    c.text(x + 16, mid - 15, time, 17, 54, c.color(0), "lm")
                    c.text(x + 78, mid - 15, name, 17, w - 94, MUTED, "lm")
                    c.text(x + 16, mid + 13, value, 21, w - 32, anchor="lm")
    elif kind in ("distribution", "energy"):
        distribution(c, rows, kind == "energy")
    elif kind == "conditional":
        states = {row[1]: row[4] for row in rows}
        if condition(opts, states.get(opts.get("entity")), states):
            selection(c, rows, opts, index, now)
        else:
            c.message("Bedingung nicht erfüllt" if de else "Condition not met")
    else:
        lists(c, kind, rows, opts, index)
    buffer = io.BytesIO()
    c.im.save(buffer, format="JPEG", quality=89, subsampling=0)
    return buffer.getvalue(), c.targets

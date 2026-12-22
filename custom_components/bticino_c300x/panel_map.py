"""Web Mercator map with optional XYZ tiles."""

import math
from io import BytesIO
from pathlib import Path

from PIL import Image


class MapTargets(list):
    """Touch areas with the zoom reference of their rendered frame."""

    def __init__(self, base):
        super().__init__()
        self.base_zoom = base


def point(state):
    if not state or state.state in ("unavailable", "unknown"):
        return None
    try:
        lat = float(state.attributes["latitude"])
        lon = float(state.attributes["longitude"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not -85.05113 <= lat <= 85.05113 or not -180 <= lon <= 180:
        return None
    return (
        (lon + 180) / 360,
        (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2,
    )


def viewport(opts, rows, history, zoom, pan):
    points = [(r, p) for r in rows if (p := point(r[4]))]
    if not points:
        return
    anchor = points[0][1][0]

    def wrap(x):
        return anchor + (x - anchor + 0.5) % 1 - 0.5

    paths = {key: history.get(key, ()) for (_, key, *_), _ in points}
    coords = [p for _, p in points] + [p for path in paths.values() for p in path]
    xs = [wrap(p[0]) for p in coords]
    ys = [p[1] for p in coords]
    fit = int(
        math.log2(
            min(760 / max(1e-8, max(xs) - min(xs)), 292 / max(1e-8, max(ys) - min(ys)))
            / 256
        )
    )
    base = max(1, min(fit, opts.get("zoom", 16)))
    z = max(1, min(19, base + zoom))
    # Keep zoom limits tied to this frame as the group of markers changes.
    scale = 256 * (1 << z)
    cx = scale * (min(xs) + max(xs)) / 2 - 460 + pan[0]
    cy = scale * (min(ys) + max(ys)) / 2 - 212 + pan[1]

    return points, paths, wrap, base, z, scale, cx, cy


def tiles(z, cx, cy):
    for i in range(math.floor(cx / 256), math.floor((cx + 987) / 256) + 1):
        for j in range(math.floor(cy / 256), math.floor((cy + 423) / 256) + 1):
            yield (z, i % (1 << z), j), round(256 * i - cx), round(256 * j - cy)


def paste(canvas, root, key, x, y):
    z, i, j = key
    if not root or not 0 <= j < 1 << z:
        return False
    try:
        if isinstance(root, dict):
            if key not in root:
                return False
            source = BytesIO(root[key])
        else:
            source = Path(root) / str(z) / str(i) / f"{j}.png"
            if not (
                source.is_file()
                and source.resolve().is_relative_to(Path(root).resolve())
                and source.stat().st_size <= 1048576
            ):
                return False
        with Image.open(source, formats=("PNG",)) as img:
            if img.size == (256, 256):
                canvas.paste(img.convert("RGB"), (x, y))
                return True
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return False


def draw_map(c, opts, rows, history, root, zoom, pan):
    light = opts.get("light")
    c.d.rectangle((0, 0, 987, 423), fill="#dce8f0" if light else "#192c3b")
    view = viewport(opts, rows, history, zoom, pan)
    if not view:
        c.message("Keine Position" if c.de else "No location")
        return
    points, paths, wrap, base, z, scale, cx, cy = view
    c.targets = MapTargets(base)

    def xy(p):
        return round(scale * wrap(p[0]) - cx), round(scale * p[1] - cy)

    loaded = False
    for key, x, y in tiles(z, cx, cy):
        if paste(c.im, root, key, x, y):
            loaded = True
            continue
        for k in range(0, 256, 64):
            line = "#c0d2df" if light else "#233d50"
            c.d.line((x + k, y, x + k, y + 256), fill=line)
            c.d.line((x, y + k, x + 256, y + k), fill=line)
    labels = []
    for n, ((slot, key, name, _value, state), p) in enumerate(points):
        color = c.color(n)
        x, y = xy(p)
        route = [xy(q) for q in paths[key]] + [(x, y)]
        if len(route) > 1:
            c.d.line(route, fill=color, width=4)
        radius = state.attributes.get(
            "radius" if state.domain == "zone" else "gps_accuracy"
        )
        if type(radius) in (float, int) and 0 < radius < 1e6:
            r = min(
                1400,
                round(
                    radius
                    * scale
                    / (
                        40075017
                        * math.cos(math.radians(float(state.attributes["latitude"])))
                    )
                ),
            )
            c.d.ellipse((x - r, y - r, x + r, y + r), outline=color, width=2)
        if not 0 <= x < 916 or not 0 <= y < 424:
            continue
        c.d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=color, outline="white", width=2)
        a = max(4, min(748, x - 76))
        b = min(340, max(5, y - 55))
        positions = [
            (a, b),
            *(
                (left, top)
                for left in (4, 188, 372, 556, 748)
                for top in range(5, 341, 47)
            ),
        ]
        a, b = min(
            (
                (left, top)
                for left, top in positions
                if all(
                    abs(left - ox) > 158 or abs(top - oy) > 40 for ox, oy, *_ in labels
                )
            ),
            key=lambda pair: (pair[0] - a) ** 2 + (pair[1] - b) ** 2,
        )
        labels.append((a, b, slot, name, color))
        c.d.line((x, y, a + 76, b + 19), fill=color, width=2)
    for a, b, slot, name, color in labels:
        c.box((a, b, a + 154, b + 38), slot, color)
        c.text(a + 77, b + 19, name, 17, 144)
    for n, (label, action) in enumerate(
        [
            ("+", "+"),
            ("-", "-"),
            ("Fit", "reset"),
            ("↑", (0, -144)),
            ("←", (-220, 0)),
            ("→", (220, 0)),
            ("↓", (0, 144)),
        ]
    ):
        y = 6 + 58 * n
        c.box((922, y, 981, y + 52), action)
        if isinstance(action, tuple):
            dx, dy = (0 if v == 0 else 1 if v > 0 else -1 for v in action)
            x, mid = 951, y + 26
            tip = (x + dx * 12, mid + dy * 12)
            c.d.line([(x - dx * 12, mid - dy * 12), tip], fill="white", width=3)
            for sign in (-1, 1):
                c.d.line(
                    [tip, (x + dx * 2 + sign * dy * 10, mid + dy * 2 + sign * dx * 10)],
                    fill="white",
                    width=3,
                )
        else:
            c.text(951, y + 26, "Alle" if c.de and action == "reset" else label, 21)
    caption = (
        opts.get("attribution")
        if loaded
        else ("Positionsraster" if c.de else "Location grid")
    )
    if isinstance(root, dict):
        caption = (
            "© OpenStreetMap contributors · openstreetmap.org/copyright"
            if loaded
            else ("Straßenkarte nicht verfügbar" if c.de else "Street map unavailable")
        )
    c.box((6, 383, 911, 420))
    c.text(22, 401, caption, 16, 812, anchor="lm")
    c.text(871, 401, f"Z{z}", 16, 60)

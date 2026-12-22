"""Shared drawing primitives for native dashboard cards."""

import math
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from PIL import Image, ImageDraw, ImageFont

Item = TypeVar("Item")
Rect = tuple[int, int, int, int]
Action = int | str

PALETTE = (
    "#68d6fa",
    "#79dfb3",
    "#ffbb78",
    "#beabff",
    "#f88d9b",
    "#efd96c",
    "#76aaff",
    "#cd91be",
)
WHITE = "#edf5fd"
MUTED = "#afc1d5"


@lru_cache(maxsize=1)
def system_font() -> str | None:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    ):
        if Path(path).is_file():
            return path
    return None


@lru_cache(maxsize=24)
def font(size: int) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, bool]:
    if path := system_font():
        try:
            return ImageFont.truetype(path, size), True
        except OSError:
            pass
    return ImageFont.load_default(size), False


LATIN = str.maketrans(
    {
        "ß": "ss",
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "Ä": "Ae",
        "Ö": "Oe",
        "Ü": "Ue",
        "µ": "u",
        "€": "EUR",
        "©": "(c)",
        "·": "-",
        "–": "-",
        "°": " deg ",
    }
)


def latin_label(text: str) -> str:
    """Keep unit symbols legible on systems with only Pillow's basic font."""
    normalized = unicodedata.normalize("NFKD", text.translate(LATIN))
    return normalized.encode("ascii", "ignore").decode().replace(" deg ", "°") or "-"


def number(value: str | float | None) -> float | None:
    if value is None:
        return None
    try:
        n = float(value)
        if abs(n) < 1e18:
            return n
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def fit(label: object, size: int, width: float) -> str:
    """Shorten a label with "..." to the width it is drawn in."""
    text = " ".join(str(label).split())[:160]
    f, unicode_font = font(size)
    if not unicode_font and not text.isascii():
        text = latin_label(text)
    if f.getlength(text) > width:
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if f.getlength(text[:mid] + "...") <= width:
                lo = mid
            else:
                hi = mid - 1
        text = text[:lo] + "..."
    return text


def distinct(names: list[str], size: int, width: float) -> list[str]:
    """Drop the leading words all names share, such as their device name,
    when a name would not fit; every name keeps at least one word."""
    words = [str(name).split() for name in names]
    f = font(size)[0]
    if len(words) < 2 or all(f.getlength(" ".join(w)) <= width for w in words):
        return names
    common = 0
    while (
        all(len(w) > common + 1 for w in words) and len({w[common] for w in words}) == 1
    ):
        common += 1
    return [
        " ".join(w[common:]) if common else n for w, n in zip(words, names, strict=True)
    ]


# Font size and width of the value labels beside a graph.
AXIS_SIZE, AXIS_WIDTH = 15, 79


def ticks(lo: float, hi: float) -> list[tuple[float, str]]:
    """Round axis values from at most five steps of 1, 2 or 5 times a power
    of ten that cover lo..hi, highest first."""
    if hi == lo:
        lo, hi = lo - 1, hi + 1
    base = 10 ** math.floor(math.log10((hi - lo) / 5))
    for factor in (1, 2, 5, 10, 20):
        step = base * factor
        low = math.floor(lo / step + 1e-9)
        high = math.ceil(hi / step - 1e-9)
        if high - low <= 5:
            break
    def labels(scale: float, suffix: str) -> list[tuple[float, str]]:
        digits = max(0, -math.floor(math.log10(step / scale) + 1e-9))
        return [
            (n * step, f"{round(n * step / scale, digits) + 0.0:.{digits}f}{suffix if n else ''}")
            for n in range(high, low - 1, -1)
        ]

    plain = labels(1.0, "")
    if all(fit(label, AXIS_SIZE, AXIS_WIDTH) == label for _, label in plain):
        return plain
    # Too wide beside the graph: thousands, millions, billions or trillions,
    # with the decimals the step needs, so the labels still differ.
    top = max(abs(lo), abs(hi))
    scale, suffix = next(
        ((10.0**power, unit) for power, unit in ((12, "T"), (9, "G"), (6, "M"), (3, "k"))
         if top >= 10.0**power),
        (1.0, ""),
    )
    if scale == 1.0:
        # Tiny values: four significant digits, as before.
        return [(value, f"{value:.4g}") for value, _ in plain]
    return labels(scale, suffix)


class Canvas:
    def __init__(self, de: bool) -> None:
        self.de = de
        self.im = Image.new("RGB", (988, 424), "#0e1219")
        self.d = ImageDraw.Draw(self.im)
        self.targets: list[tuple[Rect, Action]] = []

    def color(self, n: int) -> str:
        return PALETTE[n % len(PALETTE)]

    def box(
        self, rect: Rect, action: Action | None = None, color: str = "#36485c"
    ) -> None:
        self.d.rounded_rectangle(rect, 16, fill="#1b2635", outline=color, width=2)
        if action is not None:
            self.targets.append((rect, action))

    def text(
        self,
        x: float,
        y: float,
        label: object,
        size: int = 22,
        width: float = 880,
        color: str = WHITE,
        anchor: str = "mm",
    ) -> None:
        self.d.text(
            (x, y),
            fit(label, size, width),
            font=font(size)[0],
            anchor=anchor,
            fill=color,
        )

    def reading(
        self, x: float, y: float, name: str, value: str, size: int, width: float
    ) -> None:
        """Draw "name · value", shortening the name so the value stays whole."""
        f = font(size)[0]
        tail = fit(f"· {value}", size, width)
        head = fit(name, size, width - f.getlength(" " + tail))
        self.d.text((x, y), f"{head} {tail}", font=f, anchor="mm", fill=WHITE)

    def message(self, msg: str | None = None) -> None:
        self.box((208, 168, 780, 256))
        self.text(494, 212, msg or ("Keine Daten" if self.de else "No data"), 24, 550)

    def page(self, items: list[Item], count: int, index: int) -> list[Item]:
        pages = math.ceil(len(items) / count)
        if pages <= 1:
            return items
        i = index % pages
        for x, label, action in [(8, "<", "prev"), (882, ">", "next")]:
            self.box((x, 369, x + 96, 421), action)
            self.text(x + 48, 394, label)
        self.text(494, 394, f"{i + 1} / {pages}")
        return items[i * count : (i + 1) * count]

"""Normalize dashboard thresholds once for tile and full-page gauges."""

from typing import Any

from homeassistant.helpers import selector as sel
from PIL import ImageColor

COLORS = dict(
    zip(
        [
            "primary",
            "red",
            "pink",
            "purple",
            "deep-purple",
            "indigo",
            "blue",
            "light-blue",
            "cyan",
            "teal",
            "green",
            "light-green",
            "lime",
            "yellow",
            "amber",
            "orange",
            "deep-orange",
            "brown",
            "grey",
            "blue-grey",
            "black",
            "white",
        ],
        [
            "03a9f4",
            "f44336",
            "e91e63",
            "9c27b0",
            "673ab7",
            "3f51b5",
            "2196f3",
            "03a9f4",
            "00bcd4",
            "009688",
            "4caf50",
            "8bc34a",
            "cddc39",
            "ffeb3b",
            "ffc107",
            "ff9800",
            "ff5722",
            "795548",
            "9e9e9e",
            "607d8b",
            "000000",
            "ffffff",
        ],
        strict=True,
    )
)
MAX_LEVELS = 16
SEVERITY = {"green": "#4caf50", "yellow": "#ffeb3b", "red": "#f44336"}


def selector() -> sel.ObjectSelector:
    return sel.ObjectSelector(
        sel.ObjectSelectorConfig(
            multiple=True,
            label_field="color",
            translation_key="panel_segment",
            fields={
                "from": {
                    "selector": sel.NumberSelector(
                        sel.NumberSelectorConfig(
                            min=-1e12,
                            max=1e12,
                            step="any",
                            mode=sel.NumberSelectorMode.BOX,
                        )
                    ),
                    "required": True,
                },
                "label": {"selector": sel.TextSelector(), "required": False},
                "color": {"selector": sel.TextSelector(), "required": True},
            },
        )
    )


def child_scale(style: dict[str, Any]) -> dict[str, Any]:
    """Pass only drawing options to a nested gauge. The tile supplies its text."""
    scale: dict[str, Any] = {
        key: style[key] for key in ("min", "max", "segments", "needle") if key in style
    }
    if color := style.get("color"):
        scale["color"] = "#" + COLORS[color] if color in COLORS else color
    return scale


def opaque(value: object) -> str:
    """Resolve named theme accents and opaque colors into the panel palette."""
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        raise ValueError
    name = value.strip()
    rgb = ImageColor.getrgb(
        "#" + COLORS[name]
        if name in COLORS and name not in ImageColor.colormap
        else name
    )
    if len(rgb) != 3 or any(not 0 <= channel <= 255 for channel in rgb):
        raise ValueError
    return "#" + bytes(rgb).hex()


def segments(raw: object) -> list[dict[str, Any]]:
    """Accept opaque colors and unique, finite starts in any order."""
    if not isinstance(raw, list) or len(raw) > MAX_LEVELS:
        raise ValueError
    levels: dict[float, dict[str, Any]] = {}
    for entry in raw:
        if not isinstance(entry, dict) or entry.keys() - {"label"} != {"from", "color"}:
            raise ValueError
        start, color = entry["from"], entry["color"]
        if (
            type(start) not in (int, float)
            or not -1e12 <= start <= 1e12
            or start in levels
        ):
            raise ValueError
        levels[start] = {"from": start, "color": opaque(color)}
        if "label" in entry:
            label = entry["label"]
            if (
                not isinstance(label, str)
                or not label.isprintable()
                or len(label.encode()) > 48
            ):
                raise ValueError
            if label.strip():
                levels[start]["label"] = label.strip()
    return [levels[start] for start in sorted(levels)]


def active(levels: list[dict[str, Any]], value: float) -> dict[str, Any]:
    return next((level for level in reversed(levels) if value >= level["from"]), {})


def wire(value: float, opts: dict[str, Any]) -> str:
    low, high = opts.get("min", 0), opts.get("max", 100)

    def position(v: float) -> int:
        return round(max(0, min(1, (v - low) / (high - low))) * 1000)

    levels = opts.get("segments", [])
    pos = position(value)
    if opts.get("needle"):
        return f"\tN{pos}" + "".join(
            f":{position(v['from'])}{v['color']}" for v in levels
        )
    return f"\tA{pos}{active(levels, value).get('color', '')}"


def options(feature: dict[str, Any]) -> dict[str, Any]:
    """Explicit segments override named severity thresholds."""
    result: dict[str, Any] = {k: feature[k] for k in ("min", "max") if k in feature}
    if "segments" in feature:
        result["segments"] = feature["segments"]
    elif "severity" in feature:
        severity = feature["severity"]
        if not isinstance(severity, dict) or severity.keys() - SEVERITY.keys():
            raise ValueError
        result["segments"] = [
            {"from": threshold, "color": SEVERITY[key]}
            for key, threshold in severity.items()
        ]
    return result

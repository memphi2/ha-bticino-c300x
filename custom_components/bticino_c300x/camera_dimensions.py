"""Labels for coded camera dimensions, independent of the display surface."""

from math import gcd


def camera_size_label(size: str) -> str:
    """Keep the wire value unchanged while showing the coded aspect ratio."""
    width, _, height = size.partition("x")
    if not (len(width) <= 5 and len(height) <= 5
            and width.isascii() and width.isdecimal() and height.isascii() and height.isdecimal()):
        return size
    x, y = int(width), int(height)
    if x <= 0 or y <= 0:
        return size
    common = gcd(x, y)
    return f"{x}×{y} · {x // common}:{y // common}"

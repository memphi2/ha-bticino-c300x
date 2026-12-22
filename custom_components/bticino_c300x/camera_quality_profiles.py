"""Shared factory and recommended camera profiles for setup and options."""

from collections.abc import Collection

from .camera_dimensions import camera_size_label

CameraQuality = tuple[str, int, int]


def factory_camera_quality(stream: str, *, c100x: bool) -> CameraQuality:
    if stream == "high":
        # The factory High configuration outputs the stack's 688x480 crop.
        return "688x480", 800, 15
    return ("640x480", 800, 12) if c100x else ("400x288", 180, 10)


def recommended_camera_quality(
    stream: str, *, c100x: bool, secondary: bool, sizes: Collection[str], saved_size: str | None = None,
) -> CameraQuality:
    size, bitrate, fps = factory_camera_quality(stream, c100x=c100x)
    preferred: tuple[str, ...]
    if stream == "high":
        # The camera's own rate (PAL); below it the device leaves pictures out.
        fps = 25
        preferred = ("960x576", "800x480", size)
    elif secondary and not c100x:
        preferred = ("640x384", size)
    else:
        preferred = (size,)
    return next((choice for choice in preferred if choice in sizes), saved_size or size), bitrate, fps


def camera_quality_label(values: CameraQuality) -> str:
    size, bitrate, fps = values
    return f"{camera_size_label(size)} · {bitrate} kbit/s · {fps} fps"

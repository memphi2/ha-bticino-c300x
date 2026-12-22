"""Read existing capture files by entry-owned identity, never search by time."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from .capture_paths import capture_media_dirs, file_signature
from .media_cache import MAX_MEDIA_BYTES

_CLIP = re.compile(r"doorbell_[0-9]{8}_[0-9]{6}_[0-9a-f]{32}\.mp4\Z", re.ASCII)


def valid_clip(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not _CLIP.fullmatch(raw["name"]):
        return None
    signature = raw.get("signature")
    if not isinstance(signature, list) or len(signature) != 4 or any(type(part) is not int or not 0 <= part < 2**64 for part in signature):
        return None
    if not 0 < signature[2] <= MAX_MEDIA_BYTES:
        return None
    result = {"name": raw["name"], "signature": signature}
    if "changed_ns" in raw:
        changed = raw["changed_ns"]
        if type(changed) is not int or not 0 <= changed < 2**64:
            return None
        result["changed_ns"] = changed
    return result


def _path(hass: Any, name: str) -> Path:
    if not _CLIP.fullmatch(name):
        raise ValueError("Invalid capture name")
    root = capture_media_dirs(hass)[0]
    if root.is_symlink() or root.resolve().is_relative_to(Path(hass.config.path("www")).resolve()):
        raise ValueError("Capture directory is not private")
    path = root / name
    if path.is_symlink():
        raise ValueError("Capture is a symlink")
    return path


def describe_clip(hass: Any, metadata: Any) -> dict[str, Any] | None:
    target = Path(metadata["output_path"])
    path = _path(hass, target.name)
    if path.resolve() != target.resolve():
        return None
    info = path.stat(follow_symlinks=False)
    return valid_clip({"name": path.name, "signature": file_signature(info),
                       "changed_ns": info.st_ctime_ns}) if stat.S_ISREG(info.st_mode) else None


def _matches(info: os.stat_result, clip: dict[str, Any]) -> bool:
    return (
        stat.S_ISREG(info.st_mode)
        and file_signature(info) == clip["signature"]
        and info.st_ctime_ns == clip.get("changed_ns", info.st_ctime_ns)
    )


def current_clip(hass: Any, raw: Any) -> dict[str, Any] | None:
    """Check a journal recording for listing, without opening the video."""
    clip = valid_clip(raw)
    if clip is None:
        return None
    try:
        info = _path(hass, clip["name"]).stat(follow_symlinks=False)
    except (OSError, ValueError):
        return None
    if not _matches(info, clip):
        return None
    return {**clip, "changed_ns": info.st_ctime_ns}


def read_clip(hass: Any, clip: Any, window: tuple[int, int] | None = None) -> bytes | None:
    """Read the unchanged clip, or only the byte range of a range request."""
    clip = valid_clip(clip)
    if clip is None:
        return None
    path = _path(hass, clip["name"])
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not _matches(info, clip):
            return None
        if info.st_size > MAX_MEDIA_BYTES:
            return None
        start, stop = window or (0, info.st_size)
        if start:
            source.seek(start)
        content = source.read(stop - start)
        after = os.fstat(source.fileno())
        current = _path(hass, clip["name"]).stat(follow_symlinks=False)
        if (not stat.S_ISREG(current.st_mode)
                or file_signature(after) != clip["signature"]
                or file_signature(current) != clip["signature"]
                or after.st_ctime_ns != info.st_ctime_ns
                or current.st_ctime_ns != info.st_ctime_ns):
            return None
    return content if len(content) == stop - start else None

"""The folders Home Assistant keeps the station's captures in.

A leaf module: the capture, the picture store and the visitor journal read
these paths without importing each other.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def file_signature(info: os.stat_result) -> list[int]:
    """Stable field order for stored image and recording identities."""
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def capture_root(hass: Any) -> Path:
    """The one folder for clips, work folders, metadata and analysis files."""

    return capture_media_dirs(hass)[0]


def capture_media_dirs(hass: Any) -> tuple[Path, ...]:
    config = getattr(hass, "config", None)
    roots: list[Path] = []
    media_dirs = getattr(config, "media_dirs", None)
    if isinstance(media_dirs, Mapping):
        local_media_dir = _media_dir_path(media_dirs.get("local"))
        if local_media_dir is not None:
            roots.append(local_media_dir / "c300x")
        for media_dir in media_dirs.values():
            media_path = _media_dir_path(media_dir)
            if media_path is not None:
                roots.append(media_path / "c300x")
    if config is not None and hasattr(config, "path"):
        roots.append(Path(config.path("media", "c300x")))
    roots.append(Path("/media/c300x"))
    return _dedupe_paths(roots)


def _media_dir_path(value: Any) -> Path | None:
    if isinstance(value, str) and value:
        return Path(value)
    return None


def _dedupe_paths(paths: list[Path]) -> tuple[Path, ...]:
    result: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return tuple(result)

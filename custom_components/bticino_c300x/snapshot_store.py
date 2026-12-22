"""Bounded, device-isolated JPEG storage under Home Assistant's media root.

All filesystem and image work in this module is synchronous and must run in an
executor. Only our generated filenames are considered for retention cleanup.
"""

from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from .capture_paths import capture_media_dirs, file_signature

MAX_SNAPSHOT_BYTES = 512 * 1024
MAX_SNAPSHOT_PIXELS = 1920 * 1080
MAX_DEVICE_BYTES = 128 * 1024 * 1024
MAX_DEVICE_IMAGES = 1000
MAX_TEMP_CLEANUP = 1000
_FILE_NAME = re.compile(r"c300x-([0-9]{13})-(?P<scoped>s?)[0-9a-f]{32}\.jpg\Z", re.ASCII)
_TEMP_FILE_NAME = re.compile(r"\.c300x-[0-9]{13}-s?[0-9a-f]{32}\.jpg\.tmp\Z", re.ASCII)


@dataclass(frozen=True)
class StoredSnapshot:
    """Server-generated media identity, never a client-supplied path."""

    name: str
    captured_at: float
    size: int

    @property
    def station_preview(self) -> bool:
        # This storage class only excludes child captures from the station
        # poster. It cannot identify a camera or grant scoped access.
        match = _FILE_NAME.fullmatch(self.name)
        return bool(match and not match["scoped"])


class SnapshotStore:
    """Operate on one entry's owned images, without querying the device."""

    def __init__(self, hass: Any, entry_id: str) -> None:
        # An opaque directory remains stable even if the user renames the device.
        device = hashlib.sha256(entry_id.encode()).hexdigest()[:32]
        self.root = capture_media_dirs(hass)[0] / "snapshots" / device
        self.public_root = Path(hass.config.path("www"))

    def _check_root(self, *, create: bool = False) -> bool:
        if self.root.resolve().is_relative_to(self.public_root.resolve()):
            raise ValueError("Snapshots must not be stored under www")
        # Reject symlinked feature directories, including c300x itself. The HA
        # administrator's configured media root may intentionally be a symlink.
        for path in (self.root.parent.parent, self.root.parent, self.root):
            if path.is_symlink():
                raise ValueError("Snapshot directory must not be a symlink")
        if create:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self.root.is_dir()

    def items(self, retention_days: int, *, now: float | None = None) -> list[StoredSnapshot]:
        """Remove expired owned images and return newest first."""

        if not self._check_root():
            return []
        cutoff = (time.time() if now is None else now) - retention_days * 86400
        items: list[StoredSnapshot] = []
        removed_temps = 0
        for path in self.root.iterdir():
            # Store operations are serialized by the manager. No live write
            # exists while items() runs; these are interrupted-write remnants.
            temporary = removed_temps < MAX_TEMP_CLEANUP and _TEMP_FILE_NAME.fullmatch(path.name)
            match = _FILE_NAME.fullmatch(path.name)
            if not temporary and match is None:
                continue
            try:
                info = path.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            if match is None:
                path.unlink(missing_ok=True)
                removed_temps += 1
                continue
            captured_at = int(match[1]) / 1000
            if captured_at <= cutoff:
                path.unlink(missing_ok=True)
                continue
            size = info.st_size
            if 0 < size <= MAX_SNAPSHOT_BYTES:
                items.append(StoredSnapshot(path.name, captured_at, size))
            else:
                path.unlink(missing_ok=True)
        return self._retain(items)

    def _retain(self, items: list[StoredSnapshot]) -> list[StoredSnapshot]:
        items.sort(key=lambda item: item.name, reverse=True)
        total = 0
        kept: list[StoredSnapshot] = []
        for item in items:
            if len(kept) >= MAX_DEVICE_IMAGES or total + item.size > MAX_DEVICE_BYTES:
                (self.root / item.name).unlink(missing_ok=True)
            else:
                kept.append(item)
                total += item.size
        return kept

    def read(self, name: str, retention_days: int) -> bytes | None:
        """Return only a non-expired owned file, including the latest alias."""

        if name == "latest":
            item = next((row for row in self.items(retention_days) if row.station_preview), None)
            if item is None:
                return None
            name = item.name
        result = read_checked(self, name, retention_days)
        return result[0] if result is not None else None

    def save(self, content: bytes, session: str, retention_days: int, *, scoped: bool = False) -> tuple[StoredSnapshot, bool]:
        """Return the stored image and whether this call created it."""

        digest = hashlib.sha256(session.encode()).hexdigest()[:32]
        items = self.items(retention_days)
        existing = next((item for item in items if item.name.endswith((f"-{digest}.jpg", f"-s{digest}.jpg"))), None)
        if existing is not None:
            if existing.station_preview == scoped:
                raise ValueError("Cannot change the storage class of an existing snapshot")
            return existing, False
        normalized = normalize_snapshot(content)
        self._check_root(create=True)
        captured_at = int(time.time() * 1000) / 1000
        name = f"c300x-{int(captured_at * 1000):013d}-{'s' if scoped else ''}{digest}.jpg"
        temporary = self.root / f".{name}.tmp"
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as target:
                target.write(normalized)
            temporary.replace(self.root / name)
        finally:
            temporary.unlink(missing_ok=True)
        item = StoredSnapshot(name, captured_at, len(normalized))
        items.append(item)
        self._retain(items)
        return item, True


def read_checked(
    store: SnapshotStore, name: str, retention_days: int,
    expected: list[int] | None = None,
    changed_ns: int | None = None,
) -> tuple[bytes, list[int]] | None:
    match = _FILE_NAME.fullmatch(name)
    if (match is None or int(match[1]) / 1000 <= time.time() - retention_days * 86400
            or not store._check_root()):
        return None
    path = store.root / name
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as err:
        if err.errno in (errno.ENOENT, errno.ELOOP):
            return None
        raise
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        signature = file_signature(info)
        if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_SNAPSHOT_BYTES
                or (expected is not None and signature != expected)):
            return None
        if changed_ns is not None and info.st_ctime_ns != changed_ns:
            return None
        content = source.read(MAX_SNAPSHOT_BYTES + 1)
        after = os.fstat(source.fileno())
        if (len(content) != info.st_size or file_signature(after) != signature
                or after.st_ctime_ns != info.st_ctime_ns):
            return None
        # Also reject rename/unlink races while the original descriptor is open.
        current = path.stat(follow_symlinks=False)
        if (not stat.S_ISREG(current.st_mode) or file_signature(current) != signature
                or current.st_ctime_ns != info.st_ctime_ns
                or not store._check_root()):
            return None
    return content, signature


def normalize_snapshot(content: bytes) -> bytes:
    """Check that the input is a bounded, decodable JPEG and return it unchanged.

    The capture encodes the image once, without metadata. Encoding it again
    here would only lose quality.
    """

    if not content or len(content) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Invalid snapshot size")
    try:
        with Image.open(BytesIO(content)) as image:
            if image.format != "JPEG" or image.width * image.height > MAX_SNAPSHOT_PIXELS:
                raise ValueError("Expected a bounded JPEG image")
            image.load()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as err:
        raise ValueError("Invalid JPEG image") from err
    return content

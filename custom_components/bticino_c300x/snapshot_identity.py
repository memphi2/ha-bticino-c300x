"""Bind journal images to checked local bytes; all file work runs off-loop."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from .snapshot_store import _FILE_NAME, MAX_SNAPSHOT_BYTES, SnapshotStore, read_checked

_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


def valid_snapshot(raw: Any) -> dict[str, Any] | None:
    """Reject legacy filename-only links, never rebind them to today's file."""
    if not isinstance(raw, dict):
        return None
    name, signature, digest = raw.get("name"), raw.get("signature"), raw.get("sha256")
    if not isinstance(name, str) or not _FILE_NAME.fullmatch(name):
        return None
    if (not isinstance(signature, list) or len(signature) != 4
            or any(type(part) is not int or not 0 <= part < 2**64 for part in signature)
            or not 0 < signature[2] <= MAX_SNAPSHOT_BYTES):
        return None
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        return None
    return {"name": name, "signature": list(signature), "sha256": digest}


def describe_snapshot(
    hass: Any, entry_id: str, name: str, acquired: bytes, retention_days: int,
) -> dict[str, Any] | None:
    """Associate only a file still containing the frame this capture acquired."""
    if not isinstance(acquired, bytes) or not 0 < len(acquired) <= MAX_SNAPSHOT_BYTES:
        return None
    result = read_checked(SnapshotStore(hass, entry_id), name, retention_days)
    if result is None or result[0] != acquired:
        return None
    content, signature = result
    return valid_snapshot({
        "name": name, "signature": signature, "sha256": hashlib.sha256(content).hexdigest(),
    })


def read_snapshot(hass: Any, entry_id: str, raw: Any, retention_days: int) -> bytes | None:
    """Read and verify the same bounded bytes that will be sent to the client."""
    identity = valid_snapshot(raw)
    if identity is None:
        return None
    result = read_checked(SnapshotStore(hass, entry_id), identity["name"], retention_days, identity["signature"])
    if result is None or hashlib.sha256(result[0]).hexdigest() != identity["sha256"]:
        return None
    return result[0]

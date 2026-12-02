"""Private entry-local associations established at acquisition, never by file discovery."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, NamedTuple

from homeassistant.helpers.storage import Store

from ._api_calls import valid_unit_id
from .capture_history import CLOCK_TOLERANCE, MAX_CAPTURES
from .const import DOMAIN
from .snapshot_identity import valid_snapshot
from .snapshot_store import MAX_DEVICE_IMAGES
from .visitor_journal_media import valid_clip

# As many as the store keeps images and the history keeps recordings: a kept
# file's association is never pushed out by newer ones (the store drops the
# oldest images first, too).
MAX_SCOPED = {"image": MAX_DEVICE_IMAGES, "video": MAX_CAPTURES}
MAX_SCOPED_RECORDS = sum(MAX_SCOPED.values())
_UNIT = re.compile(r"[0-9]+(?:_[0-9]+)*")
_NAMED = re.compile(r"(?:tvcc|vde_camera)_([0-9]+(?:_[0-9]+)*)")
_VISIT = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class MediaOrigin:
    """Set at acquisition: by a source-bound capture, or by a station capture
    for the unit the station named for the call that capture was started for."""

    unit_id: str | None = None
    source_id: str | None = None
    visit_id: str | None = None

    def fields(self) -> dict[str, str] | None:
        if self.unit_id is not None:
            if (not valid_unit_id(self.unit_id) or not _UNIT.fullmatch(self.unit_id)
                    or self.source_id is not None):
                return None
            if self.visit_id is not None:
                if not isinstance(self.visit_id, str) or not _VISIT.fullmatch(self.visit_id):
                    return None
                return {"unit_id": self.unit_id, "visit_id": self.visit_id}
            return {"unit_id": self.unit_id}
        if not isinstance(self.source_id, str) or self.visit_id is not None:
            return None
        match = _NAMED.fullmatch(self.source_id)
        return {"source_id": self.source_id} if match and len(match[1]) <= 23 else None


def _record(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or ("unit_id" in raw) == ("source_id" in raw):
        return None
    if any(raw[key] is None for key in ("unit_id", "source_id", "visit_id") if key in raw):
        return None
    kind, at = raw.get("kind"), raw.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 < at < 2**53:
        return None
    origin = MediaOrigin(raw.get("unit_id"), raw.get("source_id"), raw.get("visit_id")).fields()
    if kind == "image":
        identity = valid_snapshot(raw.get("identity"))
    elif kind == "video":
        identity = valid_clip(raw.get("identity"))
        if not identity or "changed_ns" not in identity:
            return None
    else:
        return None
    if origin is None or identity is None:
        return None
    return {"kind": kind, "at": float(at), **origin, "identity": deepcopy(identity)}


class _Derived(NamedTuple):
    proofs: dict[tuple[str, str], dict[tuple[str, str], dict[str, Any]]]
    images: dict[tuple[str, str], list[dict[str, Any]]]
    scopes: dict[str, tuple[str, str]]


def derive(raw: Any) -> _Derived:
    """Each scope's proofs and images, and each image's scope, in one pass."""
    from .media_history_scoped import proofs_by_scope

    proofs = proofs_by_scope(raw)
    images = {
        scope: sorted((proof for proof in rows.values() if proof["kind"] == "image"),
                      key=lambda proof: proof["at"], reverse=True)
        for scope, rows in proofs.items()
    }
    scopes: dict[str, tuple[str, str]] = {}
    for row in raw if isinstance(raw, list) else ():
        identity = row.get("identity") if isinstance(row, dict) else None
        name = identity.get("name") if isinstance(identity, dict) else None
        key = "unit_id" if isinstance(row, dict) and "unit_id" in row else "source_id"
        if isinstance(name, str) and row.get("kind") == "image" and isinstance(row.get(key), str):
            # The newest association of a name counts, as the index keeps them.
            scopes.setdefault(name, (key, row[key]))
    return _Derived(proofs, images, scopes)


def _store(hass: Any, entry_id: str) -> Store[list[dict[str, Any]]]:
    return Store(hass, 1, f"{DOMAIN}.scoped_media.{entry_id}", private=True, atomic_writes=True)


class ScopedMediaIndex:
    """Owned by StreamSnapshots; all mutations serialized under its existing lock."""

    def __init__(self, hass: Any, entry_id: str) -> None:
        self.store = _store(hass, entry_id)
        self._records: list[dict[str, Any]] = []
        # Derived once per change, not per still request, camera update or history request.
        self._derived: _Derived | None = None

    def _set(self, records: list[dict[str, Any]]) -> None:
        self._records = records
        self._derived = None

    def _derive(self) -> _Derived:
        if self._derived is None:
            self._derived = derive(self._records)
        return self._derived

    def scope_proofs(self, key: str, value: str) -> dict[tuple[str, str], dict[str, Any]]:
        """This scope's proven images and recordings, none from the future. Rows shared: read only."""

        latest = time.time() + CLOCK_TOLERANCE
        return {name: row for name, row in self._derive().proofs.get((key, value), {}).items() if row["at"] <= latest}

    def scope_images(self, key: str, value: str) -> list[dict[str, Any]]:
        """This scope's proven images, newest first, none from the future. Rows shared: read only."""

        latest = time.time() + CLOCK_TOLERANCE
        images = self._derive().images.get((key, value), [])
        # Newest first: any record from the future leads the list.
        start = next((index for index, row in enumerate(images) if row["at"] <= latest), len(images))
        return images[start:]

    def image_scope(self, name: str) -> tuple[str, str] | None:
        """The scope an image file is associated with, if any."""

        return self._derive().scopes.get(name)

    async def load(self) -> None:
        raw = await self.store.async_load()
        self._set([])
        if not isinstance(raw, list) or len(raw) > MAX_SCOPED_RECORDS:
            return
        seen: set[tuple[str, str]] = set()
        records = []
        for item in raw:
            if (record := _record(item)) is None:
                return
            key = (record["kind"], record["identity"]["name"])
            if key in seen:
                return
            seen.add(key)
            records.append(record)
        self._set(sorted(records, key=lambda r: r["at"], reverse=True))

    async def add(
        self, kind: str, at: float, origin: MediaOrigin, identity: dict[str, Any], *,
        is_current: Callable[[], bool] | None = None, retention_days: int | None = None,
    ) -> None:
        fields = origin.fields()
        if fields is None or (record := _record({"kind": kind, "at": at, **fields, "identity": identity})) is None:
            raise ValueError("Invalid scoped media association")
        if any(item["kind"] == kind and item["identity"]["name"] == identity["name"] for item in self._records):
            raise ValueError("Cannot rebind an existing scoped artifact")
        cutoff = time.time() - retention_days * 86400 if retention_days is not None else 0
        kept = dict.fromkeys(MAX_SCOPED, 0)
        records = []
        for row in sorted([record, *self._records], key=lambda r: r["at"], reverse=True):
            # Expired associations prove nothing any more.
            if row["at"] > cutoff and kept[row["kind"]] < MAX_SCOPED[row["kind"]]:
                kept[row["kind"]] += 1
                records.append(row)
        if is_current is not None and not is_current():
            raise ValueError("Scoped media owner is no longer current")
        await self.store.async_save(records)
        if is_current is not None and not is_current():
            await self.store.async_save(self._records)
            raise ValueError("Scoped media owner changed during index write")
        self._set(records)

    def records(self) -> list[dict[str, Any]]:
        return deepcopy(self._records)


async def async_remove_scoped_index(hass: Any, entry_id: str) -> None:
    await _store(hass, entry_id).async_remove()

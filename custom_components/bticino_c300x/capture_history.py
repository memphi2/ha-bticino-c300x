"""Bounded entry-owned completion metadata, persisted with the visitor journal."""

from __future__ import annotations

import time
from typing import Any

from .visitor_journal_media import valid_clip

MAX_CAPTURES = 1000
# A host without a battery clock can start up to hours behind its last run.
CLOCK_TOLERANCE = 86400


def trim_ordered(records: dict[str, dict[str, Any]], retention_days: int, limit: int) -> bool:
    """Only the ends of an oldest-first history can fall outside the time window."""
    now = time.time()
    cutoff, latest = now - retention_days * 86400, now + CLOCK_TOLERANCE
    before = len(records)
    while records and next(reversed(records.values()))["at"] > latest:
        records.popitem()
    while records and (len(records) > limit or next(iter(records.values()))["at"] <= cutoff):
        del records[next(iter(records))]
    return before != len(records)


class CaptureHistory:
    """Never discover ownership from the shared capture directory."""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self._ordered = True

    def add(self, clip: Any, at: Any) -> None:
        clip = valid_clip(clip)
        if (clip is None or type(at) not in (int, float)
                or not 0 < at <= time.time() + CLOCK_TOLERANCE):
            return
        # A completed generated filename is single-use: never rebind its identity.
        name = clip["name"]
        if name in self.records:
            return
        if self.records and self._ordered:
            last = next(reversed(self.records))
            self._ordered = (at, name) >= (self.records[last]["at"], last)
        self.records[name] = {"at": at, "clip": clip}

    def load(self, raw: Any) -> None:
        if isinstance(raw, list):
            for item in raw[-MAX_CAPTURES:]:
                if isinstance(item, dict):
                    self.add(item.get("clip"), item.get("at"))

    def prune(self, retention_days: int) -> bool:
        if not self._ordered:
            self.records = dict(sorted(self.records.items(), key=lambda pair: (pair[1]["at"], pair[0])))
            self._ordered = True
        return trim_ordered(self.records, retention_days, MAX_CAPTURES)

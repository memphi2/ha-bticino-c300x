"""Bounded HA-only visit metadata; never acquire media or command the device."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from itertools import islice
from types import MappingProxyType
from typing import Any

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ._api_calls import valid_call_id, valid_unit_id
from .api_errors import C300XAgentApiError
from .capture_history import CLOCK_TOLERANCE, CaptureHistory, trim_ordered
from .config_snapshots import snapshot_options
from .const import DATA_STREAM_SNAPSHOTS, DOMAIN, EVENT_AGENT_EVENT_RECEIVED
from .event_payload import agent_event_key, ring_media_closed
from .snapshot_identity import describe_snapshot, valid_snapshot
from .stt_transcribe import transcript_text
from .unit_entity import event_device_id
from .visitor_ai import description_text
from .visitor_press import PressCallers, press_sequence

MAX_VISITS = 1000
MAX_JOURNAL_BYTES = 1024 * 1024
MAX_ACTIVE_SECONDS = 120
# Within Home Assistant only: the card and the description sensor re-read the journal.
SIGNAL_JOURNAL_CHANGED = f"{DOMAIN}_visitor_journal_changed"
SIGNAL_VISITOR_DESCRIBED = f"{DOMAIN}_visitor_described"
_ID = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_LOGGER = logging.getLogger(__name__)


def visit_id(data: Mapping[str, Any]) -> str | None:
    """Use the native instance/sequence identity, not arrival-time proximity."""
    value = data.get("source_event_id")
    if (not isinstance(value, str) or not 1 <= len(value) <= 128
            or not value.isascii() or not value.isprintable()):
        return None
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def get_journal(hass: Any, entry_id: str) -> VisitorJournal | None:
    manager = getattr(hass, "data", {}).get(DOMAIN, {}).get(DATA_STREAM_SNAPSHOTS, {}).get(entry_id)
    return getattr(manager, "journal", None)


async def async_remove_journal(hass: Any, entry_id: str) -> None:
    """Remove only journal metadata, never somebody else's media artifacts."""
    journal = get_journal(hass, entry_id)
    if journal is not None:
        await journal.shutdown()
        journal.removed = True
        await journal.store.async_remove()
    else:
        await Store(hass, 1, f"{DOMAIN}.visitor_journal.{entry_id}").async_remove()


class VisitorJournal:
    """One metadata store per entry, with the snapshot manager's lifecycle/TTL."""

    def __init__(self, hass: Any, entry: Any) -> None:
        self.hass = hass
        self.entry = entry
        self.store = Store[dict[str, Any]](
            hass, 1, f"{DOMAIN}.visitor_journal.{entry.entry_id}",
            private=True, atomic_writes=True,
        )
        self.records: dict[str, dict[str, Any]] = {}
        self._ordered = False
        self._descriptions: Mapping[str, str] | None = None
        self._press_callers = PressCallers()
        self.captures = CaptureHistory()
        self._active: str | None = None
        self._active_until = 0.0
        self._media_closed = False
        self.latest_source: str | None = None
        self.closed = False
        # Set by every change; the size check serializes the whole journal.
        self._unsized = True
        self._dirty = False
        self.removed = False
        self._unsubscribe: Any = None
        # Told, with the visit, when a visit got its image.
        self.on_snapshot: Callable[[str], None] | None = None

    @property
    def _current_visit(self) -> str | None:
        # A lost close event must not associate a later operation indefinitely.
        # Expiry removes correlation only; it never declares the call missed.
        if time.monotonic() >= self._active_until:
            self._active = None
        return self._active

    @property
    def active(self) -> str | None:
        """Only an open media session may still receive a snapshot or clip."""
        return None if self._media_closed else self._current_visit

    @active.setter
    def active(self, value: str | None) -> None:
        self._active = value
        self._media_closed = False
        self._active_until = time.monotonic() + MAX_ACTIVE_SECONDS if value else 0.0

    async def load(self) -> None:
        data = await self.store.async_load()
        self._descriptions = None
        if isinstance(data, dict):
            self.captures.load(data.get("captures"))
        if isinstance(data, dict) and isinstance(data.get("visits"), list):
            self._ordered = False
            for raw in data["visits"][-MAX_VISITS:]:
                item = _validated_record(raw)
                if item is not None:
                    self.records[item["id"]] = item
        self.prune()
        if data is not None and data != self._payload():
            self._dirty = True

    def start(self) -> None:
        self._unsubscribe = self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self.event)

    @callback
    def event(self, event: Any) -> None:
        data = event.data
        if self.closed or data.get("entry_id") != self.entry.entry_id:
            return
        kind = agent_event_key(data)
        active = self._current_visit if kind in {"call_answered", "call_ended"} else self.active
        if kind == "doorbell_pressed":
            key = visit_id(data)
            if key is None:
                # Old/unidentified events must not attach media to a prior ring.
                self.active = None
                return
            if key in self.records:
                return
            source = data["source_event_id"]
            order = _source_order(source, self.latest_source)
            if order is not None and order <= 0:
                return
            self.latest_source = source
            self.prune()
            self.active = key
            raw = data.get("data")
            self._ordered = False
            self.records[key] = {
                "id": key, "at": time.time(), "source": source, "outcome": "unknown",
                "snapshot": None, "clip": None,
                "call_id": valid_call_id(data.get("call_id")), "unit": None, "caller_source": None,
                "press_seq": press_sequence(raw.get("press_seq")) if isinstance(raw, Mapping) else None,
            }
            self._press_callers.observe(self.records, data, visit=key)
            self.prune()
            self.changed()
        elif kind == "call_caller_identified":
            if self._press_callers.observe(self.records, data, visit=None):
                self.changed()
        elif kind == "call_answered" and active in self.records and active is not None:
            item = self.records[active]
            if (item["call_id"] and item["call_id"] == data.get("call_id")
                    and item["outcome"] == "unknown"):
                item["outcome"] = "answered"
                self.changed()
        elif kind == "call_ended" and active is not None and active in self.records and (
            self.records[active].get("call_id") not in {None, data.get("call_id")}
        ):
            # Another call ended (a superseded ring, a second unit): this visit goes on.
            return
        elif kind == "doorbell_media_closed" and not ring_media_closed(
            data, self.records.get(active or "", {}).get("call_id")
        ):
            # A view's media closed, or another ring's: the ring's visit goes on.
            return
        elif kind in {"doorbell_media_closed", "agent_restarted", "home_call_started", "call_ended"}:
            if kind == "agent_restarted":
                self._press_callers.clear()
            order = _source_order(data.get("source_event_id"), self.latest_source)
            if order is not None and order <= 0:
                return
            if kind == "doorbell_media_closed":
                # The terminal call event can follow media teardown. Keep its
                # correlation without extending the original visit deadline.
                self._media_closed = True
                return
            if kind == "call_ended" and order is not None and active is not None:
                self._check_end(self.records[active], data)
            self.active = None
        elif kind == "doorbell_view_requested" and active is not None and active in self.records:
            payload = data.get("data")
            video = payload.get("video") if isinstance(payload, Mapping) else None
            if not isinstance(video, Mapping):
                return
            bridge = video.get("bridge")
            # A request/preview, browser state, or lack of an answer is not an outcome.
            if (isinstance(bridge, Mapping) and bridge.get("media_owner") == "ring"
                    and bridge.get("ring_answered") is True
                    and not video.get("external_media_active")
                    and (_source_order(data.get("source_event_id"), self.latest_source) or 0) > 0):
                item = self.records[active]
                if item["outcome"] != "answered":
                    item["outcome"] = "answered"
                    self.changed()

    def _check_end(self, item: dict[str, Any], data: Mapping[str, Any]) -> None:
        # Confirm an unanswered ring against the station before reporting a miss.
        raw = data.get("data")
        runtime = getattr(self.entry, "runtime_data", None)
        if (runtime is None or item["outcome"] != "unknown" or not item["call_id"]
                or not item["press_seq"] or not isinstance(raw, Mapping)
                or raw.get("call_id") != item["call_id"] or raw.get("kind") != "ring"
                or raw.get("reason") != "station_idle"):
            return
        duration = raw.get("duration_ms")
        if type(duration) is not int or duration < 0 or press_sequence(raw.get("press_seq")) != item["press_seq"]:
            duration = None
        self.entry.async_create_background_task(
            self.hass, self._confirm_end(runtime, item, duration), f"{DOMAIN}_confirm_end", eager_start=False,
        )

    async def _confirm_end(self, runtime: Any, item: dict[str, Any], duration: int | None) -> None:
        current = getattr(self.entry, "runtime_data", None)
        if self.closed or current is None or current is not runtime:
            return
        try:
            payload = await current.api.async_calls()
        except C300XAgentApiError:
            return
        if (self.closed or getattr(self.entry, "runtime_data", None) is not runtime
                or self.records.get(item["id"]) is not item or item["outcome"] != "unknown"
                or payload.boot_id != item["call_id"].partition("-")[0]):
            return
        # Check the literal wire fields: normalization also maps missing or
        # malformed answer metadata to None.
        rows = [row for row in payload.raw.get("calls", [])
                if isinstance(row, dict) and row.get("call_id") == item["call_id"]]
        if len(rows) != 1:
            return
        row = rows[0]
        if (row.get("kind") != "ring" or row.get("state") != "ended"
                or row.get("end_reason") != "station_idle"
                or press_sequence(row.get("press_seq")) != item["press_seq"]):
            return
        if row.get("answered_by") in ("ha", "station", "app", "display", "answering_machine"):
            item["outcome"] = "answered"
            self.changed()
        elif "answered_by" in row and row["answered_by"] is None:
            item["outcome"] = "missed"
            self.changed()
            self.hass.bus.async_fire(EVENT_AGENT_EVENT_RECEIVED, {
                "event_type": "call_missed",
                "entry_id": self.entry.entry_id,
                "device_id": event_device_id(self.hass, self.entry, item["unit"]),
                "unit": item["unit"],
                "call_id": item["call_id"],
                "event_at": dt_util.utcnow().isoformat(),
                "data": {"visit_id": item["id"], "press_seq": item["press_seq"], "at": item["at"],
                         **({"duration_ms": duration} if duration is not None else {})},
            })

    async def attach_snapshot(self, key: str | None, name: str, acquired: bytes) -> None:
        if self.closed or key is None or key != self.active or key not in self.records:
            return
        try:
            identity = await self.hass.async_add_executor_job(
                describe_snapshot, self.hass, self.entry.entry_id, name, acquired,
                snapshot_options(self.entry).retention_days,
            )
        except (OSError, TypeError, ValueError):
            return
        if identity and not self.closed and key == self.active and key in self.records:
            self.records[key]["snapshot"] = identity
            self.changed()
            if self.on_snapshot is not None:
                self.on_snapshot(key)

    def set_description(self, key: str, text: str, at: float) -> bool:
        """Keep what the image of a visit shows; also for a visit that is over."""
        item = self.records.get(key)
        if (self.closed or item is None or not isinstance(text, str)
                or description_text(text) != text or not item["at"] <= at):
            return False
        previous = item.get("described_at")
        item["description"], item["described_at"] = text, at
        self.changed()
        if previous != at:
            async_dispatcher_send(self.hass, SIGNAL_VISITOR_DESCRIBED, self.entry.entry_id, key)
        return True

    def set_transcript(self, key: str, text: str, at: float) -> bool:
        """Keep what was said in the recording of a visit; also for a visit that is over."""
        item = self.records.get(key)
        if (self.closed or item is None or item["clip"] is None or not isinstance(text, str)
                or transcript_text(text) != text or not item["at"] <= at):
            return False
        item["transcript"], item["transcribed_at"] = text, at
        self.changed()
        return True

    def clip_visit(self, name: str) -> str | None:
        """The visit whose recording is the capture file ``name``."""
        return next((
            key for key, item in self.records.items()
            if item["clip"] is not None and item["clip"]["name"] == name
        ), None)

    def media_transcripts(self) -> dict[str, str]:
        """What was said in the recording of each transcribed visit, by the recording's name."""
        return {
            item["clip"]["name"]: item["transcript"]
            for item in self.records.values() if item.get("transcript") and item["clip"] is not None
        }

    def described(self) -> dict[str, Any] | None:
        """The latest visit that has a description."""
        return max(
            (item for item in self.records.values() if item.get("description")),
            key=lambda item: (item["at"], item["id"]), default=None,
        )

    def media_descriptions(self) -> Mapping[str, str]:
        """Share one read-only lookup across cameras until the journal changes."""
        if self._descriptions is None:
            self._descriptions = MappingProxyType({
                media["name"]: item["description"]
                for item in self.records.values() if item.get("description")
                for media in (item["snapshot"], item["clip"]) if media is not None
            })
        return self._descriptions

    async def attach_clip(self, key: str | None, metadata: Mapping[str, Any]) -> None:
        """Link only a completed default-path capture, never a mutable latest alias."""
        if self.closed:
            return
        if (metadata.get("entry_id") != self.entry.entry_id
                or metadata.get("capture_mode") not in {"ring", "on_demand"}):
            return
        from .snapshots import get_snapshots
        from .visitor_journal_media import describe_clip

        manager = get_snapshots(self.hass, self.entry.entry_id)
        try:
            if manager is not None:
                async with manager.lock:
                    if self.closed or manager.closed or manager.journal is not self:
                        return
                    clip = await manager.disk_job(describe_clip, self.hass, metadata)
                    if clip and not self.closed and not manager.closed:
                        await _attribute_clip(manager, clip, metadata)
            else:
                clip = await self.hass.async_add_executor_job(describe_clip, self.hass, metadata)
        except (KeyError, OSError, TypeError, ValueError):
            return
        if clip and not self.closed and (manager is None or (
            not manager.closed and get_snapshots(self.hass, self.entry.entry_id) is manager
            and manager.journal is self
        )):
            self.captures.add(clip, metadata.get("captured_at"))
            # A ring clip belongs to the visit its capture was started for,
            # even if that call has closed or a newer ring came in meanwhile.
            # Only while that visit is the active call may a newer clip replace it.
            if (metadata.get("capture_mode") == "ring" and key is not None
                    and key in self.records
                    and (key == self.active or self.records[key]["clip"] is None)):
                self.records[key]["clip"] = clip
                # What was said in a replaced recording is not said in this one.
                for field in ("transcript", "transcribed_at"):
                    self.records[key].pop(field, None)
            self.prune()
            self.changed()

    def prune(self) -> None:
        days = snapshot_options(self.entry).retention_days
        captures_changed = self.captures.prune(days)
        # Times and IDs are immutable. Only load and insertion can change order.
        if not self._ordered:
            ordered = sorted(self.records.values(), key=lambda item: (item["at"], item["id"]))
            self.records = {item["id"]: item for item in ordered}
            self._ordered = True
        records = self.records
        before = len(records)
        trim_ordered(records, days, MAX_VISITS)
        if self._unsized and records:
            size = len(json.dumps(self._payload()))
            while records and size > MAX_JOURNAL_BYTES:
                oldest = records.pop(next(iter(records)))
                # The default JSON encoder separates non-final list items with ", ".
                size -= len(json.dumps(oldest)) + (2 if records else 0)
        if len(records) != before:
            if self._current_visit not in records:
                self.active = None
            self.changed()
        elif captures_changed:
            self.changed()
        self._unsized = False

    def items(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        self.prune()
        return list(islice(reversed(self.records.values()), limit))

    def changed(self) -> None:
        self._descriptions = None
        self._dirty = True
        self._unsized = True
        if not self.closed:
            self.store.async_delay_save(self._saved_payload, 1)
            self.invalidate()

    def invalidate(self) -> None:
        """Notify history readers without persisting unchanged journal metadata."""
        if not self.closed:
            # Only the entry is named, never visitor/media data.
            async_dispatcher_send(self.hass, SIGNAL_JOURNAL_CHANGED, self.entry.entry_id)

    def _saved_payload(self) -> dict[str, Any]:
        """Apply retention and the size limit to every change before it is written."""
        self.prune()
        return self._payload()

    def _payload(self) -> dict[str, Any]:
        result = {"visits": list(self.records.values())}
        if self.captures.records:
            result["captures"] = list(self.captures.records.values())
        return result

    def close(self) -> None:
        self.closed = True
        self.active = None
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    async def shutdown(self) -> None:
        self.close()
        if self.removed:
            return
        try:
            self.prune()
            if self._dirty:
                await self.store.async_save(self._payload())
                self._dirty = False
        except OSError:
            _LOGGER.warning("Could not persist C300X visitor journal", exc_info=True)


async def _attribute_clip(manager: Any, clip: dict[str, Any], metadata: Mapping[str, Any]) -> None:
    """List a ring recording also under the unit the capture bound it to.

    The ring capture names a unit only for the press it recorded and only
    when the station named that unit by its caller frame. Under the lock.
    """
    unit, at = valid_unit_id(metadata.get("unit_id")), metadata.get("captured_at")
    if metadata.get("capture_mode") != "ring" or unit is None or type(at) not in (int, float):
        return
    from .scoped_media_index import MediaOrigin

    try:
        await manager.scoped_index.add(
            "video", at, MediaOrigin(unit_id=unit), clip,
            retention_days=snapshot_options(manager.entry).retention_days,
        )
    except (HomeAssistantError, OSError, ValueError):
        _LOGGER.debug("C300X recording not listed for its outdoor unit", exc_info=True)


def _validated_record(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not _ID.fullmatch(raw["id"]):
        return None
    at = raw.get("at")
    if type(at) is not int and type(at) is not float:
        return None
    if not 0 < at <= time.time() + CLOCK_TOLERANCE:
        return None
    source = raw.get("source")
    if visit_id({"source_event_id": source}) != raw["id"]:
        return None
    from .visitor_journal_media import valid_clip

    seq, call_id = press_sequence(raw.get("press_seq")), valid_call_id(raw.get("call_id"))
    caller = raw.get("caller_source")
    if seq is None or call_id is None or not visit_id({"source_event_id": caller}):
        caller = None
    described: dict[str, Any] = {}
    description, described_at = raw.get("description"), raw.get("described_at")
    if (description is not None and description_text(description) == description
            and (type(described_at) is int or type(described_at) is float)
            and at <= described_at <= time.time() + CLOCK_TOLERANCE):
        # Only a described visit has the two fields.
        described = {"description": description, "described_at": described_at}
    transcript, transcribed_at = raw.get("transcript"), raw.get("transcribed_at")
    if (transcript is not None and transcript_text(transcript) == transcript
            and valid_clip(raw.get("clip")) is not None
            and (type(transcribed_at) is int or type(transcribed_at) is float)
            and at <= transcribed_at <= time.time() + CLOCK_TOLERANCE):
        # Only a visit with a transcribed recording has the two fields.
        described |= {"transcript": transcript, "transcribed_at": transcribed_at}
    return {
        "id": raw["id"], "at": at, "source": source,
        "outcome": ("answered" if raw.get("outcome") == "answered" else
                    "missed" if raw.get("outcome") == "missed" and call_id and seq else "unknown"),
        "snapshot": valid_snapshot(raw.get("snapshot")),
        "clip": valid_clip(raw.get("clip")),
        **described,
        "call_id": call_id, "press_seq": seq, "caller_source": caller,
        "unit": valid_unit_id(raw.get("unit")) if caller is not None else None,
    }


def _source_order(value: Any, previous: Any) -> int | None:
    """Compare native event sequence only within the same agent instance."""
    if not isinstance(value, str) or not isinstance(previous, str):
        return None
    prefix, _, sequence = value.rpartition("-")
    old_prefix, _, old_sequence = previous.rpartition("-")
    if (not prefix.startswith("native-") or prefix != old_prefix
            or not sequence.isascii() or not old_sequence.isascii()
            or not sequence.isdigit() or not old_sequence.isdigit()
            or len(sequence) > 20 or len(old_sequence) > 20):
        return None
    return int(sequence) - int(old_sequence)

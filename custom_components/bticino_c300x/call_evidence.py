"""What the station's display showed during a call, and the unit it proves.

The call registry keeps one record per call, fed on the event loop by the
webhook path (call_sync) from the ring's or the view's start: every view frame
that arrived since, with the time it arrived and what it shows. The agent
resolves each frame (its camera archive, then its outdoor units) and sends the
result with the frame's event; Home Assistant does not resolve frames again.

A station image or a ring recording belongs to an outdoor unit only as far as
this record proves it, decided by proven_unit() when it is written. Times are
time.monotonic().
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from ._api_calls import valid_unit_id
from .agent_contracts import Call

_VIEW_FRAME = "*8*1#5#"
# Frames one record keeps; any further one may have shown anything.
MAX_FRAMES = 16


@dataclass(frozen=True, slots=True)
class ViewFrame:
    """One view frame: when it arrived, and the unit it shows (None: a camera or unknown)."""

    at: float
    unit: str | None
    camera: bool = False


@dataclass(slots=True)
class CallEvidence:
    """The view frames that arrived since a call started."""

    frames: list[ViewFrame] = field(default_factory=list)
    # When the first frame that did not fit arrived.
    overflow_at: float | None = None

    def add(self, frame: ViewFrame) -> None:
        if len(self.frames) < MAX_FRAMES:
            self.frames.append(frame)
        elif self.overflow_at is None:
            self.overflow_at = frame.at


# The record of a call the registry dropped to stay bounded: what the display
# showed is no longer known, so nothing it might have shown is proven.
LOST = CallEvidence()


class Proof(NamedTuple):
    """The unit an image or a clip shows; switched: a frame contradicted the call's unit."""

    unit: str | None
    switched: bool = False


def view_frame(data: Mapping[str, Any], at: float) -> ViewFrame | None:
    """The view frame of a doorbell_view_requested event's data, None for any other.

    A frame whose event names no resolution (shows missing or unknown) shows
    nothing known.
    """

    raw = data.get("raw")
    if not isinstance(raw, str) or not raw.startswith(_VIEW_FRAME):
        return None
    shows = data.get("shows")
    unit = valid_unit_id(data.get("shows_unit")) if shows == "unit" else None
    return ViewFrame(at=at, unit=unit, camera=shows == "camera")


def proven_unit(
    call: Call | None, record: CallEvidence | None, *, press_seq: int | None,
    read_at: float | None, decided_at: float,
) -> Proof:
    """The outdoor unit an image or a clip of this call shows, as the station proved it.

    The call's unit, named by its caller or view frame, counts:
    - for a ring, only for the press the capture was taken for;
    - for a view, only once a frame showing that unit arrived before the
      display was read (read_at): HA's own view starts without one, and a
      frame that comes later cannot tell what the image shows.
    And only while no frame since the call's start up to the decision showed
    anything else (another unit, a camera, an unknown address): a frame that
    comes late can drop the unit, never add it. A record the registry lost
    (LOST), or a call it no longer holds although it kept its record, proves
    nothing either and counts as such a frame. A call that never had a record
    gives no unit: the first event of it that Home Assistant received was not
    its start (see call_sync._note_evidence).
    """

    if record is LOST or (call is None and record is not None):
        return Proof(None, switched=True)
    unit = valid_unit_id(call.unit) if call is not None and call.attribution == "caller_frame" else None
    if call is None or unit is None or record is None:
        return Proof(None)
    if call.kind == "ring":
        if press_seq is None or call.press_seq != press_seq:
            return Proof(None)
    elif call.kind != "view" or read_at is None or not any(
        frame.unit == unit and frame.at < read_at for frame in record.frames
    ):
        return Proof(None)
    if (record.overflow_at is not None and record.overflow_at <= decided_at) or any(
        frame.unit != unit for frame in record.frames if frame.at <= decided_at
    ):
        return Proof(None, switched=True)
    return Proof(unit)

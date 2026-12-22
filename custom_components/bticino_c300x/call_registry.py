"""The station's outdoor units and calls as Home Assistant knows them.

The agent owns calls. This registry mirrors
its answers and events so entities and services can name a unit's state and
the current call without asking the station.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from ._api_calls import valid_call_id, valid_press_seq, valid_unit_id
from .agent_contracts import (
    Call,
    CallsPayload,
    DoorContact,
    OutdoorUnit,
    OutdoorUnitsPayload,
    StationCallState,
)
from .call_evidence import LOST, CallEvidence, ViewFrame
from .const import DOMAIN

SIGNAL_CALLS_CHANGED = f"{DOMAIN}_calls_changed"
SIGNAL_OUTDOOR_UNITS_CHANGED = f"{DOMAIN}_outdoor_units_changed"
# A unit's door contact state changed (open, closed, unknown).
SIGNAL_DOORS_CHANGED = f"{DOMAIN}_doors_changed"

# Calls the registry keeps: the agent keeps at most eight, ended ones 60 s.
_MAX_CALLS = 8
# Calls whose record was dropped, and calls an agent event named: at most
# this many each, newest kept.
_MAX_LOST = 64
_LIVE = frozenset({"ringing", "answered", "viewing"})


@dataclass(slots=True)
class RefreshRevision:
    """Order reads and incoming events for one snapshot endpoint."""

    request: int = 0
    event: int = 0
    worker_active: bool = False
    pending: bool = False
    # Monotonic start of the last read whose answer was taken.
    read_at: float | None = None


@dataclass(slots=True)
class C300XCallRegistry:
    """Units and calls of one station."""

    units: dict[str, OutdoorUnit] = field(default_factory=dict)
    default_unit: str | None = None
    # Newest last.
    calls: dict[str, Call] = field(default_factory=dict)
    loaded: bool = False
    # Units whose doorbell event entity listens; a ring of another unit waits
    # in waiting_rings until its entity is added.
    ring_listeners: set[str] = field(default_factory=set)
    waiting_rings: dict[str, list[tuple[str, int | None]]] = field(default_factory=dict)
    # Units whose doorbell event fired for the latest press of each call.
    rung: dict[str, tuple[int | None, set[str]]] = field(default_factory=dict)
    # The station's own call state; None until the agent reports one.
    station_state: StationCallState | None = None
    call_revision: RefreshRevision = field(default_factory=RefreshRevision)
    unit_revision: RefreshRevision = field(default_factory=RefreshRevision)
    # Monotonic time the event registration last confirmed the subscription.
    subscribed_at: float | None = None
    # What the display showed during each call since its start (see
    # call_evidence); newest last. Calls whose record was dropped, newest last.
    evidence: dict[str, CallEvidence] = field(default_factory=dict)
    lost: dict[str, None] = field(default_factory=dict)
    # Calls an agent event named since the agent started; newest last.
    named: dict[str, None] = field(default_factory=dict)

    # --- units ---------------------------------------------------------------

    def set_units(self, payload: OutdoorUnitsPayload) -> bool:
        """Take the agent's unit list; true when ids, names or default changed."""

        units = {unit.id: unit for unit in payload.units}
        changed = units != self.units or payload.default_unit != self.default_unit
        self.units = units
        self.default_unit = payload.default_unit
        self.loaded = True
        return changed

    def read_since_subscription(self) -> bool:
        """Units and calls were both read after the subscription was confirmed.

        Such a read holds everything up to its start, and the subscription
        delivers what follows: another read right after it learns nothing.
        """

        return self.subscribed_at is not None and all(
            revision.read_at is not None and revision.read_at >= self.subscribed_at
            for revision in (self.unit_revision, self.call_revision)
        )

    def unit(self, unit_id: str | None) -> OutdoorUnit | None:
        return self.units.get(unit_id) if unit_id is not None else None

    def door_states(self) -> dict[str, str | None]:
        """The door state of every unit with a door contact."""

        return {unit.id: unit.door.state for unit in self.units.values() if unit.door is not None}

    def set_door(self, unit_id: str | None, state: str) -> bool:
        """A door frame of a unit with a contact: true when the state changed."""

        unit = self.unit(unit_id)
        if unit is None or unit.door is None or unit.door.state == state:
            return False
        self.units[unit.id] = replace(unit, door=DoorContact(state=state, age_ms=0))
        return True

    def clear_door_states(self) -> bool:
        """The agent restarted: no door state is known until its next frame."""

        known = [unit for unit in self.units.values() if unit.door is not None and unit.door.state is not None]
        for unit in known:
            self.units[unit.id] = replace(unit, door=DoorContact(state=None, age_ms=None))
        return bool(known)

    def unit_name(self, unit_id: str | None) -> str | None:
        """The station's name of the unit, None when it has none."""

        unit = self.unit(unit_id)
        return unit.name or None if unit is not None else None

    # --- calls ---------------------------------------------------------------

    def set_calls(self, payload: CallsPayload) -> None:
        """Replace the mirror with the agent's list (newest first there)."""

        self.calls = {call.call_id: call for call in reversed(payload.calls)}
        self.station_state = payload.station_state

    @property
    def current_call(self) -> Call | None:
        """The answered ring, else the newest ringing one, else the live view (the agent's rule).

        A view is current only without a live ring: it can be hung up, not answered.
        """

        live = [call for call in self.calls.values() if call.state in _LIVE]
        for kind, state in (("ring", "answered"), ("ring", "ringing"), ("view", "viewing")):
            matches = [call for call in live if (call.kind, call.state) == (kind, state)]
            if matches:
                return matches[-1]
        return None

    @property
    def current_call_id(self) -> str | None:
        call = self.current_call
        return call.call_id if call is not None else None

    def has_other_live_call(self, call_id: str) -> bool:
        return any(other.state in _LIVE for other in self.calls.values() if other.call_id != call_id)

    def call(self, call_id: str | None) -> Call | None:
        return self.calls.get(call_id) if call_id is not None else None

    def unit_call(self, unit_id: str) -> Call | None:
        """The live call of one unit, answered before ringing before viewing."""

        live = [call for call in self.calls.values() if call.unit == unit_id and call.state in _LIVE]
        for state in ("answered", "ringing", "viewing"):
            matches = [call for call in live if call.state == state]
            if matches:
                return matches[-1]
        return None

    def unit_state(self, unit_id: str) -> tuple[str, str | None]:
        """``idle``, ``ringing``, ``answered`` or ``viewing`` with its call id."""

        call = self.unit_call(unit_id)
        return ("idle", None) if call is None else (call.state, call.call_id)

    def apply_event(self, event_type: str, data: dict[str, Any]) -> Call | None:
        """Mirror one agent event; returns the call it changed."""

        call_id = valid_call_id(data.get("call_id"))
        if call_id is None:
            return None
        unit = valid_unit_id(data.get("unit"))
        known = self.calls.get(call_id)
        press_seq = valid_press_seq(data.get("press_seq"))
        confirmed = data.get("media_unit_confirmed") is True
        previous_press = known.press_seq if known is not None else None
        if (event_type in {"doorbell_pressed", "call_caller_identified"} and previous_press is not None
                and (press_seq is None or press_seq < previous_press)):
            return None
        if event_type == "doorbell_pressed":
            attribution = str(data.get("attribution") or "pending")
            if (known is not None and press_seq is not None and press_seq == previous_press
                    and known.unit is not None and known.attribution != "pending"):
                # A snapshot or caller callback already identified this same press.
                return known
            if data.get("attribution") == "pending" or (press_seq is not None and attribution == "pending"):
                unit = None
            call = (replace(known, unit=unit, attribution=attribution, press_seq=press_seq, media_unit_confirmed=False)
                    if known is not None else Call(call_id=call_id, kind="ring", state="ringing", unit=unit,
                                                  attribution=attribution, answered_by=None, end_reason=None,
                                                  press_seq=press_seq))
        elif event_type == "call_view_started":
            call = known or Call(call_id=call_id, kind="view", state="viewing", unit=unit,
                                 attribution="caller_frame", answered_by=None, end_reason=None, media_unit_confirmed=confirmed)
        elif known is None:
            return None
        elif event_type == "call_caller_identified":
            # A caller frame after the default fallback moves the call to its unit.
            attribution = str(data.get("attribution") or known.attribution)
            if unit is None:
                return None
            if press_seq == previous_press:
                if (unit, attribution) == (known.unit, known.attribution):
                    # The snapshot updates the state, but never consumes the ring event.
                    return known if press_seq is not None else None
                if press_seq is not None and known.attribution == "caller_frame" and attribution == "default_fallback":
                    return known
            call = replace(known, unit=unit, attribution=attribution, press_seq=press_seq, media_unit_confirmed=confirmed)
        elif event_type == "call_answered":
            call = replace(known, state="answered",
                           answered_by=str(data.get("answered_by") or "") or None)
        elif event_type == "call_ended":
            call = replace(known, state="ended", end_reason=str(data.get("reason") or "") or None)
        else:
            return None
        self.calls.pop(call_id, None)
        self.calls[call_id] = call
        while len(self.calls) > _MAX_CALLS:
            del self.calls[self._first_to_drop(self.calls)]
        return call

    def _first_to_drop(self, call_ids: Iterable[str]) -> str:
        """As the agent: the oldest ended call (or one no longer held), else the oldest that is no live ring."""

        def rank(call_id: str) -> int:
            call = self.calls.get(call_id)
            if call is None or call.state == "ended":
                return 0
            return 2 if call.kind == "ring" and call.state in {"ringing", "answered"} else 1

        ordered = list(call_ids)
        return min(ordered, key=lambda call_id: (rank(call_id), ordered.index(call_id)))

    def update_media_match(self, data: dict[str, Any]) -> bool:
        """A media-only push for the same entrance and press; never start or retarget a call."""
        self.call_revision.event += 1
        call = self.call(valid_call_id(data.get("call_id")))
        confirmed = data.get("media_unit_confirmed")
        seq = data.get("press_seq")
        if (not call or call.state not in _LIVE or call.attribution != "caller_frame"
                or not call.unit or call.unit != valid_unit_id(data.get("unit"))
                or type(seq) is not int or seq != (call.press_seq if call.kind == "ring" else 0)
                or type(confirmed) is not bool or confirmed == call.media_unit_confirmed):
            return False
        self.calls[call.call_id] = replace(call, media_unit_confirmed=confirmed)
        return True

    def unit_ring(self, event_type: str, call: Call) -> str | None:
        """The unit whose doorbell event this call event fires, once per unit and press.

        Only a unit the agent named rings: never while it still waits for the
        caller frame, so the default unit does not ring for another unit's
        visitor. A unit without a listening event entity keeps the ring
        until take_waiting_rings.
        """

        if event_type not in {"doorbell_pressed", "call_caller_identified"}:
            return None
        if (call.kind != "ring" or call.state not in ("ringing", "answered")
                or call.unit is None or call.attribution == "pending"):
            return None
        seq, rung = self.rung.get(call.call_id, (None, set()))
        if seq != call.press_seq:
            rung = set()
        self.rung[call.call_id] = (call.press_seq, rung)
        if call.unit in rung:
            return None
        rung.add(call.unit)
        for call_id in [call_id for call_id in self.rung if call_id not in self.calls]:
            del self.rung[call_id]
        if call.unit not in self.ring_listeners:
            waiting = [press for press in self.waiting_rings.get(call.unit, []) if press[0] != call.call_id]
            self.waiting_rings[call.unit] = [*waiting[-(_MAX_CALLS - 1):], (call.call_id, call.press_seq)]
        return call.unit

    def take_waiting_rings(self, unit_id: str) -> list[Call]:
        """The live calls that rang this unit before its event entity listened."""

        waiting = self.waiting_rings.pop(unit_id, [])
        return [call for call_id, seq in waiting if (call := self.calls.get(call_id)) is not None
                and call.press_seq == seq and call.unit == unit_id and call.state in _LIVE
                and call.attribution != "pending"]

    # --- evidence ------------------------------------------------------------

    def call_evidence(self, call_id: str) -> CallEvidence | None:
        """A call's record; LOST once it was dropped, None when it never had one."""

        return LOST if call_id in self.lost else self.evidence.get(call_id)

    def name_call(self, call_id: str | None) -> bool:
        """An agent event names this call: whether it is the first event that does."""

        if call_id is None or call_id in self.named:
            return False
        self.named[call_id] = None
        while len(self.named) > _MAX_LOST:
            del self.named[next(iter(self.named))]
        return True

    def open_evidence(self, call_id: str) -> None:
        """Start the record of a call that starts now (see call_sync._note_evidence).

        Never for a call whose record was dropped: a record opened later
        would miss what the display showed before. Records of ended calls
        and of calls the registry no longer holds go first, a live ring's
        last; a dropped record is LOST, never rebuilt.
        """

        if call_id in self.evidence or call_id in self.lost:
            return
        self.evidence[call_id] = CallEvidence()
        while len(self.evidence) > _MAX_CALLS:
            dropped = self._first_to_drop(key for key in self.evidence if key != call_id)
            del self.evidence[dropped]
            self.lost[dropped] = None
            while len(self.lost) > _MAX_LOST:
                del self.lost[next(iter(self.lost))]

    def note_caller(self, call_id: str, frame: ViewFrame) -> None:
        """A caller frame names the unit of this call only (see call_sync._note_evidence)."""

        if (record := self.evidence.get(call_id)) is not None:
            record.add(frame)

    def note_view_frame(self, frame: ViewFrame) -> None:
        """A view frame: whatever call it came with, the display shows it for every call not over.

        What the display shows after a call ended is not that call's (as the
        agent's display_other). A call whose end Home Assistant did not see
        still counts it: a lost end only drops a unit.
        """

        for call_id, record in self.evidence.items():
            if (call := self.calls.get(call_id)) is None or call.state != "ended":
                record.add(frame)

    def clear_calls(self) -> None:
        """The agent restarted: its calls are gone, and the station's state is unknown."""

        self.station_state = None
        self.call_revision.read_at = None
        self.calls.clear()
        self.evidence.clear()
        self.lost.clear()
        self.named.clear()
        self.rung.clear()
        self.waiting_rings.clear()


def units_from_stored(raw: Any) -> OutdoorUnitsPayload | None:
    """Rebuild the last known unit list kept in the config entry."""

    from ._api_calls import normalize_outdoor_units
    from .api_errors import C300XAgentApiResponseError

    try:
        return normalize_outdoor_units(raw)
    except C300XAgentApiResponseError:
        return None


def units_to_stored(payload: OutdoorUnitsPayload) -> dict[str, Any]:
    """What the config entry keeps of the unit list, enough to set up offline."""

    return {
        "default_unit": payload.default_unit,
        "units": [
            {
                "id": unit.id, "where": unit.where, "action_where": unit.action_where,
                "lock_where": unit.lock_where, "name": unit.name, "source": unit.source,
                "default": unit.default,
                # The contact, not its state: that is unknown until the agent reports it.
                "door": {"state": None, "age_ms": None} if unit.door is not None else None,
            }
            for unit in payload.units
        ],
    }

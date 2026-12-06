"""Typed call-related device-agent contracts."""

from __future__ import annotations

from dataclasses import dataclass, field

from .base import AgentContract


@dataclass(frozen=True, slots=True, eq=False)
class RingCallStatus(AgentContract):
    """Normalized doorbell ring-call status."""

    supported: bool
    active: bool
    early_media_active: bool
    audio_active: bool
    answer_requested: bool
    answered: bool
    hangup_requested: bool
    can_answer: bool
    can_hangup: bool
    media_owner: str
    ring_receiver_running: bool
    ring_registered: bool
    capture_supported: bool
    open_fds: int
    active_threads: int
    last_error: str | None
    talkback_ready: bool


@dataclass(frozen=True, slots=True, eq=False)
class HomeCallStatus(AgentContract):
    """Normalized local Home Call status."""

    available: bool
    running: bool
    active: bool
    answered: bool
    rtp_proxy: bool
    target_audio_port: int | None
    rtp_packets: int
    rtcp_packets: int
    max_duration_seconds: int | None
    last_error: str | None


@dataclass(frozen=True, slots=True)
class DoorContact:
    """A unit's door contact: ``state`` ``open`` or ``closed``, None while unknown.

    The state is unknown since the agent started until the next door frame;
    ``age_ms`` is the time since its last change. Two contacts compare equal
    whatever their state: a unit changes when it gains a contact, not when
    its door opens.
    """

    state: str | None = field(compare=False)
    age_ms: int | None = field(compare=False)


@dataclass(frozen=True, slots=True)
class OutdoorUnit:
    """One outdoor unit of the station; ``id`` is its where with '_' for '#'.

    ``door`` is None for a unit without a door contact. ``video`` is False
    for a unit without a camera (audio only), None while the agent has not
    learned it yet.
    """

    id: str
    where: str
    action_where: str
    lock_where: str
    name: str
    source: str
    default: bool
    door: DoorContact | None
    on_demand_supported: bool = False
    unit_stream_supported: bool = False
    video: bool | None = None


@dataclass(frozen=True, slots=True, eq=False)
class OutdoorUnitsPayload(AgentContract):
    """``GET /api/v1/outdoor-units``."""

    units: tuple[OutdoorUnit, ...]
    default_unit: str | None
    archive: str


@dataclass(frozen=True, slots=True)
class Call:
    """One call as the agent owns it."""

    call_id: str
    kind: str
    state: str
    unit: str | None
    attribution: str
    answered_by: str | None
    end_reason: str | None
    # Home Assistant's hang-up can end it: the agent holds a leg of the call.
    # Only ``GET /api/v1/calls`` says so; a call mirrored from events does not know.
    can_hangup: bool = False
    # One-based within a ring session. Older status responses omit it.
    press_seq: int | None = None
    # A view frame since the call started showed something other than its
    # unit; None when the agent did not say (an event, not its call list).
    display_other: bool | None = None
    media_unit_confirmed: bool = False


@dataclass(frozen=True, slots=True)
class StationCallState:
    """The station's own call state (``*#8**35*<code>*0*0##``).

    ``state`` is None for a code without a known meaning (10 to 12 so far).
    """

    code: int
    state: str | None
    age_ms: int | None


@dataclass(frozen=True, slots=True, eq=False)
class CallsPayload(AgentContract):
    """``GET /api/v1/calls``; ``station_state`` is None until the agent has seen one."""

    boot_id: str
    current_call_id: str | None
    calls: tuple[Call, ...]
    station_state: StationCallState | None

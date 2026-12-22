"""Keep the call registry in step with the agent's answers and events."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from ._api_calls import (
    normalize_station_state,
    valid_call_id,
    valid_press_seq,
    valid_unit_id,
)
from .agent_diagnostics import (
    note_station_call_state,
    schedule_agent_diagnostics_refresh,
)
from .api_errors import C300XAgentApiError
from .call_evidence import ViewFrame, view_frame
from .call_registry import (
    SIGNAL_CALLS_CHANGED,
    SIGNAL_DOORS_CHANGED,
    SIGNAL_OUTDOOR_UNITS_CHANGED,
    C300XCallRegistry,
    RefreshRevision,
    units_from_stored,
    units_to_stored,
)
from .capabilities import capability_is_supported
from .card_inventory import additional_units
from .const import CONF_OUTDOOR_UNITS, DOMAIN
from .entry_types import BticinoC300XConfigEntry
from .error_text import compact_error_text

_LOGGER = logging.getLogger(__name__)

CALL_EVENT_TYPES = frozenset({
    "doorbell_pressed",
    "call_caller_identified",
    "call_answered",
    "call_view_started",
    "call_ended",
})
_UNIT_BINDING_EVENTS = frozenset({"doorbell_pressed", "call_caller_identified", "call_view_started"})
DOOR_EVENT_STATES = {"door_opened": "open", "door_closed": "closed"}
# The agent names the unit from the frame's address: the lock that opened,
# the door contact that changed. That unit wins over the call's.
_ADDRESSED_UNIT_EVENTS = frozenset({"door_unlock_started", "door_unlock_ended", *DOOR_EVENT_STATES})


def entry_call_registry(entry: BticinoC300XConfigEntry) -> C300XCallRegistry | None:
    registry = getattr(getattr(entry, "runtime_data", None), "calls", None)
    return registry if isinstance(registry, C300XCallRegistry) else None


def current_ring_id(entry: BticinoC300XConfigEntry) -> str | None:
    registry = entry_call_registry(entry)
    current = registry.current_call if registry is not None else None
    return current.call_id if current is not None and current.kind == "ring" else None


def load_stored_units(entry: BticinoC300XConfigEntry, registry: C300XCallRegistry) -> None:
    """Start from the units the entry kept, so a station that is offline keeps its units."""

    payload = units_from_stored(entry.data.get(CONF_OUTDOOR_UNITS))
    if payload is not None:
        registry.set_units(payload)


async def _read_snapshot[T](
    entry: BticinoC300XConfigEntry, revision: RefreshRevision, read: Callable[[], Awaitable[T]],
) -> T | None:
    runtime = entry.runtime_data
    revision.request += 1
    request = revision.request
    # A webhook during the read may be newer than the response. Reconcile
    # once; never spin on a busy station or supersede a later refresh.
    for _ in range(2):
        if getattr(getattr(runtime, "resources", None), "closed", False):
            return None
        event = revision.event
        started = time.monotonic()
        payload = await read()
        if (getattr(entry, "runtime_data", None) is not runtime or request != revision.request
                or getattr(getattr(runtime, "resources", None), "closed", False)):
            return None
        if event == revision.event:
            revision.pending = False
            revision.read_at = started
            return payload
    return None


async def async_refresh_units(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, *, during_setup: bool = False,
) -> bool:
    """Read the station's units; keep them in the entry and tell the platforms.

    Outside setup, units that make the identity migration possible (the read
    at setup failed) reload the entry: the migration runs before the platforms.
    """

    runtime = getattr(entry, "runtime_data", None)
    registry = entry_call_registry(entry)
    if runtime is None or registry is None:
        return False
    try:
        payload = await _read_snapshot(entry, registry.unit_revision, runtime.api.async_outdoor_units)
    except C300XAgentApiError as err:
        _LOGGER.debug("C300X outdoor units could not be read: %s", compact_error_text(err))
        return False
    if payload is None:
        return False
    doors = registry.door_states()
    changed = registry.set_units(payload)
    if registry.door_states() != doors:
        async_dispatcher_send(hass, SIGNAL_DOORS_CHANGED, entry.entry_id)
    if not during_setup and _identity_migration_pending(entry, runtime, registry):
        _LOGGER.info("C300X entry %s reloads to take the station's identity", entry.entry_id)
        hass.config_entries.async_schedule_reload(entry.entry_id)
    if not changed:
        return True
    stored = units_to_stored(payload)
    if entry.data.get(CONF_OUTDOOR_UNITS) != stored:
        previous_units = additional_units(entry)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_OUTDOOR_UNITS: stored},
        )
        if (
            not during_setup
            and capability_is_supported(getattr(runtime, "capabilities", {}), "doorbell_video")
            and additional_units(entry) != previous_units
        ):
            from .repair_issues import async_sync_frontend_card_setup_hint_issue

            async_sync_frontend_card_setup_hint_issue(hass, entry)
    async_dispatcher_send(hass, SIGNAL_OUTDOOR_UNITS_CHANGED, entry.entry_id)
    return True


def _identity_migration_pending(entry: BticinoC300XConfigEntry, runtime: Any, registry: C300XCallRegistry) -> bool:
    from .identity_migration import identity_migration_needed

    station = getattr(runtime, "agent_info", {}).get("device_id")
    return registry.default_unit is not None and identity_migration_needed(
        entry, station if isinstance(station, str) else None, getattr(runtime, "legacy_registry_proof", None),
    )


async def async_refresh_calls(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Read the agent's calls, after a restart of the agent or of Home Assistant."""

    runtime = getattr(entry, "runtime_data", None)
    registry = entry_call_registry(entry)
    if runtime is None or registry is None:
        return
    try:
        payload = await _read_snapshot(entry, registry.call_revision, runtime.api.async_calls)
    except C300XAgentApiError as err:
        _LOGGER.debug("C300X calls could not be read: %s", compact_error_text(err))
        return
    if payload is not None:
        registry.set_calls(payload)
        async_dispatcher_send(hass, SIGNAL_CALLS_CHANGED, entry.entry_id)
        note_station_call_state(hass, entry, from_event=False)


def note_subscription_confirmed(entry: BticinoC300XConfigEntry) -> None:
    """The agent holds the subscription from now on: later reads are complete."""

    registry = entry_call_registry(entry)
    if registry is not None:
        registry.subscribed_at = time.monotonic()


async def async_resync_after_registration(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Units and calls after an event registration pass (setup, reconnect, renewal).

    A callback the agent could not deliver is never resent. Not read again
    when both were read after this pass confirmed the subscription, as the
    setup does beside the first pass: that read is this one.
    """

    registry = entry_call_registry(entry)
    if registry is not None and registry.read_since_subscription():
        return
    await async_resync(hass, entry)


async def async_resync(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Units and calls again from the agent.

    After every event registration pass (setup, reconnect, renewal) and an
    agent restart: a callback the agent could not deliver is never resent.
    """

    await async_refresh_units(hass, entry)
    await async_refresh_calls(hass, entry)


@callback
def async_apply_call_event(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    event_type: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    """Mirror one agent event; returns the call fields the HA event carries."""

    registry = entry_call_registry(entry)
    if registry is None:
        return {}
    if event_type in CALL_EVENT_TYPES or event_type in {"agent_restarted", "station_call_state"}:
        registry.call_revision.event += 1
    if event_type in DOOR_EVENT_STATES or event_type in {"agent_restarted", "outdoor_units_changed"}:
        registry.unit_revision.event += 1
    if event_type == "agent_restarted":
        registry.clear_calls()
        async_dispatcher_send(hass, SIGNAL_CALLS_CHANGED, entry.entry_id)
        note_station_call_state(hass, entry)
        if registry.clear_door_states():
            async_dispatcher_send(hass, SIGNAL_DOORS_CHANGED, entry.entry_id)
        _schedule(hass, entry, registry.unit_revision, "units")
        _schedule(hass, entry, registry.call_revision, "calls")
        return {}
    if event_type == "outdoor_units_changed":
        _schedule(hass, entry, registry.unit_revision, "units")
        return {}
    if event_type == "station_call_state":
        # The station's own call state; the agent ends and answers calls with it.
        registry.station_state = normalize_station_state(data)
        async_dispatcher_send(hass, SIGNAL_CALLS_CHANGED, entry.entry_id)
        note_station_call_state(hass, entry)
    if event_type == "call_ended":
        schedule_agent_diagnostics_refresh(hass, entry)
    if event_type in DOOR_EVENT_STATES:
        _apply_door_event(hass, entry, registry, valid_unit_id(data.get("unit")), DOOR_EVENT_STATES[event_type])
    first = registry.name_call(valid_call_id(data.get("call_id")))
    call = registry.apply_event(event_type, data) if event_type in CALL_EVENT_TYPES else None
    _note_evidence(registry, event_type, data, call, first)
    ring_unit = None
    if call is not None:
        async_dispatcher_send(hass, SIGNAL_CALLS_CHANGED, entry.entry_id)
        if event_type == "doorbell_pressed" and registry.has_other_live_call(call.call_id):
            # The agent does not resend a lost callback: a call it ended may
            # still look live here and would shadow this ring. Ask the agent.
            _schedule(hass, entry, registry.call_revision, "calls")
        ring_unit = registry.unit_ring(event_type, call)
        if event_type in _UNIT_BINDING_EVENTS and call.unit is not None and call.unit not in registry.units:
            # A unit the station had not listed; outdoor_units.changed may be lost.
            _schedule(hass, entry, registry.unit_revision, "units")
    call_id = call.call_id if call is not None else data.get("call_id")
    known = registry.call(call_id) if isinstance(call_id, str) else None
    # A door frame names its unit also outside a call.
    unit = valid_unit_id(data.get("unit")) if event_type in _ADDRESSED_UNIT_EVENTS else None
    if (call is None and event_type in {"doorbell_pressed", "call_caller_identified"}
            and known is not None and known.press_seq is not None and valid_press_seq(data.get("press_seq")) != known.press_seq):
        # Do not label a late press with the current press's entrance.
        unit = None
    elif unit is None:
        unit = known.unit if known is not None else data.get("unit")
    fields: dict[str, Any] = {
        "call_id": call_id if isinstance(call_id, str) else None,
        "unit": unit if isinstance(unit, str) else None,
    }
    if ring_unit is not None:
        # The unit whose doorbell event entity fires for this event.
        fields["ring_unit_id"] = ring_unit
    return fields


def _note_evidence(
    registry: C300XCallRegistry, event_type: str, data: dict[str, Any], call: Any, first: bool,
) -> None:
    """Start the record of a ring or view that starts now; keep every view frame with when it arrived.

    A call starts with its first event: the agent sends a ring's first press
    (press_seq 1) as it creates the ring, and a view's call.view_started
    before the frame that opened it. It posts its events one at a time, in
    order, so every frame of the call comes after that event. ``started`` is
    the call when this is the first event that names it, even when a call
    list read from the agent (set_calls) already holds it: that list only
    came first. A call whose first event Home Assistant missed, or that an
    earlier event already named, gets no record: it would miss what the
    display showed before.

    A caller frame names the call's unit like a view frame of it: another
    unit's caller frame, in the same press or a later one, leaves the call
    without one proven unit (as the agent's display_other).
    """

    if first and call is not None and (event_type == "call_view_started" or (
            event_type == "doorbell_pressed" and call.press_seq == 1)):
        registry.open_evidence(call.call_id)
    if (event_type in {"doorbell_pressed", "call_caller_identified"} and call is not None
            and data.get("attribution") == "caller_frame"
            and (unit := valid_unit_id(data.get("unit"))) is not None):
        registry.note_caller(call.call_id, ViewFrame(time.monotonic(), unit))
    elif event_type == "doorbell_view_requested" and (frame := view_frame(data, time.monotonic())) is not None:
        registry.note_view_frame(frame)


def _apply_door_event(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, registry: C300XCallRegistry,
    unit_id: str | None, state: str,
) -> None:
    """A unit's door contact opened or closed."""

    if registry.set_door(unit_id, state):
        async_dispatcher_send(hass, SIGNAL_DOORS_CHANGED, entry.entry_id)
        return
    unit = registry.unit(unit_id)
    if unit is None or unit.door is None:
        # The unit's first door frame: the agent lists the contact now, and
        # its outdoor_units.changed may be lost.
        _schedule(hass, entry, registry.unit_revision, "units")


def _schedule(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, revision: RefreshRevision, name: str,
) -> None:
    runtime = entry.runtime_data
    revision.pending = True
    revision.event += 1
    if revision.worker_active:
        return
    revision.worker_active = True

    async def run() -> None:
        try:
            while revision.pending and getattr(entry, "runtime_data", None) is runtime:
                revision.pending = False
                if name == "units":
                    await async_refresh_units(hass, entry)
                else:
                    await async_refresh_calls(hass, entry)
        finally:
            revision.worker_active = False

    entry.async_create_background_task(hass, run(), f"{DOMAIN}_{name}_{entry.entry_id}", eager_start=False)

"""Runtime write-diagnostics helpers for the C300X device agent."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from homeassistant.core import HomeAssistant, callback

from .api import (
    C300XAgentApiError,
    C300XAgentApiResponseError,
    normalize_agent_diagnostics,
)
from .call_registry import C300XCallRegistry
from .capabilities import diagnostics_supported
from .const import DOMAIN
from .data import C300XRuntimeDiagnostics
from .display_patch_sync import async_settle_display_setting, display_setting_pending
from .entry_types import BticinoC300XConfigEntry
from .repair_issues import async_sync_entry_repair_issues

_WRITE_DIAGNOSTIC_KEYS = (
    "agent_write_count",
    "last_write_at",
    "last_write_reason",
    "last_write_class",
    "qml_patch_last_action",
)
_MEDIA_DIAGNOSTIC_KEYS = (
    "video_running",
    "video_media_starting",
    "video_call_active",
    "video_clients",
    "video_media_owner",
    "video_external_media_active",
    "video_external_owner",
    "video_last_block_reason",
    "video_bridge_media_active",
    "video_bridge_stop_in_progress",
    "video_bridge_open_fds",
    "video_bridge_active_threads",
    "ring_receiver_running",
    "ring_registered",
    "ring_call_active",
    "ring_media_active",
    "home_call_running",
    "home_call_active",
)
# The snapshot keys that say something about media; a snapshot without any
# of them answered (a write-only push) knows nothing about a call.
AGENT_VIDEO_DIAGNOSTIC_KEYS = (
    "video_running",
    "video_rtsp_server_running",
    "video_media_starting",
    "video_call_active",
    "video_clients",
    "video_bridge_running",
    "video_bridge_media_active",
    "video_bridge_stop_in_progress",
    "video_bridge_open_fds",
    "video_bridge_active_threads",
    "ring_receiver_running",
    "ring_registered",
    "ring_call_active",
    "ring_media_active",
    "home_call_running",
    "home_call_active",
)
# A call that ends leaves the agent tearing its media down for a moment, and
# the station's idle and the call's end arrive together: one read after both.
_CALL_END_REFRESH_DELAY_SECONDS = 2.0
# A read that still sees the teardown is read again after these waits, so the
# newest snapshot does not keep a closing client until the next renewal: at
# most three reads, the last about 14 s after the call's end.
_CALL_END_SETTLE_DELAYS_SECONDS = (4.0, 8.0)
_UI_EVENT_DIAGNOSTIC_KEYS = (
    "ui_event_waiters",
    "ui_event_waiter_capacity",
    "ui_event_waiter_overflows",
)
# Counters, timestamps and details of the agent's last loop: they differ in
# every snapshot. Repairs ignore them; the download uses the newest values.
_VOLATILE_DIAGNOSTIC_KEYS = frozenset({
    "raw",
    "agent_uptime_seconds",
    "loop_iterations",
    "poll_wakeups",
    "accepted_clients",
    "last_wake_reason",
    "last_poll_timeout_ms",
    "last_poll_count",
    "open_fd_count",
    "recent_event_count",
    "home_assistant_last_seen_at",
    "ui_event_revision",
})


def publish_agent_media_facts(
    entry: BticinoC300XConfigEntry,
    bridge: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Publish the camera's live media view for diagnostics consumers.

    The snapshot is read on renewal and after calls. The camera already
    keeps an event- and status-fed bridge view, so mirroring it here keeps
    the download current during a call without an extra device request.
    """

    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None or not isinstance(bridge, Mapping):
        return None
    facts = _media_facts_from_bridge(bridge)
    # Stamp on every observation, not only on change: the timestamp says when
    # this view was last confirmed, and a call that stays active must not age
    # out behind an unrelated snapshot refresh.
    runtime_data.diagnostics.agent_media_facts_updated_at = datetime.now(UTC)
    if facts != runtime_data.diagnostics.agent_media_facts:
        runtime_data.diagnostics.agent_media_facts = facts
    return facts


def _media_facts_from_bridge(bridge: Mapping[str, Any]) -> dict[str, Any]:
    """Return diagnostics-shaped media facts, every key always answered.

    media_owner is the authority, not the presence of a key. The camera's
    bridge view is cumulative -- push events merge into it and the closed-event
    reset clears only some keys -- so a value left over from an earlier status
    would otherwise be reported as live after a call ends. The agent
    derives the owner from exactly these flags and only ever names one, so
    scoping each flag to its owner cannot report a finished call as running.
    """

    owner = bridge.get("media_owner")
    owner_name = owner if isinstance(owner, str) else None
    idle = owner_name in (None, "", "idle")
    agent_owned = owner_name == "agent"
    ring_owned = owner_name == "ring"
    home_owned = owner_name == "home_call"

    def owned_flag(bridge_key: str, owned: bool, *, unstated: bool = False) -> bool:
        """Return a flag only its owner may set, preferring the reported value.

        Push-event bridges carry fewer keys than the status endpoint, so an
        absent key is unknown, not false. `unstated` says what the owner alone
        proves: it must never claim more than the payload does.
        """

        if not owned:
            return False
        if bridge_key in bridge:
            return bool(bridge[bridge_key])
        return unstated

    return {
        # Not part of how the agent derives the owner, so it is reported as
        # given -- the camera clears it together with the rest of the window.
        "video_media_starting": bool(bridge.get("media_starting")),
        "video_call_active": owned_flag("call_active", agent_owned),
        # Owner "agent" is bridge media OR an on-demand call, so media-active is
        # the part it proves on its own.
        "video_bridge_media_active": owned_flag(
            "media_active", agent_owned, unstated=True
        ),
        "video_bridge_stop_in_progress": bool(bridge.get("stop_in_progress")),
        "video_external_media_active": (
            not idle
            and not agent_owned
            and not ring_owned
            and not home_owned
            and bool(bridge.get("external_media_active"))
        ),
        "ring_call_active": owned_flag("ring_call_active", ring_owned, unstated=True),
        "ring_media_active": ring_owned and bool(bridge.get("ring_media_active")),
        # Owner "home_call" is set while starting too, so an unstated home call
        # is reported as starting rather than as an established call.
        "home_call_running": owned_flag(
            "home_call_running",
            home_owned,
            unstated="home_call_active" not in bridge,
        ),
        "home_call_active": owned_flag("home_call_active", home_owned),
        "video_clients": (
            int(bridge["clients"]) if isinstance(bridge.get("clients"), int) else 0
        ),
        "video_media_owner": owner_name,
    }


def diagnostics_with_live_media(entry: BticinoC300XConfigEntry) -> Mapping[str, Any]:
    """Return the diagnostics snapshot with newer live media facts on top.

    The snapshot is only refetched on setup, subscription renewal, call ends
    and agent writes, so on its own it reports the media state of some
    unrelated earlier moment -- a finished call stays "active", a running one
    stays "idle". The camera's live view fixes that, but it must not win
    unconditionally: the camera does not poll and ignores agent restarts, so
    its view can itself go stale, and an authoritative refresh has to be able
    to correct the media half. Newest source wins.
    """

    runtime_data = entry.runtime_data
    diagnostics = runtime_data.diagnostics.agent_diagnostics
    media_facts = runtime_data.diagnostics.agent_media_facts
    if not diagnostics or not media_facts:
        # Media facts refine a snapshot, they do not replace one.
        return diagnostics
    if _snapshot_media_shown(runtime_data):
        return diagnostics
    return {**dict(diagnostics), **dict(media_facts)}


def _snapshot_media_shown(runtime_data: Any) -> bool:
    """Return true when the snapshot's media half is the one to show.

    The camera's facts follow the main camera only: a unit view the card
    plays through the agent marks the agent's call active without a single
    event for the camera. So idle facts do not override a snapshot read
    during the call the station still reports -- that snapshot saw the view.
    """

    state: C300XRuntimeDiagnostics = runtime_data.diagnostics
    snapshot_at = state.agent_diagnostics_updated_at
    if not state.agent_media_facts or not _snapshot_answers_media(state.agent_diagnostics):
        return False
    if _is_outdated(state.agent_media_facts_updated_at, snapshot_at):
        return True
    registry = getattr(runtime_data, "calls", None)
    station = registry.station_state if isinstance(registry, C300XCallRegistry) else None
    call_since = state.station_call_since
    return (
        station is not None
        and station.code != 0
        and call_since is not None
        and snapshot_at is not None
        and snapshot_at >= call_since
        and _media_facts_idle(state.agent_media_facts)
    )


def _snapshot_answers_media(diagnostics: Mapping[str, Any]) -> bool:
    """Return true when a diagnostics snapshot actually reports a media state.

    The agent pushes agent.diagnostics_changed from writes only, with write
    counters and nothing else, and that payload replaces the whole stored
    snapshot -- every media field normalizes to None while the timestamp is
    refreshed. Such a snapshot is newer without knowing anything about media,
    so letting it win the tiebreak would report an active call as idle.
    """

    return any(diagnostics.get(key) is not None for key in AGENT_VIDEO_DIAGNOSTIC_KEYS)


def _media_facts_idle(facts: Mapping[str, Any]) -> bool:
    return facts.get("video_media_owner") in (None, "", "idle") and not any(
        value for key, value in facts.items() if key != "video_media_owner"
    )


def _is_outdated(value: datetime | None, other: datetime | None) -> bool:
    """Return true when a timestamped source is older than the one to compare."""

    if value is None:
        return other is not None
    return other is not None and other > value


@callback
def note_station_call_state(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *,
    from_event: bool = True,
) -> None:
    """Follow the station's call state after the registry stored it.

    Every place that stores the state calls this: the event, the calls
    resync and an agent restart (state unknown). The start of a call bounds
    which snapshot may speak for it; its end is when the snapshot goes
    stale, so it is read again once. A resync finds the idle state on every
    renewal, so only one that ends a call seen here reads again.
    """

    runtime_data = getattr(entry, "runtime_data", None)
    registry = getattr(runtime_data, "calls", None)
    station = registry.station_state if isinstance(registry, C300XCallRegistry) else None
    state = getattr(runtime_data, "diagnostics", None)
    if not isinstance(state, C300XRuntimeDiagnostics):
        return
    if station is None:
        state.station_call_since = None
        return
    if station.code != 0:
        if state.station_call_since is None:
            state.station_call_since = datetime.now(UTC)
        return
    in_call = state.station_call_since is not None
    state.station_call_since = None
    if from_event or in_call:
        schedule_agent_diagnostics_refresh(hass, entry)


@callback
def schedule_agent_diagnostics_refresh(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Read the diagnostics once, after the events of a call end settle."""

    runtime_data = getattr(entry, "runtime_data", None)
    state = getattr(runtime_data, "diagnostics", None)
    if (
        runtime_data is None
        or not isinstance(state, C300XRuntimeDiagnostics)
        or not diagnostics_supported(runtime_data.capabilities)
    ):
        return
    state.agent_diagnostics_refresh_revision += 1
    if state.agent_diagnostics_refresh_scheduled:
        return
    state.agent_diagnostics_refresh_scheduled = True

    async def run() -> None:
        try:
            seen = -1
            while seen != state.agent_diagnostics_refresh_revision:
                seen = state.agent_diagnostics_refresh_revision
                await asyncio.sleep(_CALL_END_REFRESH_DELAY_SECONDS)
        finally:
            state.agent_diagnostics_refresh_scheduled = False
        for delay in (*_CALL_END_SETTLE_DELAYS_SECONDS, None):
            if getattr(entry, "runtime_data", None) is not runtime_data:
                return
            diagnostics = await async_refresh_agent_diagnostics(hass, entry)
            if diagnostics is None:
                return
            if delay is None or not _media_teardown_seen(diagnostics):
                return
            await asyncio.sleep(delay)
            if (
                state.agent_diagnostics_refresh_scheduled
                or seen != state.agent_diagnostics_refresh_revision
                or not _station_idle(runtime_data)
            ):
                # A newer call end reads for itself; a new call is not a teardown.
                return

    entry.async_create_background_task(
        hass, run(), f"{DOMAIN}_diagnostics_after_call_{entry.entry_id}", eager_start=False
    )


def _media_teardown_seen(diagnostics: Mapping[str, Any]) -> bool:
    """Return true when a snapshot still sees the media of the call closing."""

    clients = diagnostics.get("video_clients")
    return bool(diagnostics.get("video_bridge_stop_in_progress")) or (
        isinstance(clients, int) and clients > 0
    )


def _station_idle(runtime_data: Any) -> bool:
    registry = getattr(runtime_data, "calls", None)
    station = registry.station_state if isinstance(registry, C300XCallRegistry) else None
    return station is None or station.code == 0


async def async_refresh_agent_diagnostics(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *,
    announce_unchanged: bool = True,
) -> Mapping[str, Any] | None:
    """Store diagnostics for download and refresh repair issues.

    Renewals skip a repeated repair check for an unchanged snapshot.
    """

    runtime_data = getattr(entry, "runtime_data", None)
    if (
        runtime_data is None
        or getattr(getattr(runtime_data, "resources", None), "closed", False)
        or not diagnostics_supported(runtime_data.capabilities)
    ):
        return None
    try:
        diagnostics = cast(Mapping[str, Any], await runtime_data.api.async_diagnostics())
    except C300XAgentApiError:
        return None
    if (
        getattr(entry, "runtime_data", None) is not runtime_data
        or getattr(getattr(runtime_data, "resources", None), "closed", False)
    ):
        return None
    _store_agent_diagnostics(
        hass,
        entry,
        diagnostics,
        updated_by="api_refresh",
        reason="api_refresh",
        notify_if_unchanged=True,
        announce_unchanged=announce_unchanged,
    )
    return diagnostics


def apply_agent_diagnostics_event(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    data: dict[str, Any],
) -> Mapping[str, Any] | None:
    """Apply write diagnostics carried in a push event without callback recursion."""

    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None or not diagnostics_supported(runtime_data.capabilities):
        return None
    try:
        pushed = normalize_agent_diagnostics(data)
    except C300XAgentApiResponseError:
        return None
    diagnostics = _with_pushed_fields(runtime_data.diagnostics.agent_diagnostics, pushed, data)
    _store_agent_diagnostics(
        hass,
        entry,
        diagnostics,
        updated_by="push_event",
        reason=_agent_diagnostics_change_reason(
            runtime_data.diagnostics.agent_diagnostics,
            diagnostics,
        ),
        notify_if_unchanged=False,
    )
    return diagnostics


def _with_pushed_fields(
    stored: Any, pushed: Mapping[str, Any], data: Mapping[str, Any]
) -> Mapping[str, Any]:
    """The stored snapshot with the fields a push carries.

    A write pushes only its own fields; the rest, such as whether the station
    holds its patches back, stays as the last full read said.
    """

    if not isinstance(stored, Mapping) or not stored:
        return pushed
    carried = {"agent_uptime_seconds" if key == "uptime_seconds" else key for key in data}
    return {**stored, **{key: value for key, value in pushed.items() if key in carried}}


def _patches_released(stored: Any, diagnostics: Mapping[str, Any]) -> bool:
    """Whether the station runs with its patches again after it held them back.

    Held, or unknown since the held Repair restarted it; a first read is
    neither, the start sync settles the Display setting then.
    """

    return (
        isinstance(stored, Mapping)
        and "patches_held" in stored
        and stored.get("patches_held") is not False
        and diagnostics.get("patches_held") is False
    )


def _settle_display_setting_after_release(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Apply a Display setting left to do while the station held its patches."""

    if display_setting_pending(entry):
        entry.async_create_background_task(
            hass, async_settle_display_setting(hass, entry), "bticino_c300x display setting after held patches"
        )


# How far two reads of the start may differ (delivery, rounding) and still
# be the same agent run.
_AGENT_START_TOLERANCE = timedelta(seconds=30)


def _note_agent_start(state: C300XRuntimeDiagnostics, uptime_seconds: int) -> None:
    """Keep the start time of the running agent; only a restart moves it."""

    started = (datetime.now(UTC) - timedelta(seconds=uptime_seconds)).replace(microsecond=0)
    known = state.agent_started_at
    if known is None or abs(started - known) > _AGENT_START_TOLERANCE:
        state.agent_started_at = started


def _store_agent_diagnostics(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    diagnostics: Mapping[str, Any],
    *,
    updated_by: str,
    reason: str,
    notify_if_unchanged: bool,
    announce_unchanged: bool = True,
) -> bool:
    """Store diagnostics and dispatch only when the visible state should change."""

    runtime_data = entry.runtime_data
    uptime = diagnostics.get("agent_uptime_seconds")
    if isinstance(uptime, int):
        _note_agent_start(runtime_data.diagnostics, uptime)
    changed = diagnostics != runtime_data.diagnostics.agent_diagnostics
    if not changed and not notify_if_unchanged:
        return False
    announced = None if announce_unchanged else _announced_diagnostics(entry)
    shown_at = runtime_data.diagnostics.agent_diagnostics_updated_at
    released = _patches_released(runtime_data.diagnostics.agent_diagnostics, diagnostics)
    runtime_data.diagnostics.agent_diagnostics = diagnostics
    if released:
        _settle_display_setting_after_release(hass, entry)
    runtime_data.diagnostics.agent_diagnostics_updated_at = datetime.now(UTC)
    runtime_data.diagnostics.agent_diagnostics_updated_by = updated_by
    runtime_data.diagnostics.agent_diagnostics_change_reason = (
        reason if changed else f"{reason}_unchanged"
    )
    if not announce_unchanged and announced == _announced_diagnostics(entry):
        # A renewal read the same again: stored, nothing to announce. Keep the
        # original timestamp so newer media observations still take priority.
        runtime_data.diagnostics.agent_diagnostics_updated_at = shown_at
        return False
    async_sync_entry_repair_issues(hass, entry)
    return True


def _announced_diagnostics(
    entry: BticinoC300XConfigEntry,
) -> tuple[dict[str, Any], dict[str, Any], str | None, str | None] | None:
    """Compare the snapshot and the live view before refreshing repairs.

    Both without the volatile keys, and who stored the snapshot why. The
    shown half follows the newer of the snapshot and the live media facts,
    so a snapshot with the same content still changes it when it takes over
    from older facts. None before the first snapshot.
    """

    state = entry.runtime_data.diagnostics
    snapshot = state.agent_diagnostics
    if not snapshot:
        return None

    def stable(diagnostics: Mapping[str, Any]) -> dict[str, Any]:
        return {
            key: value for key, value in diagnostics.items()
            if key not in _VOLATILE_DIAGNOSTIC_KEYS
        }

    return (
        stable(snapshot),
        stable(diagnostics_with_live_media(entry)),
        state.agent_diagnostics_updated_by,
        state.agent_diagnostics_change_reason,
    )


def _agent_diagnostics_change_reason(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
) -> str:
    """Return a compact operator-facing reason for a diagnostics change."""

    if not previous:
        return "initial_push"
    if _changed(previous, current, _WRITE_DIAGNOSTIC_KEYS):
        return "write_diagnostics_changed"
    if _changed(previous, current, _MEDIA_DIAGNOSTIC_KEYS):
        return "media_diagnostics_changed"
    if _changed(previous, current, _UI_EVENT_DIAGNOSTIC_KEYS):
        return "display_event_watchdog_changed"
    if previous.get("last_wake_reason") != current.get("last_wake_reason"):
        return "agent_wake_reason_changed"
    if previous.get("poll_wakeups") != current.get("poll_wakeups"):
        return "agent_poll_activity_changed"
    return "agent_diagnostics_changed"


def _changed(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    keys: tuple[str, ...],
) -> bool:
    return any(previous.get(key) != current.get(key) for key in keys)

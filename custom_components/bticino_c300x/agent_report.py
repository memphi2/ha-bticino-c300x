"""Allowlisted agent health and media details for HA diagnostics downloads."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .agent_diagnostics import diagnostics_with_live_media
from .entry_types import BticinoC300XConfigEntry

_SAFE_AGENT_DIAGNOSTIC_KEYS = (
    "agent_write_count",
    "last_write_at",
    "last_write_reason",
    "last_write_class",
    "qml_patch_last_action",
    "last_wake_reason",
    "loop_iterations",
    "poll_wakeups",
    "accepted_clients",
    "last_poll_timeout_ms",
    "last_poll_count",
    "open_fd_count",
    "agent_init_script_present",
    "agent_init_link_ok",
    "patches_held",
    "agent_started_after_boot_seconds",
    "subscription_count",
    "recent_event_count",
    "recent_event_capacity",
    "display_bridge_registered",
    "display_bridge_disabled",
    "home_assistant_connected_this_run",
    "home_assistant_last_seen_at",
    "ui_event_revision",
    "ui_event_waiters",
    "ui_event_waiter_capacity",
    "ui_event_waiter_overflows",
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
    # The agent reports these; dropping them cost the report the reason a
    # media session did not start, and who owned it.
    "video_media_owner",
    "video_last_block_reason",
    "video_external_media_active",
    "video_external_owner",
    "ring_receiver_running",
    "ring_registered",
    "ring_call_active",
    "ring_media_active",
    "home_call_running",
    "home_call_active",
    "flexisip_backup_available",
    "flexisip_restart_marker",
    "flexisip_backup_marker",
    "flexisip_reference_state",
)


def agent_write_diagnostics(entry: BticinoC300XConfigEntry) -> dict[str, Any] | None:
    """Summarize one snapshot, including newer media facts when available."""

    if not hasattr(entry, "runtime_data"):
        return None
    runtime = entry.runtime_data
    state = getattr(runtime, "diagnostics", None)
    diagnostics = getattr(state, "agent_diagnostics", {})
    if not isinstance(diagnostics, Mapping):
        return None
    if getattr(state, "agent_media_facts", None):
        diagnostics = diagnostics_with_live_media(entry)
    watchdog = getattr(runtime, "agent_cpu_watchdog", None)
    connection = getattr(runtime, "connection_state", None)
    status = _agent_diagnostics_status(
        diagnostics,
        connection_state=(
            getattr(connection, "connection_state", "connected")
            if getattr(connection, "available", True) else "disconnected"
        ),
        media_watchdog=watchdog,
    )
    return {
        "status": status,
        "status_reason": _agent_diagnostics_status_reason(status),
        "recommended_action": _agent_diagnostics_recommended_action(status),
        "agent_diagnostics_updated_by": getattr(state, "agent_diagnostics_updated_by", None),
        "agent_diagnostics_change_reason": getattr(state, "agent_diagnostics_change_reason", None),
        "media_watchdog_trigger_count": getattr(watchdog, "trigger_count", 0),
        "media_watchdog_last_reason": getattr(watchdog, "last_reason", None),
        "media_watchdog_last_percent": getattr(watchdog, "last_trigger_percent", None),
        "poll_wakeups_per_loop": _poll_wakeups_per_loop(diagnostics),
        **{key: diagnostics.get(key) for key in _SAFE_AGENT_DIAGNOSTIC_KEYS},
    }


def _strict_number(value: Any) -> float | None:
    """Return a non-bool numeric value as float."""

    if type(value) not in (int, float):
        return None
    return float(value)


def _poll_wakeups_per_loop(diagnostics: Mapping[str, Any]) -> float | None:
    """Return a compact poll wakeup ratio for idle diagnostics."""

    loop_iterations = _strict_number(diagnostics.get("loop_iterations"))
    poll_wakeups = _strict_number(diagnostics.get("poll_wakeups"))
    if loop_iterations is None or loop_iterations <= 0:
        return None
    if poll_wakeups is None or poll_wakeups < 0:
        return None
    return round(poll_wakeups / loop_iterations, 4)


def _agent_diagnostics_status(
    diagnostics: Mapping[str, Any],
    *,
    connection_state: str = "connected",
    media_watchdog: Any | None = None,
) -> str:
    """Return a compact readable status for detailed diagnostics."""

    if connection_state == "disconnected":
        return "agent_offline"
    if connection_state == "reconnecting":
        return "agent_reconnecting"
    if not diagnostics:
        return "unknown"
    if diagnostics.get("agent_init_script_present") is False or diagnostics.get(
        "agent_init_link_ok"
    ) is False:
        return "repair_required"
    if diagnostics.get("subscription_count") == 0 or diagnostics.get(
        "home_assistant_connected_this_run"
    ) is False:
        return "subscription_missing"
    ui_event_waiters = diagnostics.get("ui_event_waiters")
    ui_event_capacity = diagnostics.get("ui_event_waiter_capacity")
    if (
        isinstance(ui_event_waiters, int)
        and isinstance(ui_event_capacity, int)
        and ui_event_capacity > 0
        and ui_event_waiters >= ui_event_capacity
    ):
        return "display_event_watchdog"
    if getattr(media_watchdog, "tripped", False):
        return "media_watchdog_tripped"
    if diagnostics.get("video_external_media_active"):
        return "external_media_active"
    if diagnostics.get("video_bridge_stop_in_progress"):
        return "media_stopping"
    if diagnostics.get("home_call_active"):
        return "home_call_active"
    if diagnostics.get("home_call_running"):
        return "home_call_starting"
    if diagnostics.get("ring_media_active"):
        return "ring_media_active"
    if diagnostics.get("ring_call_active"):
        return "ring_call_active"
    if diagnostics.get("video_call_active"):
        return "doorbell_call_active"
    if diagnostics.get("video_media_starting"):
        return "media_starting"
    if diagnostics.get("video_bridge_media_active"):
        return "doorbell_media_active"
    if diagnostics.get("video_clients"):
        return "rtsp_busy"
    if not diagnostics.get("video_bridge_running") and (
        diagnostics.get("video_bridge_open_fds")
        or diagnostics.get("video_bridge_active_threads")
    ):
        return "media_resources_open"
    return "idle"


def _agent_diagnostics_status_reason(status: str) -> str:
    """Return a stable operator-facing reason for the diagnostics status."""

    return {
        "unknown": "diagnostics_not_loaded",
        "agent_offline": "agent_connection_unavailable",
        "agent_reconnecting": "agent_connection_reconnecting",
        "repair_required": "agent_installation_needs_repair",
        "subscription_missing": "ha_event_subscription_missing",
        "display_event_watchdog": "display_ui_event_watchdog_triggered",
        "media_watchdog_tripped": "sustained_high_cpu_media_watchdog",
        "external_media_active": "device_reports_external_media_owner",
        "media_stopping": "native_bridge_stop_in_progress",
        "home_call_active": "native_home_call_audio_active",
        "home_call_starting": "native_home_call_starting",
        "ring_media_active": "native_ring_media_active",
        "ring_call_active": "native_ring_call_active",
        "doorbell_call_active": "native_doorbell_call_active",
        "media_starting": "native_media_starting",
        "doorbell_media_active": "native_doorbell_media_active",
        "rtsp_busy": "native_rtsp_client_connected",
        "media_resources_open": "native_media_resources_still_open",
        "idle": "native_agent_idle",
    }.get(status, "diagnostics_status_unknown")


def _agent_diagnostics_recommended_action(status: str) -> str:
    """Return the next useful operator action for the diagnostics status."""

    return {
        "unknown": "refresh_agent_diagnostics",
        "agent_offline": "check_agent_reachability_and_token",
        "agent_reconnecting": "wait_for_reconnect_or_check_network",
        "repair_required": "run_device_agent_repair_or_update",
        "subscription_missing": "reload_integration_after_agent_is_online",
        "display_event_watchdog": "reload_c300x_display_gui_then_refresh_diagnostics",
        "media_watchdog_tripped": "stop_live_media_reload_display_gui_and_check_device_load",
        "external_media_active": "close_external_media_client_or_wait_until_idle",
        "media_stopping": "wait_for_native_media_stop_to_finish",
        "home_call_active": "hang_up_home_call_when_finished",
        "home_call_starting": "wait_for_home_call_or_hang_up",
        "ring_media_active": "answer_or_hang_up_ring_call",
        "ring_call_active": "answer_or_hang_up_ring_call",
        "doorbell_call_active": "use_doorstation_card_stop_when_finished",
        "media_starting": "wait_for_media_start_or_stop_doorbell_video",
        "doorbell_media_active": "use_doorstation_card_stop_when_finished",
        "rtsp_busy": "close_other_viewers_or_capture_before_retrying",
        "media_resources_open": "stop_media_and_refresh_diagnostics",
        "idle": "no_action_needed",
    }.get(status, "check_device_agent_diagnostics")

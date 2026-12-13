"""Diagnostics for BTicino C300X."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast
from urllib.parse import urlsplit

from homeassistant.core import HomeAssistant

from .assist_support import assist_diagnostics
from .callback_target import (
    callback_address_type,
    callback_host_type,
    callback_target_is_clean_local_http,
    callback_target_is_supported,
    clean_callback_host,
)
from .camera_media.bridge_attributes import dial_address, media_error, start_failures
from .capabilities import maintenance_action_is_advertised
from .config_flow_video_resolution import video_resolution_offered
from .const import (
    CONF_ACTIONS,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_ALARM_ENTITY_ID,
    CONF_CALLBACK_BASE_URL,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    CONF_EVENT_WEBHOOK_ID,
    CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED,
    CONF_MAINTENANCE_TOKEN,
    CONF_VIDEO_PORT,
    CONF_VIDEO_STREAM_PATH,
    CONF_WEATHER_ENTITY_ID,
    CONF_WEBHOOK_ID,
    DEFAULT_AGENT_PORT,
    DOMAIN,
    MEDIA_USER_SETUP_ENTITY_KEY,
)
from .device_installer import installer_bundle_status
from .doorstation_audio import (
    agent_audio_level,
    audio_fine_gain_db,
    door_audio_level_db,
)
from .entity import entry_config_value, entry_entity_unique_id, entry_video_enabled
from .entry_config import stt_configured, visitor_ai_configured
from .entry_types import BticinoC300XConfigEntry
from .fingerprint import fnv1a64_fingerprint
from .forwarding import forwarding_state_from_value
from .media_readiness import media_readiness

er: Any
try:
    from homeassistant.helpers import entity_registry as er
except (ImportError, ModuleNotFoundError):  # pragma: no cover - local test stubs
    er = None

# Bridge counters that only the video-status endpoint reports. They decide
# whether a failing stream never reached the agent, was refused by it, or was
# accepted while the device never delivered media -- the question issue #44
# could not be answered from a diagnostics download.
_VIDEO_BRIDGE_DIAGNOSTIC_KEYS = (
    "media_owner",
    "media_active",
    "media_starting",
    "stop_in_progress",
    "call_active",
    "clients",
    "max_clients",
    "rtsp_options_requests",
    "rtsp_describe_requests",
    "rtsp_setup_requests",
    "rtsp_play_requests",
    "rtsp_teardown_requests",
    "rtsp_rejected_clients",
    "rtsp_rejected_describes",
    "rtsp_play_failures",
    "last_rtsp_method",
    "last_rtsp_reject_reason",
    "bt_media_start_attempts",
    "bt_media_stop_attempts",
    "rtp_packets",
    "last_rtp_at",
    "last_media_started_at",
)
_SENSITIVE_KEY_PARTS = (
    "token",
    "secret",
    "password",
    "username",
    "host",
    "url",
    "webhook",
    "entity_id",
    "device_id",
    "path",
)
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
# The agent's door level and fine adjustment, and where the door level went.
_AUDIO_LEVEL_DIAGNOSTIC_KEYS = (
    "door_level_db",
    "fine_gain_db",
    "door_level_path",
    "chip_lever",
    "chip_gain_db",
    "software_gain_db",
)
_SAFE_AGENT_DIAGNOSTIC_RUNTIME_KEYS = (
    "agent_diagnostics_updated_by",
    "agent_diagnostics_change_reason",
)
_DEVICE_USER_DIAGNOSTIC_KEYS = (
    "available",
    "supported",
    "domain_present",
    "device_user_present",
    "homeassistant_user_present",
    "accounts_homeassistant_present",
    "route_int_homeassistant_present",
    "route_ext_homeassistant_present",
    "route_conf_homeassistant_present",
    "route_conf_is_symlink",
    "writable_files_present",
    "media_identity_available",
    "routes_consistent",
    "device_routing_supported",
    "device_routing_applied",
    "device_routing_state",
    "device_routing_backup_present",
    "media_user_label_available",
    "media_user_label_applied",
    "media_user_label_state",
)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> dict[str, Any]:
    """Return safe diagnostics without secrets."""

    actions = entry.options.get(CONF_ACTIONS, {})
    dashboard_entities = entry_config_value(entry, CONF_DASHBOARD_ENTITIES, [])
    dashboard_overrides = entry_config_value(
        entry,
        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
        {},
    )
    runtime = getattr(entry, "runtime_data", None)
    network = await _async_network_diagnostics(hass, entry)
    bundle_status = await _async_installer_bundle_status(hass)
    video_bridge = await _async_video_bridge_diagnostics(entry, runtime)
    ssh = await _async_ssh_diagnostics(runtime)
    return {
        "entry": _entry_diagnostics(entry),
        "configuration": {
            "agent_configured": bool(entry_config_value(entry, CONF_AGENT_HOST, "")),
            "agent_endpoint": network["agent_endpoint"],
            "agent_token_configured": bool(
                entry_config_value(entry, CONF_AGENT_TOKEN, "")
            ),
            "maintenance_token_configured": bool(
                entry_config_value(entry, CONF_MAINTENANCE_TOKEN, "")
            ),
            "webhook_configured": bool(entry.data.get(CONF_WEBHOOK_ID)),
            "event_webhook_configured": bool(entry.data.get(CONF_EVENT_WEBHOOK_ID)),
            "video_enabled": entry_video_enabled(entry),
            "video_port_configured": bool(
                entry_config_value(entry, CONF_VIDEO_PORT, "")
            ),
            "video_stream_path_configured": bool(
                entry_config_value(entry, CONF_VIDEO_STREAM_PATH, "")
            ),
            "stair_light_configured": bool(
                entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, "")
                or entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, "")
            ),
            "additional_device_activation_count": len(
                entry_config_value(entry, CONF_DEVICE_ACTIVATIONS, []) or []
            ),
            "alarm_entity_configured": bool(_configured_alarm_entity(entry)),
            "weather_entity_configured": bool(_configured_weather_entity(entry)),
            "visitor_ai_configured": visitor_ai_configured(entry),
            "stt_configured": stt_configured(entry),
            "action_count": len(actions) if isinstance(actions, dict) else 0,
            "action_ids_configured": bool(actions),
            "dashboard_entity_count": len(dashboard_entities)
            if isinstance(dashboard_entities, list)
            else 0,
            "dashboard_entity_domains": _entity_domain_counts(dashboard_entities),
            "dashboard_entity_display_override_count": len(dashboard_overrides)
            if isinstance(dashboard_overrides, dict)
            else 0,
        },
        "network": network,
        "installation": _installation_diagnostics(runtime, bundle_status),
        "runtime": {
            "loaded": runtime is not None,
            "loaded_platforms": list(getattr(runtime, "loaded_platforms", ()) or ()),
            "connection": _connection_diagnostics(runtime),
            "agent": _agent_info_diagnostics(runtime),
            "capabilities": _capability_diagnostics(runtime),
            "update": _agent_update_diagnostics(runtime),
            "event_state": _event_state_diagnostics(runtime),
            "media_timeline": _media_timeline_diagnostics(runtime),
            "caches": _cache_diagnostics(runtime),
            "system_metrics": _safe_system_metrics(runtime),
            "display_bridge": _operation_diagnostics(
                runtime.diagnostics.display_bridge_diagnostics
                if runtime is not None
                else None
            ),
            "qml_patch": _safe_status_dict(
                getattr(runtime, "qml_patch_status", {}) if runtime is not None else {}
            ),
            "qml_patch_check": _operation_diagnostics(
                runtime.diagnostics.qml_patch_diagnostics
                if runtime is not None
                else None
            ),
            "device_user": _device_user_diagnostics(runtime),
            "ssh": ssh,
            # Entry-side fact, not device state: it separates "never set up"
            # from "set up once and later lost", which the device status alone
            # cannot answer.
            "media_user_bootstrapped_once": bool(
                entry_config_value(
                    entry,
                    CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED,
                    False,
                )
            ),
            "self_test": _self_test_diagnostics(runtime),
            "media_readiness": _media_readiness_diagnostics(entry, runtime),
            "video_bridge": video_bridge,
            "media_user_setup_entity": _media_user_setup_entity_diagnostics(
                hass,
                entry,
            ),
            "activations": _safe_activation_diagnostics(runtime),
            "assist": assist_diagnostics(runtime),
        },
        "agent_write_diagnostics": _agent_write_diagnostics(entry),
    }


def _entry_diagnostics(entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    return {
        "title_configured": bool(getattr(entry, "title", "")),
        "entry_id_fingerprint": fnv1a64_fingerprint(str(getattr(entry, "entry_id", ""))),
        "version": getattr(entry, "version", None),
        "minor_version": getattr(entry, "minor_version", None),
        "disabled_by": str(getattr(entry, "disabled_by", "") or "") or None,
        "state": str(getattr(entry, "state", "") or "") or None,
    }


def _agent_write_diagnostics(entry: BticinoC300XConfigEntry) -> dict[str, Any] | None:
    """Return safe write diagnostics if runtime data is available."""

    if not hasattr(entry, "runtime_data"):
        return None
    diagnostic_state = (
        entry.runtime_data.diagnostics if entry.runtime_data is not None else None
    )
    diagnostics = getattr(diagnostic_state, "agent_diagnostics", {})
    if not isinstance(diagnostics, Mapping):
        return None
    return {
        **{key: diagnostics.get(key) for key in _SAFE_AGENT_DIAGNOSTIC_KEYS},
        **{
            key: getattr(diagnostic_state, key, None)
            for key in _SAFE_AGENT_DIAGNOSTIC_RUNTIME_KEYS
        },
    }


def _safe_activation_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    """Return non-sensitive configured activation diagnostics."""

    if runtime is None:
        return None
    activations = getattr(runtime, "activations", {})
    if not isinstance(activations, Mapping):
        return None
    items = activations.get("items")
    safe_items: list[dict[str, Any]] = []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, Mapping):
                continue
            safe_items.append(
                {
                    "id": str(item.get("id") or ""),
                    "type": str(item.get("type") or ""),
                    "source": str(item.get("source") or ""),
                    "executable": bool(item.get("executable")),
                    "address_mode": str(item.get("address_mode") or ""),
                    "address_configured": bool(item.get("address")),
                    "unit": item.get("unit"),
                }
            )
    return {
        "enabled": bool(activations.get("enabled")),
        "supported": bool(activations.get("supported")),
        "auto_discover": bool(activations.get("auto_discover")),
        "station": activations.get("station"),
        "count": activations.get("count"),
        "item_count": len(safe_items),
        "items": safe_items,
    }


def _connection_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    state = getattr(runtime, "connection_state", None)
    if state is None:
        return None
    capabilities = getattr(runtime, "capabilities", {})
    return {
        "available": getattr(state, "available", None),
        "state": getattr(state, "connection_state", None),
        "reconnect_count": getattr(state, "reconnect_count", None),
        "last_connection_stage": getattr(state, "last_connection_stage", None),
        "last_reconnect_reason": getattr(state, "last_reconnect_reason", None),
        "last_connection_error": _safe_error_summary(
            getattr(state, "last_connection_error", None)
        ),
        "next_reconnect_delay_seconds": getattr(
            state,
            "next_reconnect_delay_seconds",
            None,
        ),
        "event_subscription": {
            "id_configured": bool(getattr(state, "event_subscription_id", None)),
            "event_count": getattr(state, "event_subscription_event_count", None),
            "callback_scheme": getattr(
                state,
                "event_subscription_callback_scheme",
                None,
            ),
            "callback_host_type": getattr(
                state,
                "event_subscription_callback_host_type",
                None,
            ),
            "callback_is_clean_local_http": _subscription_callback_is_clean(state),
            "callback_is_supported": callback_target_is_supported(
                getattr(state, "event_subscription_callback_scheme", None),
                getattr(state, "event_subscription_callback_host_type", None),
                https_supported=isinstance(capabilities, Mapping)
                and capabilities.get("https_callbacks") is True,
            ),
            "last_attempt_at": _isoformat(
                getattr(state, "event_subscription_last_attempt_at", None)
            ),
            "last_success_at": _isoformat(
                getattr(state, "event_subscription_last_success_at", None)
            ),
            "last_failure_at": _isoformat(
                getattr(state, "event_subscription_last_failure_at", None)
            ),
            "last_error": _safe_error_summary(
                getattr(state, "event_subscription_last_error", None)
            ),
            "last_delivery_error": _safe_error_summary(
                getattr(state, "event_subscription_delivery_error", None)
            ),
        },
    }


def _operation_diagnostics(operation: Any | None) -> dict[str, Any] | None:
    if operation is None:
        return None
    data: dict[str, Any] = {
        "last_attempt_at": _isoformat(getattr(operation, "last_attempt_at", None)),
        "last_success_at": _isoformat(getattr(operation, "last_success_at", None)),
        "last_failure_at": _isoformat(getattr(operation, "last_failure_at", None)),
        "last_error": _safe_error_summary(getattr(operation, "last_error", None)),
    }
    if hasattr(operation, "callback_scheme") or hasattr(operation, "callback_host_type"):
        scheme = getattr(operation, "callback_scheme", None)
        host_type = getattr(operation, "callback_host_type", None)
        data.update(
            {
                "callback_scheme": scheme,
                "callback_host_type": host_type,
                "callback_is_clean_local_http": callback_target_is_clean_local_http(
                    scheme,
                    host_type,
                ),
            }
        )
    return data


async def _async_network_diagnostics(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> dict[str, Any]:
    host = str(entry_config_value(entry, CONF_AGENT_HOST, "") or "").strip()
    try:
        port = int(entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT))
    except (TypeError, ValueError):
        port = DEFAULT_AGENT_PORT
    endpoint = {
        "host_configured": bool(host),
        "host_type": callback_host_type(host),
        "host_is_private_address": _host_private_address(host),
        "port": port,
    }
    callback_base_url = str(
        entry_config_value(entry, CONF_CALLBACK_BASE_URL, "") or ""
    ).strip()
    callback_override = _callback_base_url_diagnostics(callback_base_url)
    if not host:
        return {
            "agent_endpoint": endpoint,
            "callback_base_url_override": callback_override,
            "route": None,
            "same_lan_prefix_guess": None,
            "subscription_callback_expected": "http_or_https_reachable",
        }
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        route = await async_add_executor_job(_route_diagnostics, host, port)
    else:
        route = _route_diagnostics(host, port)
    return {
        "agent_endpoint": endpoint,
        "callback_base_url_override": callback_override,
        "route": route,
        "same_lan_prefix_guess": route.get("same_lan_prefix_guess")
        if isinstance(route, dict)
        else None,
        "subscription_callback_expected": "http_or_https_reachable",
    }


def _callback_base_url_diagnostics(value: str) -> dict[str, Any]:
    parts = urlsplit(value)
    scheme = parts.scheme.strip().lower() or None
    host_type = callback_host_type(parts.hostname)
    return {
        "configured": bool(value),
        "scheme": scheme,
        "host_type": host_type,
        "is_clean_local_http": callback_target_is_clean_local_http(
            scheme,
            host_type,
        )
        if value
        else None,
    }


def _route_diagnostics(host: str, port: int) -> dict[str, Any]:
    result: dict[str, Any] = {
        "resolved": False,
        "selected_source_type": None,
        "selected_target_type": None,
        "same_lan_prefix_guess": None,
        "error": None,
    }
    try:
        candidates = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)
    except OSError as err:
        result["error"] = type(err).__name__
        return result
    result["resolved"] = bool(candidates)
    for family, socktype, proto, _canonname, sockaddr in candidates:
        # Inside the try: a host without IPv6 cannot even create the socket.
        try:
            with socket.socket(family, socktype, proto) as sock:
                sock.connect(sockaddr)
                source = str(sock.getsockname()[0]).split("%", 1)[0]
                target = str(sockaddr[0]).split("%", 1)[0]
        except OSError:
            continue
        source_ip = _ip_address(source)
        target_ip = _ip_address(target)
        result["selected_source_type"] = callback_address_type(source_ip)
        result["selected_target_type"] = callback_address_type(target_ip)
        result["same_lan_prefix_guess"] = _same_lan_prefix_guess(source_ip, target_ip)
        return result
    result["error"] = "no_usable_route"
    return result


async def _async_installer_bundle_status(hass: HomeAssistant) -> dict[str, Any]:
    async_add_executor_job = getattr(hass, "async_add_executor_job", None)
    if callable(async_add_executor_job):
        return cast(dict[str, Any], await async_add_executor_job(installer_bundle_status))
    return installer_bundle_status()


def _installation_diagnostics(
    runtime: Any | None,
    bundle_status: dict[str, Any],
) -> dict[str, Any]:
    connection = _connection_diagnostics(runtime)
    update = _agent_update_diagnostics(runtime)
    return {
        "packaged_agent_bundle_available": bool(bundle_status.get("available")),
        "packaged_agent_bundle_reason": bundle_status.get("reason"),
        "packaged_agent_payload_count": len(bundle_status.get("payloads", []))
        if isinstance(bundle_status.get("payloads"), list)
        else None,
        "runtime_loaded": runtime is not None,
        "agent_reachable": connection.get("available") if connection else None,
        "event_subscription_endpoint_usable": (
            connection.get("event_subscription", {}).get("last_success_at") is not None
            if connection
            else None
        ),
        "agent_update_state": update.get("state") if update else None,
        "agent_update_reason": update.get("reason") if update else None,
    }


def _agent_info_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    info = getattr(runtime, "agent_info", {})
    if not isinstance(info, Mapping):
        return None
    device_id = info.get("device_id")
    return {
        "version": info.get("version"),
        "implementation": info.get("implementation"),
        "api_version": info.get("api_version"),
        "model": info.get("model"),
        "display_kind": info.get("display_kind"),
        "camera": info.get("camera"),
        "model_check": info.get("model_check"),
        "board": info.get("board"),
        "article": info.get("article"),
        "firmware": info.get("firmware"),
        "device_id_configured": bool(device_id),
        "device_id_fingerprint": fnv1a64_fingerprint(str(device_id))
        if device_id
        else None,
    }


def _capability_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    capabilities = getattr(runtime, "capabilities", {})
    if not isinstance(capabilities, Mapping):
        return None
    return {
        str(key): _safe_capability_value(value)
        for key, value in sorted(capabilities.items())
    }


def _safe_capability_value(value: Any) -> Any:
    if isinstance(value, bool):
        return {"supported": value}
    if isinstance(value, Mapping):
        return {
            str(key): item
            for key, item in sorted(value.items())
            if isinstance(item, bool | int | float) or item is None
        }
    return {"configured": value is not None}


def _agent_update_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    update_state = getattr(runtime, "agent_update_state", None)
    if update_state is None:
        return None
    installed_bundle_hash = getattr(update_state, "installed_bundle_hash", None)
    available_bundle_hash = getattr(update_state, "available_bundle_hash", None)
    return {
        "state": getattr(update_state, "state", None),
        "reason": getattr(update_state, "reason", None),
        "update_required": getattr(update_state, "update_required", None),
        "repair_fixable": getattr(update_state, "repair_fixable", None),
        "self_update_supported": getattr(update_state, "self_update_supported", None),
        "installed_version": getattr(update_state, "installed_version", None),
        "available_version": getattr(update_state, "available_version", None),
        "installed_api_version": getattr(update_state, "installed_api_version", None),
        "available_api_version": getattr(update_state, "available_api_version", None),
        "installed_bundle_hash_configured": bool(installed_bundle_hash),
        "available_bundle_hash_configured": bool(available_bundle_hash),
        "bundle_hash_match": (
            installed_bundle_hash == available_bundle_hash
            if installed_bundle_hash and available_bundle_hash
            else None
        ),
    }


def _event_state_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    state = getattr(runtime, "event_state", None)
    if state is None:
        return None
    return {
        "event_sequence": getattr(state, "event_sequence", None),
        "last_event": getattr(state, "last_event", None),
        "last_event_time": getattr(state, "last_event_time", None),
        "video_available": getattr(state, "video_available", None),
        "call_active": getattr(state, "call_active", None),
        "smartphone_forwarding_known": _forwarding_mode(state) is not None,
        # The mode itself, not just "known": it decides the readiness verdict,
        # and without it that verdict can only be reconstructed by elimination.
        "smartphone_forwarding_mode": _forwarding_mode(state),
        "ringer_known": getattr(state, "ringer_muted", None) is not None,
        "ringer_volume_known": getattr(state, "ringer_volume", None) is not None,
        "voicemail_total": getattr(state, "voicemail_total", None),
        "voicemail_unread": getattr(state, "voicemail_unread", None),
        "memos_total": getattr(state, "memos_total", None),
        "memos_unread": getattr(state, "memos_unread", None),
    }


def _forwarding_mode(state: Any) -> str | None:
    """Return the normalized forwarding state, or None when there is no reading."""

    return forwarding_state_from_value(
        getattr(state, "smartphone_forwarding_mode", None)
    )


async def _async_video_bridge_diagnostics(
    entry: BticinoC300XConfigEntry,
    runtime: Any | None,
) -> dict[str, Any] | None:
    """Return the bridge counters that only the video-status endpoint reports.

    One extra request, on a download the user triggers deliberately. Without
    it a stream that never starts looks identical in the report whether go2rtc
    never got that far, the agent refused it, or the device accepted the
    session and then sent nothing.
    """

    if runtime is None or not entry_video_enabled(entry):
        return None
    api = getattr(runtime, "api", None)
    status_call = getattr(api, "async_doorbell_video_status", None)
    if not callable(status_call):
        return None
    try:
        status = await status_call()
    except Exception as err:  # noqa: BLE001 - diagnostics must survive an offline agent
        return {"error": type(err).__name__}
    bridge = status.get("bridge") if isinstance(status, Mapping) else None
    if not isinstance(bridge, Mapping):
        return None
    result: dict[str, Any] = {
        key: bridge.get(key) for key in _VIDEO_BRIDGE_DIAGNOSTIC_KEYS
    }
    # The step a start failed at, but only as a fixed code: anything else the
    # agent might report is not redactable in general and is dropped.
    result["last_error"], result["last_error_at"] = media_error(bridge)
    # last_error is cleared by any session that starts; these stay until a
    # start of the same kind succeeds. A unit's bus address is no secret: the
    # report shows unit ids, which are these addresses, elsewhere too.
    result["station_dial"] = dial_address(bridge.get("station_dial"))
    result["last_start_failure"] = start_failures(bridge)
    level = agent_audio_level(status)
    result["audio_level"] = {
        key: value
        for key in _AUDIO_LEVEL_DIAGNOSTIC_KEYS
        if isinstance(value := level.get(key), int | str) and len(str(value)) <= 32
    }
    result["audio_level_configured"] = {
        "door_level_db": door_audio_level_db(entry),
        "fine_gain_db": audio_fine_gain_db(entry),
    }
    result["video_resolution"] = await _async_video_resolution_diagnostics(entry, api)
    return result


async def _async_video_resolution_diagnostics(entry: BticinoC300XConfigEntry, api: Any) -> dict[str, Any] | None:
    """Which views use High: only the station holds the setting."""

    if not video_resolution_offered(entry):
        return None
    try:
        answer = await api.async_video_resolution()
    except Exception as err:  # noqa: BLE001 - diagnostics must survive an offline agent
        return {"error": type(err).__name__}
    return {key: answer.get(key) for key in ("live_high", "ring_high") if isinstance(answer.get(key), bool)}


def _media_readiness_diagnostics(
    entry: BticinoC300XConfigEntry,
    runtime: Any | None,
) -> dict[str, Any] | None:
    """Return the media-readiness summary the sensor publishes."""

    if runtime is None:
        return None
    try:
        # Already a safe summary, so it is reported as it is: an allowlist here
        # would only make later additions vanish from the report silently.
        return dict(media_readiness(entry))
    except Exception as err:  # noqa: BLE001 - diagnostics must survive partial setup
        # Type only: a failure message is not redactable in general, and this
        # report gets attached to public issues.
        return {"error": type(err).__name__}


def _media_user_setup_entity_diagnostics(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> dict[str, Any]:
    """Describe how the media-user setup switch is registered.

    Reported without the entity id, which carries the user's own device
    naming. "Greyed out" in the UI can mean disabled, or a registry entry the
    integration no longer provides -- these flags tell the two apart.
    """

    result: dict[str, Any] = {
        "registry_available": False,
        "registry_present": False,
        "disabled_by": None,
        "state_present": False,
        "error": None,
    }
    if er is None:
        return result
    try:
        registry = er.async_get(hass)
        if registry is None or not hasattr(registry, "async_get_entity_id"):
            return result
        result["registry_available"] = True
        entity_id = registry.async_get_entity_id(
            "switch",
            DOMAIN,
            entry_entity_unique_id(entry, MEDIA_USER_SETUP_ENTITY_KEY),
        )
        if not isinstance(entity_id, str):
            return result
        result["registry_present"] = True
        registry_entry = registry.async_get(entity_id)
        disabled_by = getattr(registry_entry, "disabled_by", None)
        if disabled_by is not None:
            result["disabled_by"] = str(getattr(disabled_by, "value", disabled_by))
        states = getattr(hass, "states", None)
        result["state_present"] = states is not None and states.get(entity_id) is not None
    except Exception as err:  # noqa: BLE001 - diagnostics must survive partial setup
        result["error"] = type(err).__name__
    return result


def _media_timeline_diagnostics(runtime: Any | None) -> list[dict[str, Any]] | None:
    if runtime is None:
        return None
    timeline = getattr(runtime, "media_timeline", None)
    diagnostics = getattr(timeline, "diagnostics", None)
    if not callable(diagnostics):
        return None
    result = diagnostics()
    if not isinstance(result, list):
        return None
    return result


def _device_user_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    """Return the non-sensitive Home Assistant media-user setup status.

    Mirrors the normalizer's safe key set: presence flags and stable state
    codes only. The device-side SIP realm, AOR and account label stay out, and
    listing the keys explicitly keeps a future field from leaking in silently.
    """

    if runtime is None:
        return None
    status = getattr(runtime, "device_user_status", None)
    if not isinstance(status, Mapping) or not status:
        return None
    data: dict[str, Any] = {
        key: status.get(key) for key in _DEVICE_USER_DIAGNOSTIC_KEYS
    }
    data["device_routing_error"] = _safe_error_summary(status.get("device_routing_error"))
    data["error"] = _safe_error_summary(status.get("error"))
    data["updated_at"] = _isoformat(
        getattr(runtime, "device_user_status_updated_at", None)
    )
    return data


_SSH_DIAGNOSTIC_KEYS = ("running", "state", "manager", "listening", "factory_running")


def _ssh_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    """Return the last SSH state read: whether another tool keeps SSH running."""

    status = getattr(runtime, "ssh_status", None) if runtime is not None else None
    if not isinstance(status, Mapping) or not status:
        return None
    return {key: status.get(key) for key in _SSH_DIAGNOSTIC_KEYS}


async def _async_ssh_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    """Return the SSH state, read now when the SSH switch has not read it.

    The switch reads only while it is enabled. One extra request then, on a
    download the user triggers deliberately: another tool that keeps SSH
    running is the cause of several support cases.
    """

    stored = _ssh_diagnostics(runtime)
    if stored is not None or runtime is None:
        return stored
    capabilities = getattr(runtime, "capabilities", None)
    connection = getattr(runtime, "connection_state", None)
    status_call = getattr(getattr(runtime, "api", None), "async_ssh_status", None)
    if (
        not isinstance(capabilities, Mapping)
        or not maintenance_action_is_advertised(capabilities, "ssh_start")
        or getattr(connection, "available", True) is False
        or not callable(status_call)
    ):
        return None
    try:
        status = await status_call()
    except Exception:  # noqa: BLE001 - diagnostics must survive an offline agent
        return None
    if not isinstance(status, Mapping):
        return None
    return {key: status.get(key) for key in _SSH_DIAGNOSTIC_KEYS}


def _self_test_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    """Return the self-test verdict with every check's reason code.

    A failed self-test is the one issue class where the reason code *is* the
    diagnosis, so keep all checks -- but only verdict and reason code, never
    the per-check details, which carry device paths and file state.
    """

    if runtime is None:
        return None
    status = getattr(runtime, "self_test_status", None)
    if not isinstance(status, Mapping) or not status:
        return None
    checks = status.get("checks")
    return {
        "ok": status.get("ok"),
        "agent_version": status.get("agent_version"),
        "api_version": status.get("api_version"),
        "firmware_family": status.get("firmware_family"),
        "updated_at": _isoformat(getattr(runtime, "self_test_status_updated_at", None)),
        "checks": {
            str(name): {
                "ok": check.get("ok") if isinstance(check, Mapping) else None,
                "reason": check.get("reason") if isinstance(check, Mapping) else None,
            }
            for name, check in sorted(checks.items())
        }
        if isinstance(checks, Mapping)
        else None,
    }


def _cache_diagnostics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    messages = getattr(runtime, "answering_machine_messages", {})
    memos = getattr(runtime, "memos", {})
    return {
        "agent_diagnostics_updated_at": _isoformat(
            getattr(runtime.diagnostics, "agent_diagnostics_updated_at", None)
        ),
        "system_metrics_updated_at": _isoformat(
            getattr(runtime, "system_metrics_updated_at", None)
        ),
        "answering_machine_messages_updated_at": _isoformat(
            getattr(runtime, "answering_machine_messages_updated_at", None)
        ),
        "answering_machine_message_count": _sequence_count(
            messages.get("messages") if isinstance(messages, Mapping) else None
        ),
        "memos_updated_at": _isoformat(getattr(runtime, "memos_updated_at", None)),
        "text_memo_count": _sequence_count(
            memos.get("text") if isinstance(memos, Mapping) else None
        ),
        "voice_memo_count": _sequence_count(
            memos.get("voice") if isinstance(memos, Mapping) else None
        ),
    }


def _safe_system_metrics(runtime: Any | None) -> dict[str, Any] | None:
    if runtime is None:
        return None
    metrics = getattr(runtime, "system_metrics", {})
    if not isinstance(metrics, Mapping):
        return None
    return {
        key: metrics.get(key)
        for key in (
            "cpu_count",
            "cpu_usage_percent",
            "load_1m",
            "load_5m",
            "load_15m",
            "load_1m_percent",
            "memory_total_kb",
            "memory_available_kb",
            "memory_used_kb",
            "memory_usage_percent",
            "temperature_c",
            "temperature_source",
            "wifi_connected",
            "wifi_power_save",
            "wifi_signal_dbm",
            "wifi_tx_bitrate_mbps",
            "wifi_rx_bitrate_mbps",
            "wifi_frequency_mhz",
        )
    }


def _safe_status_dict(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    return {
        str(key): item
        for key, item in sorted(value.items())
        if not _is_sensitive_key(str(key))
        and not isinstance(item, dict | list | tuple | set)
    }


def _configured_alarm_entity(entry: BticinoC300XConfigEntry) -> str:
    value = entry.options.get(CONF_ALARM_ENTITY_ID) or entry.data.get(
        CONF_ALARM_ENTITY_ID,
        "",
    )
    return value if isinstance(value, str) else ""


def _configured_weather_entity(entry: BticinoC300XConfigEntry) -> str:
    value = entry.options.get(CONF_WEATHER_ENTITY_ID) or entry.data.get(
        CONF_WEATHER_ENTITY_ID,
        "",
    )
    return value if isinstance(value, str) else ""


def _entity_domain_counts(values: Any) -> dict[str, int]:
    if not isinstance(values, list):
        return {}
    counts: dict[str, int] = {}
    for value in values:
        if not isinstance(value, str) or "." not in value:
            continue
        domain = value.split(".", 1)[0]
        counts[domain] = counts.get(domain, 0) + 1
    return dict(sorted(counts.items()))


def _sequence_count(value: Any) -> int | None:
    return len(value) if isinstance(value, list | tuple) else None


def _isoformat(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        return value
    return None


def _safe_error_summary(value: Any) -> dict[str, str | None] | None:
    if not value:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    error_type, separator, message = text.partition(":")
    if not _looks_like_error_type(error_type):
        # Free text from the agent, not "Type: message": nothing in it can be
        # told apart from an address or a name, so all of it is redacted.
        return {"type": None, "message": _redact_error_message(text)}
    return {
        "type": error_type,
        "message": _redact_error_message(message if separator else ""),
    }


def _looks_like_error_type(value: str) -> bool:
    """Tell "ClientError" or "aiohttp.ClientError" from a dotted host name."""

    if len(value) > 80 or not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", value):
        return False
    # A class path ends in a class name; "c300x.fritz.box" does not.
    return "." not in value or value.rsplit(".", 1)[1][:1].isupper()


_IPV6_CANDIDATE = re.compile(
    r"(?<![\w.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,}(?:\.\d{1,3}){0,3}(?:%[\w.-]+)?"
)


def _redact_ipv6(match: re.Match[str]) -> str:
    candidate = match.group(0)
    address = candidate.split("%", 1)[0]
    if _ip_address(address) is not None:
        return "<ipv6>"
    # "2001:db8::5:8080" written without brackets: the last group is a port.
    head, _, port = address.rpartition(":")
    if port.isdecimal() and _ip_address(head) is not None:
        return "<ipv6>"
    return candidate


def _redact_error_message(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    text = re.sub(r"\b[a-z][a-z0-9+.-]*://\S+", "<url>", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<ipv4>", text)
    text = re.sub(
        r"\[[0-9a-f:.%]+\](?::\d{1,5})?",
        "<ipv6>",
        text,
        flags=re.IGNORECASE,
    )
    # Before the host name rules: they would take the first group of an
    # unbracketed address for a name and leave the rest in the text.
    text = _IPV6_CANDIDATE.sub(_redact_ipv6, text)
    text = re.sub(
        r"\b(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*(?::\d{1,5})?\b",
        "<hostname>",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<=\bhost\s)[a-z0-9-]+(?::\d{1,5})?\b",
        "<hostname>",
        text,
        flags=re.IGNORECASE,
    )
    words = []
    for word in text.split():
        clean = word.strip("[](),;'\"")
        if ":" in clean and _ip_address(clean.split("%", 1)[0]) is not None:
            words.append(word.replace(clean, "<ipv6>"))
        else:
            words.append(word)
    return " ".join(words)[:180]


def _is_sensitive_key(key: str) -> bool:
    clean = key.lower()
    return any(part in clean for part in _SENSITIVE_KEY_PARTS)


def _subscription_callback_is_clean(state: Any) -> bool | None:
    scheme = getattr(state, "event_subscription_callback_scheme", None)
    host_type = getattr(state, "event_subscription_callback_host_type", None)
    return callback_target_is_clean_local_http(scheme, host_type)


def _host_private_address(host: str) -> bool | None:
    address = _ip_address(clean_callback_host(host))
    return address.is_private if address is not None else None


def _ip_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def _same_lan_prefix_guess(
    source: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
    target: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
) -> bool | None:
    if source is None or target is None or source.version != target.version:
        return None
    prefix = 24 if source.version == 4 else 64
    source_network = ipaddress.ip_network(f"{source}/{prefix}", strict=False)
    target_network = ipaddress.ip_network(f"{target}/{prefix}", strict=False)
    return source_network == target_network

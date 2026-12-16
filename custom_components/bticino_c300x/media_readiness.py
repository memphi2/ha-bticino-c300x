"""Read-only media readiness aggregation for BTicino C300X."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .callback_target import callback_target_is_supported
from .capabilities import capability_is_supported
from .const import (
    CONF_VIDEO_ENABLED,
    SMARTPHONE_FORWARDING_MODE_ENABLED,
    SMARTPHONE_FORWARDING_MODE_HOME_ASSISTANT,
    SMARTPHONE_FORWARDING_STATE_UNPROVISIONED,
)
from .device_user import device_user_ready, routing_reboot_required
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry
from .forwarding import forwarding_state_from_value
from .media_setup import (
    ACTIVE_ROUTE_CHECK,
    ACTIVE_ROUTE_SELF_TEST_REASONS,
    BLOCKED_BEFORE_BLOCK_REASONS,
    media_readiness_action,
    self_test_failure_is_optional_ipv6_only,
)
from .smartphone_ring_ha import reported_ring_route

MEDIA_READINESS_STATUS_OPTIONS = ("ready", "warning", "blocked", "unavailable")
MEDIA_READINESS_REQUIRED_SELF_TEST_CHECKS = (
    "capabilities",
    "firewall",
    "rtsp",
    "talkback_rtp",
    "homeassistant_user",
    "device_routing",
    "startup",
)


def media_readiness(entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    """Return a read-only readiness summary for local media features."""

    runtime_data = entry.runtime_data
    connection_state = getattr(runtime_data, "connection_state", None)
    capabilities = getattr(runtime_data, "capabilities", {})
    self_test = getattr(runtime_data, "self_test_status", {})
    checks = self_test.get("checks") if isinstance(self_test, Mapping) else None
    if not isinstance(checks, Mapping):
        checks = {}

    failed: list[str] = []
    warnings: list[str] = []
    agent_reachable = bool(getattr(connection_state, "available", False))
    if not agent_reachable:
        failed.append("agent_reachable")

    video_enabled = bool(entry_config_value(entry, CONF_VIDEO_ENABLED, False))
    ring_call_supported = capability_is_supported(capabilities, "doorbell_call")
    home_call_supported = capability_is_supported(capabilities, "home_call")
    doorbell_video_supported = capability_is_supported(capabilities, "doorbell_video")
    media_capability_active = any(
        (doorbell_video_supported, ring_call_supported, home_call_supported)
    )
    if video_enabled and not media_capability_active:
        warnings.append("media_capabilities_missing")

    check_results = {
        name: self_test_check_ok(checks, name)
        for name in MEDIA_READINESS_REQUIRED_SELF_TEST_CHECKS
    }
    for name, ok in check_results.items():
        if ok is False:
            reason = self_test_check_reason(checks, name)
            if self_test_failure_is_optional_ipv6_only(name, reason, checks):
                warnings.append(f"{name}:optional_ipv6")
            elif reason in ACTIVE_ROUTE_SELF_TEST_REASONS:
                # One cause, not a media-user problem a repair could fix.
                if ACTIVE_ROUTE_CHECK not in failed:
                    failed.append(ACTIVE_ROUTE_CHECK)
            elif reason in BLOCKED_BEFORE_BLOCK_REASONS:
                warnings.append(f"{name}:blocked_before_block")
            else:
                failed.append(name)
    if isinstance(self_test, Mapping) and not self_test:
        warnings.append("self_test_not_loaded")

    # Read defensively like every other runtime field here, and normalized:
    # several writers feed this field, and a sentinel such as "unknown" means
    # "no reading", not "not Home Assistant".
    forwarding_state = forwarding_state_from_value(
        getattr(getattr(runtime_data, "event_state", None), "smartphone_forwarding_mode", None)
    )
    device_user_status = getattr(runtime_data, "device_user_status", {})
    if routing_reboot_required(device_user_status):
        warnings.append("station_reboot_required")
    ring_route = reported_ring_route(device_user_status) if isinstance(device_user_status, Mapping) else None
    forwarding_homeassistant = forwarding_state == SMARTPHONE_FORWARDING_MODE_HOME_ASSISTANT or (
        forwarding_state == SMARTPHONE_FORWARDING_MODE_ENABLED and ring_route is True
        and device_user_status.get("routes_consistent") is True
    )
    if ring_call_supported and forwarding_state is not None and not forwarding_homeassistant:
        # Forwarding selects the incoming Ring Call target. It does not gate
        # on-demand video, Home Call, or talkback, and may intentionally remain
        # on Smartphone so the app keeps receiving calls.
        warnings.append(
            "forwarding_unprovisioned"
            if forwarding_state == SMARTPHONE_FORWARDING_STATE_UNPROVISIONED
            else "forwarding_homeassistant"
        )
    elif ring_call_supported and forwarding_state is None:
        warnings.append("forwarding_unknown")

    callback_url_ok = event_callback_ready(
        connection_state,
        https_supported=isinstance(capabilities, Mapping)
        and capabilities.get("https_callbacks") is True,
    )
    if callback_url_ok is False:
        failed.append("callback_url")
    elif callback_url_ok is None:
        warnings.append("callback_url_unknown")

    status = "ready"
    if failed:
        status = "blocked"
    elif warnings:
        status = "warning"
    if not agent_reachable:
        status = "unavailable"

    agent_info = getattr(runtime_data, "agent_info", {})
    agent_version = agent_info.get("version") if isinstance(agent_info, Mapping) else None
    firewall = checks.get("firewall")
    blocked_ports = []
    if isinstance(firewall, Mapping):
        for field, port, protocol in (
            ("api_tcp_ok", "api_port", "TCP"),
            ("rtsp_tcp_ok", "rtsp_port", "TCP"),
            ("talkback_udp_ok", "talkback_rtp_port", "UDP"),
        ):
            if firewall.get(field) is False and type(firewall.get(port)) is int:
                blocked_ports.append(f"{protocol} {firewall[port]}")
    return {
        "status": status,
        "agent_reachable": agent_reachable,
        "agent_version_ok": bool(agent_version) if agent_reachable else False,
        "agent_version": agent_version,
        "media_user_ok": media_user_ready(
            getattr(runtime_data, "device_user_status", {}),
            checks,
        ),
        "forwarding_homeassistant": forwarding_homeassistant,
        "forwarding_state": forwarding_state,
        "smartphone_ring_ha": ring_route,
        "rtsp_ok": check_results["rtsp"],
        "firewall_ok": check_results["firewall"],
        "firewall_blocked_ports": blocked_ports,
        "webrtc_available": video_enabled and doorbell_video_supported,
        "https_microphone_requirement": "secure_context_required_for_microphone",
        "talkback_rtp_ok": check_results["talkback_rtp"],
        "callback_url_ok": callback_url_ok,
        "ring_call_supported": ring_call_supported,
        "home_call_supported": home_call_supported,
        "doorbell_video_supported": doorbell_video_supported,
        "video_enabled": video_enabled,
        "self_test_ok": self_test.get("ok") if isinstance(self_test, Mapping) else None,
        "failed_checks": failed,
        "warnings": warnings,
        "recommended_action": media_readiness_action(status, failed, warnings),
    }


def self_test_check_ok(checks: Mapping[str, Any], name: str) -> bool | None:
    """Return the normalized boolean result for one self-test check."""

    check = checks.get(name)
    if not isinstance(check, Mapping):
        return None
    ok = check.get("ok")
    return ok if isinstance(ok, bool) else None


def self_test_check_reason(checks: Mapping[str, Any], name: str) -> str:
    """Return one self-test check reason code."""

    check = checks.get(name)
    if not isinstance(check, Mapping):
        return ""
    reason = check.get("reason")
    return reason if isinstance(reason, str) else ""


def media_user_ready(
    device_user_status: Mapping[str, Any],
    checks: Mapping[str, Any],
) -> bool | None:
    """Return whether the dedicated media user and route state are ready."""

    if isinstance(device_user_status, Mapping) and device_user_status.get("device_routing_current") is False:
        return False
    user_check = self_test_check_ok(checks, "homeassistant_user")
    routing_check = self_test_check_ok(checks, "device_routing")
    if user_check is not None or routing_check is not None:
        return user_check is not False and routing_check is not False
    if not isinstance(device_user_status, Mapping):
        return None
    return device_user_ready(device_user_status)


def event_callback_ready(
    connection_state: Any, *, https_supported: bool = False
) -> bool | None:
    """Return whether the agent callback target is known-good."""

    if getattr(connection_state, "event_subscription_last_success_at", None) is not None:
        return True
    if getattr(connection_state, "event_subscription_last_error", None):
        return False
    scheme = getattr(connection_state, "event_subscription_callback_scheme", None)
    host_type = getattr(connection_state, "event_subscription_callback_host_type", None)
    if scheme is None and host_type is None:
        return None
    return callback_target_is_supported(
        scheme, host_type, https_supported=https_supported
    )

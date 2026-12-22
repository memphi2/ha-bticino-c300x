"""Home Assistant Repairs issue helpers for BTicino C300X."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .action import ActionValidationError, validate_action_map
from .agent_update import agent_update_repair_placeholders
from .api_errors import FOREIGN_ACTIVE_ROUTE, UNSUPPORTED_ACTIVE_ROUTE
from .c100x_display_activation import (
    ROLLED_BACK_ISSUE as C100X_DISPLAY_ROLLED_BACK_ISSUE,
)
from .callback_target import callback_target_is_supported
from .callback_url import ha_serves_only_https
from .capabilities import capability_is_supported, maintenance_action_is_advertised
from .card_inventory import card_setup_handled
from .const import (
    CONF_ACTIONS,
    CONF_ALARM_ENTITY_ID,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    DOMAIN,
)
from .device_user import (
    device_user_repair_reason,
    device_user_route_refusal,
    routing_reboot_required,
)
from .display_activation import (
    display_activation_confirmed,
    display_restart_pending,
    display_unsupported,
)
from .entry_config import entry_config_value, entry_video_enabled
from .entry_types import BticinoC300XConfigEntry
from .media_readiness import media_readiness
from .media_setup import (
    BLOCKED_BEFORE_BLOCK_REASONS,
    media_setup_fixable_checks,
    media_setup_has_non_device_user_failure,
    media_setup_has_only_device_user_failures,
    self_test_route_refusal,
    summarize_self_test_failures,
)
from .model_names import C100X, MODEL, entry_model
from .patch_hold import patches_held
from .smartphone_ring_ha import RING_HA_MISMATCH, ring_route_mismatch

er: Any
try:
    from homeassistant.helpers import entity_registry as er
except (ImportError, ModuleNotFoundError):  # pragma: no cover - local test stubs
    er = None

INVALID_ACTION_MAP_ISSUE = "invalid_action_map"
MISSING_ALARM_ENTITY_ISSUE = "missing_alarm_entity"
FRONTEND_CARD_SETUP_HINT_ISSUE = "frontend_card_setup_hint"
AGENT_CAPABILITY_MISMATCH_ISSUE = "agent_capability_mismatch"
DEVICE_AGENT_UPDATE_REQUIRED_ISSUE = "device_agent_update_required"
DEVICE_AGENT_STARTUP_DISABLED_ISSUE = "device_agent_startup_disabled"
DEVICE_AGENT_SELF_TEST_FAILED_ISSUE = "device_agent_self_test_failed"
FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE = "firewall_blocked_before_block"
DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE = "device_agent_ui_event_watchdog"
UNSUPPORTED_CALLBACK_URL_ISSUE = "unsupported_callback_url"
CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE = "callback_certificate_untrusted"
# Its text for an HA that answers only on https: no http address to advise.
CALLBACK_CERTIFICATE_UNTRUSTED_HTTPS_ONLY = "callback_certificate_untrusted_https_only"
CALLBACK_ADDRESS_UNAVAILABLE_ISSUE = "callback_address_unavailable"
# The agent's identifier for a failed certificate check of an HTTPS callback.
_CALLBACK_CERTIFICATE_INVALID = "https_certificate_invalid"
CALLBACK_HTTPS_UNREACHABLE_ISSUE = "callback_https_unreachable"
# hassfest refuses URLs in translation strings.
_ADDRESS_EXAMPLES = {
    "http_example": "http://192.0.2.10:8123",
    "https_example": "https://ha.example.com:8123",
}
# The agent's identifiers for an https delivery that reached no server:
# name lookup, connection or TLS handshake (transfer), or no answer in time.
_CALLBACK_HTTPS_UNREACHABLE_ERRORS = frozenset({"https_transfer_failed", "https_timeout"})
DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE = "device_core_qml_hook_required"
# The core hook issue while an update or install owes display steps.
DEVICE_DISPLAY_FOLLOWUP_TRANSLATION = "device_display_followup_pending"
DEVICE_DISPLAY_UNSUPPORTED_ISSUE = "device_display_unsupported"
# The agent left its patches off after starts that never got ready.
PATCHES_HELD_ISSUE = "patches_held"
DASHBOARD_TOUCH_REPAIR = "dashboard_touch_repair_required"
STATION_REPAIRS = {"retry_display": "qml_patch_status", "restore_routing": "device_user_status"}
DEVICE_USER_REQUIRED_ISSUE = "device_user_required"
STATION_REBOOT_REQUIRED_ISSUE = "station_reboot_required"
MEDIA_SETUP_REPAIR_REQUIRED_ISSUE = "media_setup_repair_required"
MEDIA_WATCHDOG_TIMEOUT_ISSUE = "media_watchdog_timeout"
# The agent refuses the active SIP route: another tool replaced route.conf
# (foreign, the way out is a reflash), or it cannot read or does not know it.
FOREIGN_ACTIVE_ROUTE_ISSUE = FOREIGN_ACTIVE_ROUTE
UNSUPPORTED_ACTIVE_ROUTE_ISSUE = UNSUPPORTED_ACTIVE_ROUTE
# 3.1.0 moved the doorbell entities to outdoor unit devices and removed
# services; what users must redo, shown once until dismissed.
OUTDOOR_UNITS_BREAKING_CHANGE_ISSUE = "outdoor_units_breaking_change"
# The outdoor unit the station camera dials did not answer the station.
VIEW_UNIT_NO_ANSWER_ISSUE = "view_unit_no_answer"
_MIGRATION_GUIDE_URL = "https://github.com/memphi2/ha-bticino-c300x/blob/v3.1.0/docs/migrate-to-3.1.md"
ALL_REPAIR_ISSUES = frozenset(
    {
        INVALID_ACTION_MAP_ISSUE,
        DASHBOARD_TOUCH_REPAIR,
        PATCHES_HELD_ISSUE,
        MISSING_ALARM_ENTITY_ISSUE,
        FRONTEND_CARD_SETUP_HINT_ISSUE,
        AGENT_CAPABILITY_MISMATCH_ISSUE,
        DEVICE_AGENT_UPDATE_REQUIRED_ISSUE,
        DEVICE_AGENT_STARTUP_DISABLED_ISSUE,
        DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
        FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE,
        DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE,
        UNSUPPORTED_CALLBACK_URL_ISSUE,
        CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE,
        CALLBACK_ADDRESS_UNAVAILABLE_ISSUE,
        CALLBACK_HTTPS_UNREACHABLE_ISSUE,
        DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
        DEVICE_DISPLAY_UNSUPPORTED_ISSUE,
        *STATION_REPAIRS,
        DEVICE_USER_REQUIRED_ISSUE,
        STATION_REBOOT_REQUIRED_ISSUE,
        MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        MEDIA_WATCHDOG_TIMEOUT_ISSUE,
        FOREIGN_ACTIVE_ROUTE_ISSUE,
        UNSUPPORTED_ACTIVE_ROUTE_ISSUE,
        OUTDOOR_UNITS_BREAKING_CHANGE_ISSUE,
        VIEW_UNIT_NO_ANSWER_ISSUE,
        C100X_DISPLAY_ROLLED_BACK_ISSUE,
    }
)


def repair_issue_id(issue_type: str, entry_id: str) -> str:
    """Return the stable Repairs issue ID for one config entry and issue type."""

    return f"{issue_type}_{entry_id}"


@callback
def async_sync_entry_repair_issues(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Synchronize actionable Repairs issues for a loaded config entry."""

    _sync_action_map_issue(hass, entry)
    _sync_missing_alarm_entity_issue(hass, entry)
    async_sync_frontend_card_setup_hint_issue(hass, entry)
    _sync_agent_capability_issue(hass, entry)
    _sync_device_agent_update_issue(hass, entry)
    _sync_device_agent_startup_issue(hass, entry)
    _sync_device_agent_self_test_issue(hass, entry)
    _sync_firewall_blocked_before_block_issue(hass, entry)
    _sync_device_agent_ui_event_watchdog_issue(hass, entry)
    _sync_unsupported_callback_url_issue(hass, entry)
    _sync_callback_certificate_issue(hass, entry)
    _sync_callback_address_issue(hass, entry)
    _sync_callback_unreachable_issue(hass, entry)
    from .maintenance_policy import pending_repair

    for key, attribute in STATION_REPAIRS.items():
        status = getattr(entry.runtime_data, attribute, None)
        if isinstance(status, Mapping) and pending_repair(entry, key, status):
            _create_issue(hass, entry, key, severity=ir.IssueSeverity.WARNING, is_fixable=True)
        else:
            async_delete_repair_issue(hass, entry.entry_id, key)
    held = _sync_patches_held_issue(hass, entry)
    if held:
        # Its restart brings the display pages back as well.
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE)
    else:
        _sync_device_core_qml_hook_issue(hass, entry)
    _sync_unsupported_active_route_issue(hass, entry)
    if routing_reboot_required(getattr(entry.runtime_data, "device_user_status", None)):
        _create_issue(hass, entry, STATION_REBOOT_REQUIRED_ISSUE, severity=ir.IssueSeverity.WARNING)
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        async_delete_repair_issue(hass, entry.entry_id, MEDIA_SETUP_REPAIR_REQUIRED_ISSUE)
        return
    async_delete_repair_issue(hass, entry.entry_id, STATION_REBOOT_REQUIRED_ISSUE)
    if held:
        # The station takes no media setup change then; the held Repair's
        # restart brings the routing and the firewall rules back.
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        async_delete_repair_issue(hass, entry.entry_id, MEDIA_SETUP_REPAIR_REQUIRED_ISSUE)
        return
    _sync_device_user_issue(hass, entry)
    _sync_media_setup_repair_issue(hass, entry)


@callback
def async_clear_entry_repair_issues(
    hass: HomeAssistant,
    entry_id: str,
) -> None:
    """Clear all Repairs issues for a config entry."""

    for issue_type in ALL_REPAIR_ISSUES:
        async_delete_repair_issue(hass, entry_id, issue_type)


@callback
def async_delete_repair_issue(
    hass: HomeAssistant,
    entry_id: str,
    issue_type: str,
) -> None:
    """Delete one C300X Repairs issue."""

    if issue_type not in ALL_REPAIR_ISSUES:
        return
    ir.async_delete_issue(
        hass=hass,
        domain=DOMAIN,
        issue_id=repair_issue_id(issue_type, entry_id),
    )


@callback
def async_create_touch_repair(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Keep the recovery instructions across reloads until touch is configured again."""
    _create_issue(hass, entry, DASHBOARD_TOUCH_REPAIR, severity=ir.IssueSeverity.WARNING, is_persistent=True)


@callback
def async_create_media_watchdog_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *,
    reason: str,
    cpu_percent: float | None,
    duration_seconds: int,
) -> None:
    """Create a Repairs issue after HA stopped media because of device CPU load."""

    cpu_text = "unknown" if cpu_percent is None else f"{cpu_percent:.1f}"
    _create_issue(
        hass,
        entry,
        MEDIA_WATCHDOG_TIMEOUT_ISSUE,
        severity=ir.IssueSeverity.ERROR,
        placeholders={
            "reason": reason,
            "cpu_percent": cpu_text,
            "duration_seconds": str(duration_seconds),
        },
    )


def async_create_breaking_change_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Tell once what the move to outdoor unit devices asks of the user."""

    _create_issue(
        hass,
        entry,
        OUTDOOR_UNITS_BREAKING_CHANGE_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        is_persistent=True,
        learn_more_url=_MIGRATION_GUIDE_URL,
    )


@callback
def async_create_view_unit_no_answer_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *,
    address: str,
    time: str,
) -> None:
    """Tell that the outdoor unit at ``address`` did not answer the station's view request."""

    _create_issue(
        hass,
        entry,
        VIEW_UNIT_NO_ANSWER_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        placeholders={"address": address, "time": time},
    )


def _sync_action_map_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    try:
        validate_action_map(entry.options.get(CONF_ACTIONS, {}))
    except ActionValidationError as err:
        _create_issue(
            hass,
            entry,
            INVALID_ACTION_MAP_ISSUE,
            severity=ir.IssueSeverity.ERROR,
            placeholders={"error": str(err)},
        )
        return
    async_delete_repair_issue(hass, entry.entry_id, INVALID_ACTION_MAP_ISSUE)


def _sync_missing_alarm_entity_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    alarm_entity_id = _configured_alarm_entity_id(entry)
    if not alarm_entity_id:
        async_delete_repair_issue(hass, entry.entry_id, MISSING_ALARM_ENTITY_ISSUE)
        return
    if _entity_exists(hass, alarm_entity_id):
        async_delete_repair_issue(hass, entry.entry_id, MISSING_ALARM_ENTITY_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        MISSING_ALARM_ENTITY_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        placeholders={"entity_id": alarm_entity_id},
    )


@callback
def async_sync_frontend_card_setup_hint_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Offer card setup for station targets not yet considered by the user."""

    capabilities = getattr(entry.runtime_data, "capabilities", {})
    from .card_targets import card_offer

    offer = card_offer(hass, entry)
    if not offer.extras and (not isinstance(capabilities, dict) or not capability_is_supported(capabilities, "doorbell_video")):
        async_delete_repair_issue(hass, entry.entry_id, FRONTEND_CARD_SETUP_HINT_ISSUE)
        return
    if card_setup_handled(entry, offer.keys):
        async_delete_repair_issue(hass, entry.entry_id, FRONTEND_CARD_SETUP_HINT_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        FRONTEND_CARD_SETUP_HINT_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        is_fixable=True,
    )


def _sync_agent_capability_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    connection_state = getattr(entry.runtime_data, "connection_state", None)
    if connection_state is not None and not getattr(connection_state, "available", True):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            AGENT_CAPABILITY_MISMATCH_ISSUE,
        )
        return
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    if isinstance(capabilities, dict) and capabilities:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            AGENT_CAPABILITY_MISMATCH_ISSUE,
        )
        return
    _create_issue(
        hass,
        entry,
        AGENT_CAPABILITY_MISMATCH_ISSUE,
        severity=ir.IssueSeverity.ERROR,
        is_fixable=True,
        translation_key=DEVICE_AGENT_UPDATE_REQUIRED_ISSUE,
        placeholders=agent_update_repair_placeholders(
            getattr(entry.runtime_data, "agent_update_state", None),
            entry.runtime_data,
        ),
    )


def _sync_device_agent_update_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    update_state = getattr(entry.runtime_data, "agent_update_state", None)
    if update_state is None or not getattr(update_state, "update_required", False):
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_AGENT_UPDATE_REQUIRED_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        DEVICE_AGENT_UPDATE_REQUIRED_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        is_fixable=getattr(update_state, "repair_fixable", False),
        placeholders=agent_update_repair_placeholders(update_state, entry.runtime_data),
    )


def _sync_device_agent_startup_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    diagnostics = (
        runtime_data.diagnostics.agent_diagnostics if runtime_data is not None else None
    )
    if not isinstance(diagnostics, Mapping):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_STARTUP_DISABLED_ISSUE,
        )
        return
    if diagnostics.get("agent_init_link_ok") is not False:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_STARTUP_DISABLED_ISSUE,
        )
        return
    _create_issue(
        hass,
        entry,
        DEVICE_AGENT_STARTUP_DISABLED_ISSUE,
        severity=ir.IssueSeverity.WARNING,
    )


def _sync_patches_held_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> bool:
    """Return whether the station runs without its patches and the Repair is shown."""

    if not patches_held(entry):
        async_delete_repair_issue(hass, entry.entry_id, PATCHES_HELD_ISSUE)
        return False
    _create_issue(hass, entry, PATCHES_HELD_ISSUE, severity=ir.IssueSeverity.WARNING, is_fixable=True)
    return True


def _sync_firewall_blocked_before_block_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Explain a custom rule that stops the media ports before ours.

    Applying the Firewall switch cannot fix this, so the issue only tells
    the user what to change on the station; it offers no fix.
    """

    status = getattr(getattr(entry, "runtime_data", None), "self_test_status", None)
    checks = status.get("checks") if isinstance(status, Mapping) else None
    firewall = checks.get("firewall") if isinstance(checks, Mapping) else None
    if (
        not entry_video_enabled(entry)
        or not isinstance(firewall, Mapping)
        or firewall.get("reason") not in BLOCKED_BEFORE_BLOCK_REASONS
    ):
        async_delete_repair_issue(hass, entry.entry_id, FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE,
        severity=ir.IssueSeverity.WARNING,
    )


def _sync_device_agent_self_test_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    connection_state = getattr(runtime_data, "connection_state", None)
    if connection_state is not None and not getattr(connection_state, "available", True):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
        )
        return
    status = getattr(runtime_data, "self_test_status", None)
    if not isinstance(status, Mapping) or status.get("ok") is not False:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
        )
        return
    checks = status.get("checks")
    failed: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    if isinstance(checks, Mapping):
        summary = summarize_self_test_failures(checks)
        failed = summary.failed
        reasons = summary.reasons
        actions = summary.actions
    if not failed:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
        )
        return
    _create_issue(
        hass,
        entry,
        DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        placeholders={
            "failed_checks": ", ".join(failed) if failed else "unknown",
            "reasons": "; ".join(reasons) if reasons else "unknown",
            "actions": "; ".join(actions)
            if actions
            else "Check the C300X device-agent diagnostic entities and reload the integration after fixing the device-agent setup.",
        },
    )


def _sync_device_agent_ui_event_watchdog_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    diagnostics = (
        runtime_data.diagnostics.agent_diagnostics if runtime_data is not None else None
    )
    if not isinstance(diagnostics, Mapping):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE,
        )
        return
    waiters = diagnostics.get("ui_event_waiters")
    capacity = diagnostics.get("ui_event_waiter_capacity")
    active_saturation = (
        isinstance(waiters, int)
        and isinstance(capacity, int)
        and capacity > 0
        and waiters >= capacity
    )
    if not active_saturation:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE,
        )
        return
    overflows = diagnostics.get("ui_event_waiter_overflows")
    _create_issue(
        hass,
        entry,
        DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        placeholders={
            "overflows": str(overflows) if isinstance(overflows, int) else "unknown",
            "waiters": str(waiters),
            "capacity": str(capacity),
        },
    )


def _sync_unsupported_callback_url_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    callback_problem = _callback_problem(entry)
    if callback_problem is None:
        async_delete_repair_issue(hass, entry.entry_id, UNSUPPORTED_CALLBACK_URL_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        UNSUPPORTED_CALLBACK_URL_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        is_fixable=True,
        placeholders=callback_problem,
    )


def _sync_callback_certificate_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    # No fix button: only the user can change the address or the certificate.
    state = getattr(getattr(entry, "runtime_data", None), "connection_state", None)
    if (
        getattr(state, "event_subscription_callback_scheme", None) != "https"
        or getattr(state, "event_subscription_delivery_error", None)
        != _CALLBACK_CERTIFICATE_INVALID
    ):
        async_delete_repair_issue(hass, entry.entry_id, CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE,
        severity=ir.IssueSeverity.ERROR,
        placeholders=_ADDRESS_EXAMPLES,
        translation_key=(
            CALLBACK_CERTIFICATE_UNTRUSTED_HTTPS_ONLY
            if ha_serves_only_https(hass)
            else None
        ),
    )


def _sync_callback_unreachable_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    state = getattr(getattr(entry, "runtime_data", None), "connection_state", None)
    if (
        getattr(state, "event_subscription_callback_scheme", None) != "https"
        or getattr(state, "event_subscription_delivery_error", None)
        not in _CALLBACK_HTTPS_UNREACHABLE_ERRORS
    ):
        async_delete_repair_issue(hass, entry.entry_id, CALLBACK_HTTPS_UNREACHABLE_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        CALLBACK_HTTPS_UNREACHABLE_ISSUE,
        severity=ir.IssueSeverity.ERROR,
        placeholders=_ADDRESS_EXAMPLES,
    )


def _sync_callback_address_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    if not _no_local_callback_address(entry):
        async_delete_repair_issue(hass, entry.entry_id, CALLBACK_ADDRESS_UNAVAILABLE_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        CALLBACK_ADDRESS_UNAVAILABLE_ISSUE,
        severity=ir.IssueSeverity.ERROR,
        placeholders=_ADDRESS_EXAMPLES,
    )


def _sync_device_core_qml_hook_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    # A display the agent does not know: a notice instead of a hook to repair.
    reason = display_unsupported(getattr(runtime_data, "qml_patch_status", None))
    if reason is not None:
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE)
        _create_issue(
            hass, entry, DEVICE_DISPLAY_UNSUPPORTED_ISSUE,
            severity=ir.IssueSeverity.WARNING, placeholders={"reason": reason},
        )
        return
    async_delete_repair_issue(hass, entry.entry_id, DEVICE_DISPLAY_UNSUPPORTED_ISSUE)
    connection_state = getattr(runtime_data, "connection_state", None)
    if connection_state is not None and not getattr(connection_state, "available", True):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
        )
        return
    # Display steps an agent update or install still owes: offered whatever
    # the status says, since pages left from the earlier agent look patched.
    owed = CONF_DISPLAY_FOLLOWUP_PENDING in getattr(entry, "data", {})
    if not owed and not entry_video_enabled(entry):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
        )
        return
    capabilities = getattr(runtime_data, "capabilities", {})
    if not maintenance_action_is_advertised(capabilities, "qml_core_patch"):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
        )
        return
    status = getattr(runtime_data, "qml_patch_status", None)
    core_state = "unknown"
    missing = False
    if isinstance(status, dict):
        core_state = str(status.get("core_state") or "").strip().lower() or "unknown"
        missing = status.get("core_patched") is False or core_state in {
            "original",
            "partial",
        }
        # A restart still running decides nothing yet; the next read does.
        if not display_activation_confirmed(status) and not display_restart_pending(status):
            missing = True
            overlay = status.get("qt5_overlay")
            core_state = "qt5_gui_unconfirmed" if overlay == "active" else "qt5_" + str(overlay)
    diagnostics = (
        runtime_data.diagnostics.qml_patch_diagnostics
        if runtime_data is not None
        else None
    )
    failed = bool(getattr(diagnostics, "last_error", None))
    if owed:
        # Its own text: the Repair runs the whole display follow-up, with a
        # display restart, not only the core hook.
        _create_issue(
            hass,
            entry,
            DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
            severity=ir.IssueSeverity.WARNING,
            is_fixable=True,
            translation_key=DEVICE_DISPLAY_FOLLOWUP_TRANSLATION,
        )
        return
    if not missing and not failed:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
        )
        return
    _create_issue(
        hass,
        entry,
        DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        is_fixable=True,
        placeholders={"core_state": core_state},
    )


def _active_route_refusal(entry: BticinoC300XConfigEntry) -> str | None:
    """Why the agent refuses the active route: device user status first, then the self-test."""

    runtime_data = getattr(entry, "runtime_data", None)
    status = getattr(runtime_data, "device_user_status", None)
    if isinstance(status, Mapping) and (refusal := device_user_route_refusal(status)):
        return refusal
    self_test = getattr(runtime_data, "self_test_status", None)
    checks = self_test.get("checks") if isinstance(self_test, Mapping) else None
    return self_test_route_refusal(checks) if isinstance(checks, Mapping) else None


def _sync_unsupported_active_route_issue(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry
) -> None:
    """Name the refused route instead of a media-user repair; only a foreign file names a tool."""

    runtime = getattr(entry, "runtime_data", None)
    connection_state = getattr(runtime, "connection_state", None)
    status = getattr(runtime, "device_user_status", None)
    pending_route = isinstance(status, Mapping) and ring_route_mismatch(entry, status)
    refusal = None
    if (
        connection_state is None or getattr(connection_state, "available", True)
    ) and (entry_video_enabled(entry) or pending_route):
        refusal = _active_route_refusal(entry)
    issue_id = None
    if refusal is not None:
        issue_id = FOREIGN_ACTIVE_ROUTE_ISSUE if refusal == FOREIGN_ACTIVE_ROUTE else UNSUPPORTED_ACTIVE_ROUTE_ISSUE
    for other in (FOREIGN_ACTIVE_ROUTE_ISSUE, UNSUPPORTED_ACTIVE_ROUTE_ISSUE):
        if other != issue_id:
            async_delete_repair_issue(hass, entry.entry_id, other)
    if issue_id is not None:
        # The C100X text adds how its display pages come back after the reinstall.
        c100x = issue_id == FOREIGN_ACTIVE_ROUTE_ISSUE and entry_model(entry) == C100X
        _create_issue(
            hass, entry, issue_id, severity=ir.IssueSeverity.ERROR,
            translation_key=f"{issue_id}_c100x" if c100x else None,
        )


def _sync_device_user_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    connection_state = getattr(runtime_data, "connection_state", None)
    if connection_state is not None and not getattr(connection_state, "available", True):
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return
    status = getattr(runtime_data, "device_user_status", None)
    capabilities = getattr(runtime_data, "capabilities", {})
    if isinstance(status, Mapping) and ring_route_mismatch(entry, status) and _active_route_refusal(entry) is None:
        _create_issue(
            hass, entry, DEVICE_USER_REQUIRED_ISSUE, severity=ir.IssueSeverity.ERROR,
            is_fixable=maintenance_action_is_advertised(capabilities, "device_user_ensure"),
            placeholders={"reason": RING_HA_MISMATCH},
        )
        return
    if not entry_video_enabled(entry):
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return
    if not (
        capability_is_supported(capabilities, "doorbell_video")
        or capability_is_supported(capabilities, "home_call")
    ):
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return
    if not isinstance(status, dict) or not status:
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return
    if status.get("available") is False:
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return

    reason = device_user_repair_reason(status)
    if reason is None or _active_route_refusal(entry) is not None:
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return
    failed = _uncovered_failed_checks(entry, media_readiness(entry))
    if media_setup_has_non_device_user_failure(failed):
        async_delete_repair_issue(hass, entry.entry_id, DEVICE_USER_REQUIRED_ISSUE)
        return
    _create_issue(
        hass,
        entry,
        DEVICE_USER_REQUIRED_ISSUE,
        severity=ir.IssueSeverity.ERROR,
        is_fixable=maintenance_action_is_advertised(capabilities, "device_user_ensure"),
        placeholders={"reason": reason},
    )


def _sync_media_setup_repair_issue(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    runtime_data = getattr(entry, "runtime_data", None)
    if not entry_video_enabled(entry):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        )
        return
    readiness = media_readiness(entry)
    failed = _uncovered_failed_checks(entry, readiness)
    # Connection recovery is automatic; an offline agent does not prove that
    # its media setup needs repair. Keep outages in the availability state.
    if readiness.get("status") != "blocked" or not isinstance(
        failed,
        list,
    ) or not failed:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        )
        return
    capabilities = getattr(runtime_data, "capabilities", {})
    if media_setup_has_only_device_user_failures(failed):
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        )
        return
    fixable_checks = media_setup_fixable_checks(failed, capabilities)
    if not fixable_checks:
        async_delete_repair_issue(
            hass,
            entry.entry_id,
            MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        )
        return
    _create_issue(
        hass,
        entry,
        MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        severity=ir.IssueSeverity.WARNING,
        is_fixable=True,
        placeholders={
            "failed_checks": ", ".join(str(check) for check in failed),
            "fixable_checks": ", ".join(fixable_checks),
            "recommended_action": str(readiness.get("recommended_action") or "unknown"),
        },
    )


def _no_local_callback_address(entry: BticinoC300XConfigEntry) -> bool:
    state = getattr(getattr(entry, "runtime_data", None), "connection_state", None)
    return getattr(state, "event_subscription_no_local_address", False) is True


def _uncovered_failed_checks(
    entry: BticinoC300XConfigEntry, readiness: dict[str, Any]
) -> Any:
    """Return the failed readiness checks no other Repairs issue already explains.

    Without a local https address the callback check fails, and
    callback_address_unavailable is the one issue for it.
    """

    failed = readiness.get("failed_checks")
    if not isinstance(failed, list) or not _no_local_callback_address(entry):
        return failed
    return [check for check in failed if check != "callback_url"]


def _callback_problem(entry: BticinoC300XConfigEntry) -> dict[str, str] | None:
    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return None
    if _no_local_callback_address(entry):
        # callback_address_unavailable covers it; the old address is not in use.
        return None
    readiness = media_readiness(entry)
    failed = readiness.get("failed_checks")
    if isinstance(failed, list) and "callback_url" in failed:
        connection_state = getattr(runtime_data, "connection_state", None)
        return {
            "source": "event subscription",
            "scheme": str(
                getattr(
                    connection_state,
                    "event_subscription_callback_scheme",
                    None,
                )
                or "unknown"
            ),
            "host_type": str(
                getattr(
                    connection_state,
                    "event_subscription_callback_host_type",
                    None,
                )
                or "unknown"
            ),
        }
    checks = (
        (
            "event subscription",
            getattr(runtime_data, "connection_state", None),
            "event_subscription_callback_scheme",
            "event_subscription_callback_host_type",
        ),
        (
            "display bridge",
            getattr(runtime_data.diagnostics, "display_bridge_diagnostics", None),
            "callback_scheme",
            "callback_host_type",
        ),
    )
    for source, holder, scheme_attr, host_type_attr in checks:
        if holder is None:
            continue
        scheme = getattr(holder, scheme_attr, None)
        host_type = getattr(holder, host_type_attr, None)
        capabilities = getattr(runtime_data, "capabilities", {})
        clean = callback_target_is_supported(
            scheme, host_type,
            https_supported=isinstance(capabilities, Mapping)
            and capabilities.get("https_callbacks") is True,
        )
        if clean is False:
            return {
                "source": source,
                "scheme": str(scheme or "missing"),
                "host_type": str(host_type or "unknown"),
            }
    return None


def _create_issue(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    issue_type: str,
    *,
    severity: ir.IssueSeverity,
    is_fixable: bool = False,
    is_persistent: bool = False,
    translation_key: str | None = None,
    placeholders: dict[str, str] | None = None,
    learn_more_url: str | None = None,
) -> None:
    translation_placeholders = {
        "entry_title": str(getattr(entry, "title", "") or entry.entry_id),
        # Titles, texts and fix flows name the entry's model.
        MODEL: entry_model(entry),
    }
    if placeholders:
        translation_placeholders.update(placeholders)
    ir.async_create_issue(
        hass=hass,
        domain=DOMAIN,
        issue_id=repair_issue_id(issue_type, entry.entry_id),
        is_fixable=is_fixable,
        is_persistent=is_persistent,
        severity=severity,
        learn_more_url=learn_more_url,
        translation_key=translation_key or issue_type,
        translation_placeholders=translation_placeholders,
        data={"entry_id": entry.entry_id, "issue_type": issue_type},
    )


def _configured_alarm_entity_id(entry: BticinoC300XConfigEntry) -> str:
    value = entry_config_value(entry, CONF_ALARM_ENTITY_ID, "")
    return value.strip() if isinstance(value, str) else ""


def _entity_exists(hass: HomeAssistant, entity_id: str) -> bool:
    if _registry_entity_exists(hass, entity_id):
        return True
    states = getattr(hass, "states", None)
    try:
        return states is not None and states.get(entity_id) is not None
    except Exception:  # noqa: BLE001 - defensive against early setup test stubs
        return False


def _registry_entity_exists(hass: HomeAssistant, entity_id: str) -> bool:
    if er is None:
        return False
    try:
        registry = er.async_get(hass)
    except Exception:  # noqa: BLE001 - entity registry may be unavailable in tests
        return False
    return registry.async_get(entity_id) is not None

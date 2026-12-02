from __future__ import annotations

import asyncio
import json
import types
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from custom_components.bticino_c300x import call_sync, repair_issues
from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x.agent_update import AgentUpdateState
from custom_components.bticino_c300x.api import normalize_self_test
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.card_inventory import mark_card_setup_handled
from custom_components.bticino_c300x.const import (
    CONF_ACTIONS,
    CONF_ALARM_ENTITY_ID,
    CONF_FRONTEND_CARD_SETUP_DISMISSED,
    CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION,
    CONF_OUTDOOR_UNITS,
    CONF_VIDEO_ENABLED,
    FRONTEND_CARD_SETUP_REPAIR_VERSION,
)
from custom_components.bticino_c300x.data import (
    C300XCallbackDiagnostics,
    C300XConnectionState,
    C300XRuntimeDiagnostics,
)
from custom_components.bticino_c300x.media_setup import (
    media_setup_fixable_checks,
    media_setup_has_non_device_user_failure,
    media_setup_has_only_device_user_failures,
    self_test_failure_is_optional_ipv6_only,
    self_test_repair_action,
)
from custom_components.bticino_c300x.repair_issues import (
    AGENT_CAPABILITY_MISMATCH_ISSUE,
    ALL_REPAIR_ISSUES,
    CALLBACK_ADDRESS_UNAVAILABLE_ISSUE,
    CALLBACK_CERTIFICATE_UNTRUSTED_HTTPS_ONLY,
    CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE,
    DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
    DEVICE_AGENT_STARTUP_DISABLED_ISSUE,
    DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE,
    DEVICE_AGENT_UPDATE_REQUIRED_ISSUE,
    DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
    DEVICE_DISPLAY_UNSUPPORTED_ISSUE,
    DEVICE_QML_TRANSACTION_STUCK_ISSUE,
    DEVICE_USER_REQUIRED_ISSUE,
    FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE,
    FRONTEND_CARD_SETUP_HINT_ISSUE,
    INVALID_ACTION_MAP_ISSUE,
    MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
    MEDIA_WATCHDOG_TIMEOUT_ISSUE,
    MISSING_ALARM_ENTITY_ISSUE,
    UNSUPPORTED_CALLBACK_URL_ISSUE,
    _entry_media_enabled,
    async_clear_entry_repair_issues,
    async_create_media_watchdog_issue,
    async_delete_repair_issue,
    async_sync_entry_repair_issues,
    repair_issue_id,
)

CREATED_ISSUES: dict[str, dict[str, Any]] = {}
DELETED_ISSUES: list[str] = []


def _create_issue(**kwargs: Any) -> None:
    CREATED_ISSUES[kwargs["issue_id"]] = kwargs


def _delete_issue(**kwargs: Any) -> None:
    issue_id = kwargs["issue_id"]
    DELETED_ISSUES.append(issue_id)
    CREATED_ISSUES.pop(issue_id, None)


def _async_get_entity_registry(hass: Any) -> Any:
    return hass.entity_registry


@pytest.fixture(autouse=True)
def repair_registry_boundary(monkeypatch):
    monkeypatch.setattr(repair_issues.ir, "async_create_issue", _create_issue)
    monkeypatch.setattr(repair_issues.ir, "async_delete_issue", _delete_issue)
    monkeypatch.setattr(repair_issues.er, "async_get", _async_get_entity_registry)


@dataclass(slots=True)
class FakeRuntimeData:
    api: Any = None
    calls: C300XCallRegistry | None = None
    capabilities: dict[str, Any] = field(default_factory=lambda: {"doorbell_events": True})
    agent_info: dict[str, Any] = field(default_factory=dict)
    agent_update_state: AgentUpdateState | None = None
    connection_state: Any | None = None
    event_state: Any = field(
        default_factory=lambda: types.SimpleNamespace(
            smartphone_forwarding_mode="homeassistant"
        )
    )
    diagnostics: C300XRuntimeDiagnostics = field(
        default_factory=C300XRuntimeDiagnostics
    )

    qml_patch_status: dict[str, Any] = field(default_factory=dict)
    device_user_status: dict[str, Any] = field(default_factory=dict)
    self_test_status: dict[str, Any] = field(default_factory=dict)


# A 3.1 entry: the station id and its units are known.
_ENTRY_DATA = {
    "station_id": "c300x-0123456789ab",
    "outdoor_units": {"default_unit": "20", "units": [{"id": "20", "where": "20", "default": True}]},
}


@dataclass(slots=True)
class FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    runtime_data: FakeRuntimeData = field(default_factory=FakeRuntimeData)


@dataclass(slots=True)
class FakeStates:
    values: dict[str, object] = field(default_factory=dict)

    def get(self, entity_id: str) -> object | None:
        return self.values.get(entity_id)


@dataclass(slots=True)
class FakeEntityRegistry:
    entity_ids: set[str] = field(default_factory=set)

    def async_get(self, entity_id: str) -> object | None:
        return object() if entity_id in self.entity_ids else None

    def async_get_entity_id(
        self,
        domain: str,
        platform: str,
        unique_id: str,
    ) -> str | None:
        if (
            domain == "camera"
            and platform == "bticino_c300x"
            and unique_id == "c300x-0123456789ab_doorbell_camera"
        ):
            return "camera.bticino_c300x_doorbell_camera"
        return None


@dataclass(slots=True)
class FakeConfigEntries:
    def async_update_entry(self, entry: Any, **kwargs: Any) -> None:
        if "data" in kwargs:
            entry.data = kwargs["data"]
        if "options" in kwargs:
            entry.options = kwargs["options"]


@dataclass(slots=True)
class FakeHass:
    states: FakeStates = field(default_factory=FakeStates)
    entity_registry: FakeEntityRegistry = field(default_factory=FakeEntityRegistry)
    data: dict[str, Any] = field(default_factory=dict)
    config_entries: FakeConfigEntries = field(default_factory=FakeConfigEntries)


def setup_function() -> None:
    CREATED_ISSUES.clear()
    DELETED_ISSUES.clear()


def test_invalid_action_map_creates_repair_issue() -> None:
    entry = FakeEntry(
        options={
            CONF_ACTIONS: {
                "bad action": {"domain": "light", "service": "toggle"},
            }
        }
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(INVALID_ACTION_MAP_ISSUE, entry.entry_id)]
    assert issue["severity"] == "error"
    assert issue["translation_key"] == INVALID_ACTION_MAP_ISSUE
    assert "unsupported characters" in issue["translation_placeholders"]["error"]


def test_valid_action_map_clears_repair_issue() -> None:
    entry = FakeEntry(
        options={
            CONF_ACTIONS: {
                "entry_light": {"domain": "light", "service": "toggle"},
            }
        }
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(INVALID_ACTION_MAP_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert CREATED_ISSUES == {}


def test_clear_and_delete_repair_issue_helpers_ignore_unknown_types() -> None:
    hass = FakeHass()

    async_delete_repair_issue(hass, "entry-1", "unknown")
    assert DELETED_ISSUES == []

    async_clear_entry_repair_issues(hass, "entry-1")

    assert set(DELETED_ISSUES) == {
        repair_issue_id(issue_type, "entry-1") for issue_type in ALL_REPAIR_ISSUES
    }


def test_missing_alarm_entity_creates_repair_issue() -> None:
    entry = FakeEntry(data={CONF_ALARM_ENTITY_ID: "alarm_control_panel.missing"})

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(MISSING_ALARM_ENTITY_ISSUE, entry.entry_id)]
    assert issue["severity"] == "warning"
    assert issue["translation_placeholders"]["entity_id"] == "alarm_control_panel.missing"


@pytest.mark.parametrize("alarm_override", ["", None, "   ", "alarm_control_panel.home"])
def test_alarm_option_override_clears_stale_repair(alarm_override) -> None:
    entry = FakeEntry(data={CONF_ALARM_ENTITY_ID: "alarm_control_panel.removed"})
    hass = FakeHass(entity_registry=FakeEntityRegistry({"alarm_control_panel.home"}))
    issue_id = repair_issue_id(MISSING_ALARM_ENTITY_ISSUE, entry.entry_id)
    async_sync_entry_repair_issues(hass, entry)
    assert issue_id in CREATED_ISSUES

    entry.options = MappingProxyType({CONF_ALARM_ENTITY_ID: alarm_override})
    for _ in range(2):
        async_sync_entry_repair_issues(hass, entry)
        assert issue_id not in CREATED_ISSUES
        assert issue_id in DELETED_ISSUES


def test_existing_alarm_entity_clears_repair_issue() -> None:
    entry = FakeEntry(data={CONF_ALARM_ENTITY_ID: "alarm_control_panel.home"})
    hass = FakeHass(entity_registry=FakeEntityRegistry({"alarm_control_panel.home"}))

    async_sync_entry_repair_issues(hass, entry)

    assert repair_issue_id(MISSING_ALARM_ENTITY_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert CREATED_ISSUES == {}


def test_frontend_card_setup_hint_created_for_video_capability() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == FRONTEND_CARD_SETUP_HINT_ISSUE


def test_frontend_card_setup_hint_created_after_legacy_dismissal() -> None:
    entry = FakeEntry(
        options={CONF_FRONTEND_CARD_SETUP_DISMISSED: True},
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
    ]
    assert issue["is_fixable"] is True
    assert (
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
        not in DELETED_ISSUES
    )


def test_frontend_card_setup_hint_created_after_previous_generation_marker() -> None:
    entry = FakeEntry(
        data={
            CONF_FRONTEND_CARD_SETUP_DISMISSED: True,
            CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION: "card-loader-v2",
        },
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
    ]
    assert issue["is_fixable"] is True


def test_frontend_card_setup_hint_cleared_after_current_repair_handled() -> None:
    entry = FakeEntry(
        data={
            CONF_FRONTEND_CARD_SETUP_DISMISSED: True,
            CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION: (
                FRONTEND_CARD_SETUP_REPAIR_VERSION
            ),
        },
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )
    assert CREATED_ISSUES == {}


def test_frontend_card_setup_hint_cleared_after_current_options_marker() -> None:
    entry = FakeEntry(
        options={
            CONF_FRONTEND_CARD_SETUP_DISMISSED: True,
            CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION: (
                FRONTEND_CARD_SETUP_REPAIR_VERSION
            ),
        },
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )
    assert CREATED_ISSUES == {}


def test_frontend_hint_reopens_when_a_running_station_learns_another_unit(monkeypatch) -> None:
    first = {"id": "20", "where": "20"}
    old = {"default_unit": "20", "units": [first]}

    async def fetch_units():
        return normalize_outdoor_units({"default_unit": "20", "units": [first, {"id": "21", "where": "21"}]})

    registry = C300XCallRegistry()
    registry.set_units(normalize_outdoor_units(old))
    entry = FakeEntry(data={
        CONF_OUTDOOR_UNITS: old,
        CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION: FRONTEND_CARD_SETUP_REPAIR_VERSION,
    })
    entry.runtime_data = FakeRuntimeData(
        api=types.SimpleNamespace(async_outdoor_units=fetch_units),
        calls=registry,
        capabilities={"doorbell_video": {"supported": True}},
    )
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *_: None)
    hass = FakeHass()
    issue_id = repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
    async_sync_entry_repair_issues(hass, entry)
    assert issue_id not in CREATED_ISSUES

    assert asyncio.run(call_sync.async_refresh_units(hass, entry))

    assert CREATED_ISSUES[issue_id]["translation_key"] == FRONTEND_CARD_SETUP_HINT_ISSUE
    mark_card_setup_handled(hass, entry, ("21",))
    async_sync_entry_repair_issues(hass, entry)
    assert issue_id not in CREATED_ISSUES
    call_sync.async_apply_call_event(hass, entry, "doorbell_pressed", {"unit": "21", "call_id": "aaaaaaaa-1"})
    assert asyncio.run(call_sync.async_refresh_units(hass, entry))
    assert issue_id not in CREATED_ISSUES


def test_frontend_card_setup_hint_created_when_cards_exist_without_fix_marker() -> None:
    entry = FakeEntry(
        data=dict(_ENTRY_DATA),
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
        )
    )
    dashboard = types.SimpleNamespace(
        mode="storage",
        config={
            "views": [
                {
                    "sections": [
                        {
                            "cards": [
                                {
                                    "type": "custom:c300x-doorbell-call-card",
                                    "entity": "camera.bticino_c300x_doorbell_camera",
                                    "mode": "home_call",
                                },
                                {
                                    "type": "custom:c300x-doorbell-call-card",
                                    "entity": "camera.bticino_c300x_doorbell_camera",
                                },
                            ]
                        }
                    ]
                }
            ]
        },
    )
    hass = FakeHass(data={"lovelace": types.SimpleNamespace(dashboards={None: dashboard})})

    async_sync_entry_repair_issues(hass, entry)

    issue = CREATED_ISSUES[
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
    ]
    assert issue["is_fixable"] is True


@pytest.mark.parametrize("capabilities", [{"doorbell_events": True}, {"home_call": {"supported": True}}])
def test_frontend_card_setup_hint_cleared_without_camera_capability(capabilities) -> None:
    entry = FakeEntry(runtime_data=FakeRuntimeData(capabilities=capabilities))

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(FRONTEND_CARD_SETUP_HINT_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_empty_agent_capabilities_create_repair_issue() -> None:
    entry = FakeEntry(runtime_data=FakeRuntimeData(capabilities={}))

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(AGENT_CAPABILITY_MISMATCH_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "error"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == DEVICE_AGENT_UPDATE_REQUIRED_ISSUE


def test_offline_agent_clears_capability_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={},
            connection_state=types.SimpleNamespace(available=False),
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(AGENT_CAPABILITY_MISMATCH_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert CREATED_ISSUES == {}


def test_agent_update_available_creates_fixable_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            agent_update_state=AgentUpdateState(
                state="update_available",
                installed_version="0.2.0",
                available_version="0.3.1",
                installed_api_version="1",
                available_api_version="1",
                installed_bundle_hash="sha256:old-bundle",
                available_bundle_hash="sha256:new-bundle",
                self_update_supported=True,
                reason="version_mismatch",
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_UPDATE_REQUIRED_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == DEVICE_AGENT_UPDATE_REQUIRED_ISSUE
    assert issue["translation_placeholders"]["available_version"] == "0.3.1"
    assert issue["translation_placeholders"]["available_bundle_hash"] == "sha256:new-b"
    assert issue["translation_placeholders"]["update_path"] == "self-update"
    assert issue["translation_placeholders"]["qml_patch_status"] == "unknown"


def test_non_self_update_agent_creates_fixable_ssh_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            agent_update_state=AgentUpdateState(
                state="incompatible",
                installed_version="0.2.0",
                available_version="0.3.1",
                installed_api_version="1",
                available_api_version="1",
                self_update_supported=False,
                reason="self_update_not_supported",
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_UPDATE_REQUIRED_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == DEVICE_AGENT_UPDATE_REQUIRED_ISSUE


def test_agent_update_up_to_date_clears_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            agent_update_state=AgentUpdateState(
                state="up_to_date",
                installed_version="0.3.1",
                available_version="0.3.1",
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(DEVICE_AGENT_UPDATE_REQUIRED_ISSUE, entry.entry_id) in DELETED_ISSUES


def test_missing_agent_startup_link_creates_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": False,
                }
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_STARTUP_DISABLED_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["translation_key"] == DEVICE_AGENT_STARTUP_DISABLED_ISSUE


def test_agent_startup_link_ok_clears_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                }
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(DEVICE_AGENT_STARTUP_DISABLED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_missing_media_user_repair_issue_names_the_user_not_the_identity() -> None:
    """The agent can now separate "no domain" from "user never created"; the
    repair text has to explain the new reason instead of falling back to the
    unknown-problem wording."""

    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            self_test_status={
                "ok": False,
                "checks": {
                    "homeassistant_user": {
                        "ok": False,
                        "reason": "homeassistant_user_missing",
                    },
                },
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
    ]
    reasons = issue["translation_placeholders"]["reasons"]
    assert "dedicated Home Assistant media user has not been created yet" in reasons
    assert "unknown setup problem" not in reasons
    assert (
        "Home Assistant media-user setup"
        in issue["translation_placeholders"]["actions"]
    )


def test_failed_self_test_creates_non_fixable_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            self_test_status={
                "ok": False,
                "checks": {
                    "firewall": {
                        "ok": False,
                        "reason": "ipv4_media_ports_missing",
                    },
                    "rtsp": {"ok": True, "reason": "rtsp_ready"},
                },
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is False
    assert issue["translation_key"] == DEVICE_AGENT_SELF_TEST_FAILED_ISSUE
    assert issue["translation_placeholders"]["failed_checks"] == "firewall"
    assert (
        "required IPv4 media and talkback firewall setup"
        in issue["translation_placeholders"]["reasons"]
    )
    assert "ipv4_media_ports_missing" not in issue["translation_placeholders"]["reasons"]
    assert "C300X Firewall switch" in issue["translation_placeholders"]["actions"]
    assert "IPv4 media and talkback ports" in issue["translation_placeholders"]["actions"]


@pytest.mark.parametrize("blocked", [True, False], ids=["custom_rule_before_block", "stock_station"])
def test_rule_before_the_managed_block_warns_without_a_firewall_repair(blocked: bool) -> None:
    """Applying the Firewall switch cannot fix a rule that stops the ports
    before the integration's rules: no repair loop, a warning instead."""

    firewall_reason = "ipv4_media_ports_blocked_before_block" if blocked else "ipv4_media_ports_missing"
    talkback_reason = "talkback_rtp_blocked_before_block" if blocked else "talkback_rtp_firewall_missing"
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {"supported": True, "firewall_apply": True},
            },
            connection_state=types.SimpleNamespace(available=True),
            self_test_status={
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {"ok": False, "reason": firewall_reason},
                    "rtsp": {"ok": True, "reason": "rtsp_ready"},
                    "talkback_rtp": {"ok": False, "reason": talkback_reason},
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": True},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    readiness = repair_issues.media_readiness(entry)
    media_setup = repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
    self_test = repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
    warning = repair_issue_id(FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE, entry.entry_id)
    if blocked:
        assert readiness["status"] == "warning"
        assert readiness["failed_checks"] == []
        assert "firewall:blocked_before_block" in readiness["warnings"]
        assert "talkback_rtp:blocked_before_block" in readiness["warnings"]
        assert readiness["recommended_action"] == "remove_custom_firewall_rule_before_integration_rules"
        assert media_setup not in CREATED_ISSUES
        assert self_test not in CREATED_ISSUES
        issue = CREATED_ISSUES[warning]
        assert issue["is_fixable"] is False
        assert issue["severity"] == "warning"
        assert issue["translation_key"] == FIREWALL_BLOCKED_BEFORE_BLOCK_ISSUE
        # Gone once the custom rule is removed.
        entry.runtime_data.self_test_status["checks"]["firewall"] = {"ok": True, "reason": "media_ports_open"}
        entry.runtime_data.self_test_status["checks"]["talkback_rtp"] = {"ok": True}
        async_sync_entry_repair_issues(FakeHass(), entry)
        assert warning not in CREATED_ISSUES
        assert warning in DELETED_ISSUES
    else:
        # A stock station keeps the Firewall switch repair.
        assert readiness["status"] == "blocked"
        assert readiness["failed_checks"] == ["firewall", "talkback_rtp"]
        assert CREATED_ISSUES[media_setup]["translation_placeholders"]["fixable_checks"] == "firewall"
        assert "C300X Firewall switch" in CREATED_ISSUES[self_test]["translation_placeholders"]["actions"]
        assert warning not in CREATED_ISSUES


def test_195_false_device_sip_user_repair_is_removed_without_hiding_bad_routes() -> None:
    payload = {
        "ok": False,
        "checks": {
            "homeassistant_user": {
                "ok": False,
                "reason": "device_sip_user_missing",
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
            },
            "device_routing": {"ok": True},
        },
    }
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
            connection_state=types.SimpleNamespace(available=True),
            self_test_status=normalize_self_test(payload),
        ),
    )
    issue_id = repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
    CREATED_ISSUES[issue_id] = {"translation_key": DEVICE_AGENT_SELF_TEST_FAILED_ISSUE}

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert issue_id in DELETED_ISSUES
    assert issue_id not in CREATED_ISSUES
    assert repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES

    payload["checks"]["homeassistant_user"]["routes_consistent"] = False
    entry.runtime_data.self_test_status = normalize_self_test(payload)
    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[issue_id]
    assert "route files are inconsistent" in issue["translation_placeholders"]["reasons"]
    assert "Home Assistant media-user setup" in issue["translation_placeholders"]["actions"]
    readiness = repair_issues.media_readiness(entry)
    assert readiness["status"] == "blocked"
    assert "homeassistant_user" in readiness["failed_checks"]
    assert "BTicino app" not in str(issue)


def test_failed_self_test_talkback_points_to_ipv4_firewall_switch() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            self_test_status={
                "ok": False,
                "checks": {
                    "firewall": {
                        "ok": True,
                        "reason": "media_ports_open",
                    },
                    "talkback_rtp": {
                        "ok": False,
                        "reason": "talkback_rtp_firewall_missing",
                    },
                },
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
    ]
    assert issue["translation_placeholders"]["failed_checks"] == "talkback_rtp"
    assert "required IPv4 firewall setup" in issue["translation_placeholders"]["reasons"]
    assert "talkback_rtp_firewall_missing" not in issue["translation_placeholders"]["reasons"]
    assert "IPv6 firewall switch is only needed" in issue["translation_placeholders"]["actions"]


def test_combined_media_self_test_failure_creates_fixable_media_setup_repair() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(available=True),
            capabilities={
                "doorbell_video": {"supported": True},
                "doorbell_call": {"supported": True},
                "maintenance": {
                    "supported": True,
                    "firewall_apply": True,
                    "device_user_ensure": True,
                },
            },
            device_user_status={
                "homeassistant_user_present": False,
                "media_identity_available": True,
                "routes_consistent": False,
            },
            self_test_status={
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {
                        "ok": False,
                        "reason": "ipv4_media_ports_missing",
                    },
                    "rtsp": {"ok": True},
                    "talkback_rtp": {"ok": True},
                    "homeassistant_user": {"ok": False},
                    "device_routing": {"ok": False},
                    "startup": {"ok": True},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == MEDIA_SETUP_REPAIR_REQUIRED_ISSUE
    assert issue["translation_placeholders"]["fixable_checks"] == (
        "firewall, homeassistant_user"
    )
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES


@pytest.mark.parametrize("setup_failed", [False, True])
def test_offline_media_readiness_does_not_create_setup_repair(
    setup_failed: bool,
) -> None:
    connection_state = C300XConnectionState()
    connection_state.mark_reconnecting("agent_api", 15, "Server disconnected")
    connection_state.mark_unavailable()
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=connection_state,
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {"supported": True, "firewall_apply": True},
            },
            self_test_status=(
                {
                    "ok": False,
                    "checks": {
                        "firewall": {"ok": False, "reason": "ipv4_media_ports_missing"},
                    },
                }
                if setup_failed
                else {}
            ),
        ),
    )
    hass = FakeHass()
    issue_id = repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)

    async_sync_entry_repair_issues(hass, entry)

    assert repair_issues.media_readiness(entry)["status"] == "unavailable"
    assert issue_id not in CREATED_ISSUES
    assert issue_id in DELETED_ISSUES

    connection_state.mark_connected()
    async_sync_entry_repair_issues(hass, entry)

    if setup_failed:
        issue = CREATED_ISSUES[issue_id]
        assert issue["is_fixable"] is True
        assert issue["translation_placeholders"]["failed_checks"] == "firewall"
        assert issue["translation_placeholders"]["fixable_checks"] == "firewall"
        entry.runtime_data.self_test_status = {
            "ok": True,
            "checks": {"firewall": {"ok": True}},
        }
        async_sync_entry_repair_issues(hass, entry)
    assert issue_id not in CREATED_ISSUES


def test_offline_media_setup_clears_existing_repair() -> None:
    connection_state = C300XConnectionState()
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=connection_state,
            capabilities={"doorbell_video": {"supported": True}},
            self_test_status={"ok": False, "checks": {"rtsp": {"ok": False}}},
        ),
    )
    hass = FakeHass()
    issue_id = repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
    async_sync_entry_repair_issues(hass, entry)
    assert issue_id in CREATED_ISSUES

    connection_state.mark_unavailable()
    async_sync_entry_repair_issues(hass, entry)

    assert issue_id not in CREATED_ISSUES
    assert issue_id in DELETED_ISSUES


def test_forwarding_choice_does_not_create_media_setup_repair() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(available=True),
            capabilities={
                "doorbell_call": {"supported": True},
                "smartphone_forwarding": {"supported": True},
            },
            event_state=types.SimpleNamespace(smartphone_forwarding_mode="enabled"),
            self_test_status={
                "ok": True,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {"ok": True},
                    "rtsp": {"ok": True},
                    "talkback_rtp": {"ok": True},
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": True},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue_id = repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
    assert issue_id not in CREATED_ISSUES
    assert issue_id in DELETED_ISSUES


def test_callback_readiness_failure_creates_callback_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(
                available=True,
                event_subscription_last_success_at=None,
                event_subscription_last_error="connection refused",
                event_subscription_callback_scheme="https",
                event_subscription_callback_host_type="hostname",
            ),
            capabilities={"doorbell_call": {"supported": True}},
            self_test_status={
                "ok": True,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {"ok": True},
                    "rtsp": {"ok": True},
                    "talkback_rtp": {"ok": True},
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": True},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(UNSUPPORTED_CALLBACK_URL_ISSUE, entry.entry_id)
    ]
    assert issue["is_fixable"] is True
    assert issue["translation_placeholders"]["source"] == "event subscription"
    assert issue["translation_placeholders"]["scheme"] == "https"


def test_https_callback_repair_requires_compatible_agent() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(
                available=True,
                event_subscription_callback_scheme="https",
                event_subscription_callback_host_type="hostname",
            ),
            capabilities={"https_callbacks": True},
        ),
    )
    assert repair_issues._callback_problem(entry) is None
    for supported in (False, None):
        entry.runtime_data.capabilities["https_callbacks"] = supported
        assert repair_issues._callback_problem(entry) is not None


def test_single_media_user_failure_creates_only_device_user_repair() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(available=True),
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {
                    "supported": True,
                    "device_user_ensure": True,
                },
            },
            device_user_status={
                "homeassistant_user_present": False,
                "media_identity_available": True,
                "routes_consistent": False,
            },
            self_test_status={
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {"ok": True},
                    "rtsp": {"ok": True},
                    "talkback_rtp": {"ok": True},
                    "homeassistant_user": {"ok": False},
                    "device_routing": {"ok": False},
                    "startup": {"ok": True},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) in CREATED_ISSUES
    assert (
        repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )
    assert (
        repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
        not in CREATED_ISSUES
    )


def test_failed_self_test_ignores_optional_ipv6_firewall_only() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            self_test_status={
                "ok": False,
                "checks": {
                    "firewall": {
                        "ok": False,
                        "reason": "ipv6_media_ports_missing",
                    },
                    "talkback_rtp": {
                        "ok": False,
                        "reason": "talkback_rtp_firewall_missing",
                    },
                },
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_self_test_helpers_explain_known_and_unknown_failures() -> None:
    checks = {
        "firewall": {"ok": False, "reason": "ipv6_media_ports_missing"},
    }

    assert (
        self_test_failure_is_optional_ipv6_only(
            "talkback_rtp",
            "talkback_rtp_firewall_missing",
            {},
        )
        is False
    )
    assert (
        self_test_failure_is_optional_ipv6_only(
            "talkback_rtp",
            "talkback_rtp_firewall_missing",
            checks,
        )
        is True
    )
    assert (
        self_test_failure_is_optional_ipv6_only(
            "talkback_rtp",
            "unknown",
            checks,
        )
        is False
    )
    assert "doorbell video is enabled" in self_test_repair_action("rtsp", "failed")
    assert "media-user setup" in self_test_repair_action(
        "homeassistant_user",
        "missing",
    )
    assert "media-user setup" in self_test_repair_action(
        "device_routing",
        "missing",
    )
    assert "startup link" in self_test_repair_action("startup", "missing")
    assert "Update or reconfigure" in self_test_repair_action(
        "capabilities",
        "missing",
    )
    assert "IPv4 media and talkback ports" in self_test_repair_action(
        "firewall",
        "ipv4_media_ports_missing",
    )
    assert "IPv6 is optional" in self_test_repair_action(
        "firewall",
        "ipv6_media_ports_missing",
    )
    assert self_test_repair_action("unknown", "missing") is None


def test_ok_self_test_clears_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            self_test_status={
                "ok": True,
                "checks": {"firewall": {"ok": True, "reason": "media_ports_open"}},
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_ui_event_watchdog_creates_repair_issue() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "ui_event_waiters": 4,
                    "ui_event_waiter_capacity": 4,
                    "ui_event_waiter_overflows": 2,
                }
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["translation_key"] == DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE
    assert issue["translation_placeholders"]["capacity"] == "4"
    assert issue["translation_placeholders"]["overflows"] == "2"
    assert issue["translation_placeholders"]["waiters"] == "4"


def test_ui_event_watchdog_ignores_historical_overflow() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "ui_event_waiters": 0,
                    "ui_event_waiter_capacity": 4,
                    "ui_event_waiter_overflows": 2,
                }
            )
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(DEVICE_AGENT_UI_EVENT_WATCHDOG_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_missing_core_qml_hook_creates_fixable_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "qml_core_patch": True,
                }
            },
            qml_patch_status={
                "available": True,
                "patched": False,
                "state": "original",
                "core_patched": False,
                "core_state": "original",
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE
    assert issue["translation_placeholders"]["core_state"] == "original"


def test_an_unknown_qt5_display_shows_a_notice_instead_of_the_core_hook_repair() -> None:
    runtime = FakeRuntimeData(
        capabilities={"maintenance": {"supported": True, "qml_core_patch": True}},
        qml_patch_status={
            "available": True, "patched": False, "state": "original",
            "core_patched": False, "core_state": "original", "gui_running": True,
            "qt5_overlay": "off", "qt5_unsupported": "display_program_unknown",
        },
    )
    entry = FakeEntry(data={CONF_VIDEO_ENABLED: True}, runtime_data=runtime)

    async_sync_entry_repair_issues(FakeHass(), entry)

    core_issue = repair_issue_id(DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE, entry.entry_id)
    notice = repair_issue_id(DEVICE_DISPLAY_UNSUPPORTED_ISSUE, entry.entry_id)
    assert core_issue not in CREATED_ISSUES and core_issue in DELETED_ISSUES
    assert CREATED_ISSUES[notice]["is_fixable"] is False
    assert CREATED_ISSUES[notice]["translation_placeholders"]["reason"] == "display_program_unknown"

    runtime.qml_patch_status = {**runtime.qml_patch_status, "qt5_unsupported": None}
    async_sync_entry_repair_issues(FakeHass(), entry)
    assert notice in DELETED_ISSUES


def test_missing_core_qml_hook_without_supported_action_clears_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "qml_patch": True,
                }
            },
            qml_patch_status={
                "available": True,
                "patched": False,
                "state": "original",
                "core_patched": False,
                "core_state": "original",
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue_id = repair_issue_id(DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE, entry.entry_id)
    assert issue_id not in CREATED_ISSUES
    assert issue_id in DELETED_ISSUES


def test_present_core_qml_hook_clears_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "maintenance": {
                    "supported": True,
                    "qml_core_patch": True,
                }
            },
            qml_patch_status={
                "available": True,
                "patched": False,
                "state": "original",
                "core_patched": True,
                "core_state": "patched",
            }
        )
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


@pytest.mark.parametrize("transaction", ["stuck", "pending", "recovered", None])
def test_a_stuck_display_write_raises_a_warning_issue(transaction: str | None) -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            qml_patch_status={
                "available": True,
                "patched": True,
                "state": "patched",
                "core_patched": True,
                "core_state": "patched",
                "transaction": transaction,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue_id = repair_issue_id(DEVICE_QML_TRANSACTION_STUCK_ISSUE, entry.entry_id)
    if transaction == "stuck":
        issue = CREATED_ISSUES[issue_id]
        assert issue["severity"] == "warning"
        assert issue["is_fixable"] is False
        assert issue["translation_key"] == DEVICE_QML_TRANSACTION_STUCK_ISSUE
    else:
        assert issue_id not in CREATED_ISSUES
        assert issue_id in DELETED_ISSUES


def test_missing_device_user_media_identity_creates_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "home_call": {"supported": True},
                "maintenance": {
                    "supported": True,
                    "device_user_ensure": True,
                },
            },
            device_user_status={
                "homeassistant_user_present": False,
                "media_identity_available": False,
                "routes_consistent": False,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id)]
    assert issue["severity"] == "error"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == DEVICE_USER_REQUIRED_ISSUE
    assert issue["translation_placeholders"]["reason"] == "homeassistant_user_missing"


def test_unavailable_device_user_status_does_not_create_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {
                    "supported": True,
                    "device_user_ensure": True,
                },
            },
            device_user_status={
                "available": False,
                "supported": True,
                "homeassistant_user_present": None,
                "media_identity_available": None,
                "routes_consistent": None,
                "error": "status_failed",
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES


def test_device_user_with_missing_media_identity_creates_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {"supported": True, "device_user_ensure": True},
            },
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": False,
                "routes_consistent": True,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id)]
    assert issue["translation_placeholders"]["reason"] == "media_identity_missing"


def test_device_user_with_missing_device_routing_creates_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {"supported": True, "device_user_ensure": True},
            },
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
                "device_routing_applied": False,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id)]
    assert issue["translation_placeholders"]["reason"] == "device_routing_missing"


def test_device_user_with_missing_media_label_clears_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "home_call": {"supported": True},
                "maintenance": {"supported": True, "device_user_ensure": True},
            },
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
                "device_routing_applied": True,
                "media_user_label_applied": False,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES


def test_complete_device_user_status_clears_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
                "device_routing_applied": True,
                "media_user_label_applied": True,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) in DELETED_ISSUES
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES


def test_device_user_without_homeassistant_user_creates_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "maintenance": {"supported": True, "device_user_ensure": True},
            },
            device_user_status={
                "homeassistant_user_present": False,
                "media_identity_available": True,
                "routes_consistent": False,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id)]
    assert issue["severity"] == "error"
    assert issue["translation_placeholders"]["reason"] == "homeassistant_user_missing"


def test_homeassistant_user_with_incomplete_routes_creates_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            capabilities={
                "home_call": {"supported": True},
                "maintenance": {
                    "supported": True,
                    "device_user_ensure": True,
                },
            },
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": False,
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id)]
    assert issue["severity"] == "error"
    assert issue["is_fixable"] is True
    assert issue["translation_placeholders"]["reason"] == (
        "homeassistant_routes_inconsistent"
    )


def test_ready_media_setup_clears_media_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(
                available=True,
                event_subscription_last_success_at=datetime(2026, 6, 2, tzinfo=UTC),
            ),
            agent_info={"version": "1.2.3"},
            capabilities={
                "doorbell_video": {"supported": True},
                "doorbell_call": {"supported": True},
            },
            device_user_status={
                "homeassistant_user_present": True,
                "device_routing_applied": True,
                "media_user_label_applied": True,
            },
            self_test_status={
                "ok": True,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {"ok": True},
                    "rtsp": {"ok": True},
                    "talkback_rtp": {"ok": True},
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": True},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_media_setup_with_no_fixable_checks_clears_media_repair_issue() -> None:
    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(available=True),
            capabilities={"doorbell_video": {"supported": True}},
            self_test_status={
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {"ok": True},
                    "rtsp": {"ok": True},
                    "talkback_rtp": {"ok": True},
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": False},
                },
            },
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_unsupported_callback_url_creates_repair_issue() -> None:
    connection_state = C300XConnectionState()
    connection_state.mark_event_subscription_attempt(
        "https://homeassistant.local:8123/api/webhook/private",
        1,
        datetime(2026, 6, 2, tzinfo=UTC),
    )
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(connection_state=connection_state),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[
        repair_issue_id(UNSUPPORTED_CALLBACK_URL_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == "warning"
    assert issue["is_fixable"] is True
    assert issue["translation_key"] == UNSUPPORTED_CALLBACK_URL_ISSUE
    assert issue["translation_placeholders"]["scheme"] == "https"
    assert issue["translation_placeholders"]["host_type"] == "mdns"


def _https_delivery_state(error: str | None, url: str) -> C300XConnectionState:
    connection_state = C300XConnectionState()
    connection_state.mark_event_subscription_success(
        "sub-1", 1, url, datetime(2026, 6, 2, tzinfo=UTC)
    )
    connection_state.event_subscription_delivery_error = error
    return connection_state


def test_untrusted_callback_certificate_creates_error_issue_without_fix() -> None:
    issue_id = repair_issue_id(CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE, "entry-1")
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={"https_callbacks": True},
            connection_state=_https_delivery_state(
                "https_certificate_invalid", "https://ha.lan.example:8123/api/webhook/x"
            ),
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[issue_id]
    assert issue["severity"] == repair_issues.ir.IssueSeverity.ERROR
    assert issue["is_fixable"] is False
    assert issue["translation_key"] == CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE
    assert repair_issue_id(UNSUPPORTED_CALLBACK_URL_ISSUE, "entry-1") not in CREATED_ISSUES


@pytest.mark.parametrize(
    ("error", "url"),
    [
        (None, "https://ha.lan.example:8123/api/webhook/x"),
        ("https_timeout", "https://ha.lan.example:8123/api/webhook/x"),
        ("https_certificate_invalid", "http://192.0.2.10:8123/api/webhook/x"),
    ],
)
def test_untrusted_callback_certificate_issue_clears_otherwise(error, url) -> None:
    issue_id = repair_issue_id(CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE, "entry-1")
    CREATED_ISSUES[issue_id] = {}
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={"https_callbacks": True},
            connection_state=_https_delivery_state(error, url),
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert issue_id not in CREATED_ISSUES
    assert issue_id in DELETED_ISSUES


class _HttpsOnlyHass(FakeHass):
    config = types.SimpleNamespace(api=types.SimpleNamespace(use_ssl=True))


def _https_only_hass() -> FakeHass:
    return _HttpsOnlyHass()


def test_untrusted_certificate_on_https_only_ha_advises_no_http_address() -> None:
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={"https_callbacks": True},
            connection_state=_https_delivery_state(
                "https_certificate_invalid", "https://ha.lan.example:8123/api/webhook/x"
            ),
        ),
    )

    async_sync_entry_repair_issues(_https_only_hass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE, "entry-1")]
    assert issue["translation_key"] == CALLBACK_CERTIFICATE_UNTRUSTED_HTTPS_ONLY


@pytest.mark.parametrize("error", ["https_transfer_failed", "https_timeout"])
def test_unreachable_https_callback_raises_its_issue(error) -> None:
    issue_id = repair_issue_id("callback_https_unreachable", "entry-1")
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={"https_callbacks": True},
            connection_state=_https_delivery_state(
                error, "https://ha.lan-only.example:8123/api/webhook/x"
            ),
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[issue_id]
    assert issue["severity"] == repair_issues.ir.IssueSeverity.ERROR
    assert issue["is_fixable"] is False
    assert issue["translation_key"] == "callback_https_unreachable"
    assert repair_issue_id(CALLBACK_CERTIFICATE_UNTRUSTED_ISSUE, "entry-1") not in CREATED_ISSUES


@pytest.mark.parametrize(
    ("error", "url"),
    [
        (None, "https://ha.lan-only.example:8123/api/webhook/x"),
        ("https_certificate_invalid", "https://ha.lan-only.example:8123/api/webhook/x"),
        ("https_http_status", "https://ha.lan-only.example:8123/api/webhook/x"),
        ("https_transfer_failed", "http://192.0.2.10:8123/api/webhook/x"),
    ],
)
def test_unreachable_https_callback_issue_clears_otherwise(error, url) -> None:
    issue_id = repair_issue_id("callback_https_unreachable", "entry-1")
    CREATED_ISSUES[issue_id] = {}
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            capabilities={"https_callbacks": True},
            connection_state=_https_delivery_state(error, url),
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert issue_id not in CREATED_ISSUES


def test_missing_local_https_address_raises_and_clears_its_issue() -> None:
    issue_id = repair_issue_id(CALLBACK_ADDRESS_UNAVAILABLE_ISSUE, "entry-1")
    state = C300XConnectionState()
    state.event_subscription_no_local_address = True
    entry = FakeEntry(runtime_data=FakeRuntimeData(connection_state=state))

    async_sync_entry_repair_issues(_https_only_hass(), entry)

    issue = CREATED_ISSUES[issue_id]
    assert issue["severity"] == repair_issues.ir.IssueSeverity.ERROR
    assert issue["is_fixable"] is False
    assert issue["translation_key"] == CALLBACK_ADDRESS_UNAVAILABLE_ISSUE
    assert issue["translation_placeholders"]["https_example"] == "https://ha.example.com:8123"

    state.event_subscription_no_local_address = False
    async_sync_entry_repair_issues(_https_only_hass(), entry)

    assert issue_id not in CREATED_ISSUES
    assert issue_id in DELETED_ISSUES


def test_clean_callback_url_clears_repair_issue() -> None:
    display_bridge = C300XCallbackDiagnostics()
    display_bridge.mark_callback_attempt(
        "http://192.0.2.10:8123/api/webhook/private",
        datetime(2026, 6, 2, tzinfo=UTC),
    )
    entry = FakeEntry(
        runtime_data=FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                display_bridge_diagnostics=display_bridge
            )
        ),
    )

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert (
        repair_issue_id(UNSUPPORTED_CALLBACK_URL_ISSUE, entry.entry_id)
        in DELETED_ISSUES
    )


def test_media_watchdog_creates_error_repair_issue() -> None:
    entry = FakeEntry()

    async_create_media_watchdog_issue(
        FakeHass(),
        entry,
        reason="agent_cpu_high_95.0_percent_300s",
        cpu_percent=95.0,
        duration_seconds=300,
    )

    issue = CREATED_ISSUES[
        repair_issue_id(MEDIA_WATCHDOG_TIMEOUT_ISSUE, entry.entry_id)
    ]
    assert issue["severity"] == repair_issues.ir.IssueSeverity.ERROR
    assert issue["translation_key"] == MEDIA_WATCHDOG_TIMEOUT_ISSUE
    assert issue["translation_placeholders"]["cpu_percent"] == "95.0"
    assert issue["translation_placeholders"]["duration_seconds"] == "300"


def test_repair_issue_defensive_helpers_cover_edge_paths(monkeypatch) -> None:
    assert repair_issues._callback_problem(  # noqa: SLF001 - targeted helper coverage
        types.SimpleNamespace(runtime_data=None)
    ) is None
    assert media_setup_fixable_checks(
        ["capabilities", "rtsp"],
        {},
    ) == ["agent_update"]
    assert media_setup_fixable_checks(
        ["forwarding_homeassistant"],
        {"smartphone_forwarding": {"supported": True}},
    ) == []
    assert media_setup_has_only_device_user_failures(
        ["homeassistant_user", "device_routing"]
    )
    assert media_setup_has_non_device_user_failure(
        ["homeassistant_user", "firewall"]
    )
    assert not media_setup_has_non_device_user_failure(
        ["homeassistant_user", "forwarding_homeassistant"]
    )
    assert repair_issues._entry_media_enabled(  # noqa: SLF001
        FakeEntry(
            data={CONF_VIDEO_ENABLED: True},
            options={CONF_VIDEO_ENABLED: False},
        )
    ) is False

    display_bridge = types.SimpleNamespace(
        callback_scheme="https",
        callback_host_type="mdns",
    )
    assert repair_issues._callback_problem(  # noqa: SLF001
        FakeEntry(
            runtime_data=FakeRuntimeData(
                diagnostics=C300XRuntimeDiagnostics(
                    display_bridge_diagnostics=display_bridge
                )
            )
        )
    ) == {
        "source": "display bridge",
        "scheme": "https",
        "host_type": "mdns",
    }

    monkeypatch.setattr(repair_issues, "er", None)
    assert repair_issues._entity_exists(FakeHass(), "sensor.anything") is False  # noqa: SLF001


class _RealisticEntry:
    """A config entry shaped like Home Assistant's own.

    ConfigEntry.__init__ wraps data and options in MappingProxyType, so a
    dict check is False for every production entry while the plain-dict test
    fakes used elsewhere hide that completely.
    """

    def __init__(self, **values: object) -> None:
        self.data = MappingProxyType(dict(values))
        self.options = MappingProxyType({})


def test_media_gate_reads_a_real_config_entry() -> None:
    """This gate fronts the media-setup, device-user and QML-hook Repair
    issues: when it answers False they are deleted instead of raised, so the
    whole class of media setup guidance never reaches a real install."""

    entry = _RealisticEntry(**{CONF_VIDEO_ENABLED: True})

    assert isinstance(entry.data, dict) is False
    assert _entry_media_enabled(entry) is True  # type: ignore[arg-type]


def test_media_gate_reads_options_of_a_real_config_entry() -> None:
    entry = _RealisticEntry()
    entry.options = MappingProxyType({CONF_VIDEO_ENABLED: True})

    assert _entry_media_enabled(entry) is True  # type: ignore[arg-type]


def test_unprovisioned_forwarding_is_not_offered_as_a_fixable_repair() -> None:
    """A Ring Call routing limitation must not become a media Repair."""

    entry = FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(available=True),
            capabilities={
                "doorbell_call": {"supported": True},
                "smartphone_forwarding": {"supported": True},
            },
            event_state=types.SimpleNamespace(
                smartphone_forwarding_mode="unprovisioned"
            ),
            self_test_status={
                "ok": True,
                "checks": {
                    name: {"ok": True}
                    for name in (
                        "capabilities",
                        "firewall",
                        "rtsp",
                        "talkback_rtp",
                        "homeassistant_user",
                        "device_routing",
                        "startup",
                    )
                },
            },
        ),
    )

    CREATED_ISSUES.clear()
    async_sync_entry_repair_issues(FakeHass(), entry)

    assert CREATED_ISSUES == {}


@pytest.mark.parametrize("media_user_missing", [False, True])
def test_no_local_https_address_raises_only_the_address_issue(media_user_missing: bool) -> None:
    """A fresh start without a local https address fails the callback check.

    All syncs run. Against the same station with a delivering callback, the
    only added issue is callback_address_unavailable: no unsupported callback
    issue with unknown placeholders, no media setup issue, and the media user
    issue is not hidden by it.
    """

    def created_issues(no_local_address: bool) -> set[str]:
        CREATED_ISSUES.clear()
        state = C300XConnectionState()
        if no_local_address:
            state.mark_event_subscription_failure(
                datetime.now(UTC), "NoLocalCallbackAddressError: no local address"
            )
            state.event_subscription_no_local_address = True
        else:
            state.mark_event_subscription_success(
                "sub", 1, "http://198.51.100.5:8123/api/webhook/x", datetime.now(UTC)
            )
        state.mark_connected()
        entry = FakeEntry(
            data={CONF_VIDEO_ENABLED: True},
            runtime_data=FakeRuntimeData(
                connection_state=state,
                capabilities={
                    "doorbell_video": {"supported": True},
                    "doorbell_call": {"supported": True},
                    "maintenance": {
                        "supported": True,
                        "firewall_apply": True,
                        "device_user_ensure": True,
                    },
                },
                device_user_status={
                    "homeassistant_user_present": not media_user_missing,
                    "media_identity_available": True,
                    "routes_consistent": True,
                },
                self_test_status={
                    "ok": not media_user_missing,
                    "checks": {
                        "capabilities": {"ok": True},
                        "firewall": {"ok": True},
                        "rtsp": {"ok": True},
                        "talkback_rtp": {"ok": True},
                        "homeassistant_user": {"ok": not media_user_missing},
                        "device_routing": {"ok": True},
                        "startup": {"ok": True},
                    },
                },
            ),
        )
        async_sync_entry_repair_issues(FakeHass(), entry)
        if no_local_address:
            assert "callback_url" in repair_issues.media_readiness(entry)["failed_checks"]
        return {
            issue_type
            for issue_type in repair_issues.ALL_REPAIR_ISSUES
            if repair_issue_id(issue_type, entry.entry_id) in CREATED_ISSUES
        }

    baseline = created_issues(False)
    assert (DEVICE_USER_REQUIRED_ISSUE in baseline) is media_user_missing
    assert created_issues(True) == baseline | {repair_issues.CALLBACK_ADDRESS_UNAVAILABLE_ISSUE}


def _foreign_route_entry(*, firewall_ok: bool, refusal: str = "foreign_active_route") -> FakeEntry:
    """A station whose route.conf the agent refuses, as the agent reports it."""

    from custom_components.bticino_c300x.api import normalize_device_user_status

    return FakeEntry(
        data={CONF_VIDEO_ENABLED: True},
        runtime_data=FakeRuntimeData(
            connection_state=types.SimpleNamespace(
                available=True,
                event_subscription_last_success_at=datetime(2026, 6, 2, tzinfo=UTC),
            ),
            capabilities={
                "doorbell_video": {"supported": True},
                "doorbell_call": {"supported": True},
                "maintenance": {"supported": True, "firewall_apply": True, "device_user_ensure": True},
            },
            device_user_status=normalize_device_user_status({
                "ok": True, "status_available": True, "supported": False,
                "domain_present": True, "device_user_present": True,
                "homeassistant_user_present": False, "media_identity_available": False,
                "routes_consistent": False, "route_conf_is_symlink": False,
                "error": refusal,
            }),
            self_test_status=normalize_self_test({
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True, "reason": "ok"},
                    "firewall": {"ok": firewall_ok, "reason": "media_ports_open"
                                 if firewall_ok else "ipv4_media_ports_missing"},
                    "rtsp": {"ok": True, "reason": "rtsp_ready"},
                    "talkback_rtp": {"ok": True, "reason": "talkback_rtp_ready"},
                    "homeassistant_user": {
                        "ok": False, "reason": refusal, "supported": False,
                        "homeassistant_user_present": False, "error": refusal,
                    },
                    "device_routing": {"ok": False, "reason": f"not_checked_{refusal}"},
                    "startup": {"ok": True, "reason": "startup_link_ok"},
                },
            }),
        ),
    )


@pytest.mark.parametrize(
    ("refusal", "other"),
    [("foreign_active_route", "unsupported_active_route"), ("unsupported_active_route", "foreign_active_route")],
)
def test_a_foreign_active_route_raises_one_clear_issue_and_no_media_user_repair(refusal: str, other: str) -> None:
    entry = _foreign_route_entry(firewall_ok=True, refusal=refusal)

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id(refusal, entry.entry_id)]
    assert issue["is_fixable"] is False
    assert issue["severity"] == "error"
    assert issue["translation_key"] == refusal
    # Only a proven foreign file gets the text that names a tool and a reflash.
    assert repair_issue_id(other, entry.entry_id) not in CREATED_ISSUES
    # None of these sends the user to a media-user setup that the agent refuses.
    for misleading in (
        DEVICE_USER_REQUIRED_ISSUE,
        MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
        DEVICE_AGENT_SELF_TEST_FAILED_ISSUE,
    ):
        assert repair_issue_id(misleading, entry.entry_id) not in CREATED_ISSUES
    readiness = repair_issues.media_readiness(entry)
    assert readiness["failed_checks"] == ["active_route"]
    assert readiness["recommended_action"] == "restore_stock_call_routing"


def test_a_foreign_active_route_leaves_other_media_repairs_without_the_media_user() -> None:
    entry = _foreign_route_entry(firewall_ok=False)

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id("foreign_active_route", entry.entry_id) in CREATED_ISSUES
    media = CREATED_ISSUES[repair_issue_id(MEDIA_SETUP_REPAIR_REQUIRED_ISSUE, entry.entry_id)]
    assert media["translation_placeholders"]["fixable_checks"] == "firewall"
    self_test = CREATED_ISSUES[repair_issue_id(DEVICE_AGENT_SELF_TEST_FAILED_ISSUE, entry.entry_id)]
    assert self_test["translation_placeholders"]["failed_checks"] == "firewall"
    assert "media-user setup" not in self_test["translation_placeholders"]["actions"]
    assert repair_issue_id(DEVICE_USER_REQUIRED_ISSUE, entry.entry_id) not in CREATED_ISSUES


@pytest.mark.parametrize("refusal", ["foreign_active_route", "unsupported_active_route"])
def test_the_foreign_route_issue_clears_once_the_stock_route_is_back(refusal: str) -> None:
    entry = _foreign_route_entry(firewall_ok=True, refusal=refusal)
    async_sync_entry_repair_issues(FakeHass(), entry)
    entry.runtime_data.device_user_status = {"homeassistant_user_present": False, "available": True}
    entry.runtime_data.self_test_status = {}

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id(refusal, entry.entry_id) not in CREATED_ISSUES
    # Unloading the entry clears it with the other issues.
    assert refusal in ALL_REPAIR_ISSUES


def test_a_route_that_turns_out_unreadable_swaps_the_issue() -> None:
    entry = _foreign_route_entry(firewall_ok=True)
    async_sync_entry_repair_issues(FakeHass(), entry)
    assert repair_issue_id("foreign_active_route", entry.entry_id) in CREATED_ISSUES
    unreadable = _foreign_route_entry(firewall_ok=True, refusal="unsupported_active_route")
    entry.runtime_data.device_user_status = unreadable.runtime_data.device_user_status
    entry.runtime_data.self_test_status = unreadable.runtime_data.self_test_status

    async_sync_entry_repair_issues(FakeHass(), entry)

    assert repair_issue_id("foreign_active_route", entry.entry_id) not in CREATED_ISSUES
    assert repair_issue_id("unsupported_active_route", entry.entry_id) in CREATED_ISSUES


def _texts(language: str) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1] / "custom_components/bticino_c300x"
    path = root / ("strings.json" if language == "strings" else f"translations/{language}.json")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("language", ["strings", "en", "de", "fr", "es", "it"])
def test_only_a_foreign_route_file_tells_to_reflash(language: str) -> None:
    """A route the agent cannot read proves no other tool; its texts send nobody to a reflash."""

    texts = _texts(language)
    issues = texts["issues"]
    foreign = [
        issues["foreign_active_route"]["description"],
        texts["exceptions"]["foreign_active_route"]["message"],
        *(issues[flow]["fix_flow"]["error"]["foreign_active_route"]
          for flow in ("device_user_required", "media_setup_repair_required")),
    ]
    unknown = [
        issues["unsupported_active_route"]["title"],
        issues["unsupported_active_route"]["description"],
        texts["exceptions"]["unsupported_active_route"]["message"],
        *(issues[flow]["fix_flow"]["error"]["unsupported_active_route"]
          for flow in ("device_user_required", "media_setup_repair_required")),
    ]
    for text in foreign:
        assert "BTicino Companion" in text and "SSH" in text
    for text in unknown:
        assert "Companion" not in text and "SSH" not in text
    if language in {"strings", "en"}:
        assert all("reflash" in text for text in foreign)
        assert not any("reflash" in text or "another tool" in text for text in unknown)
        # Only what is proven: the agent does not read a route it does not own,
        # so the impact is that it can no longer be managed or checked.
        for text in (issues["foreign_active_route"]["description"], issues["unsupported_active_route"]["description"]):
            assert "can no longer manage the call routing or check that ring calls reach it" in text
            assert "not routed" not in text and "video and calls" not in text
        # The way out the setup supports: the same address, the agent install.
        assert "with the station's address" in issues["foreign_active_route"]["description"]


@pytest.mark.parametrize(("model", "translation_key"), [
    ("C300X", "foreign_active_route"),
    ("C100X", "foreign_active_route_c100x"),
])
def test_the_c100x_reads_how_its_display_pages_come_back_after_the_reinstall(model: str, translation_key: str) -> None:
    entry = _foreign_route_entry(firewall_ok=True)
    entry.runtime_data.agent_info = {"model": model}

    async_sync_entry_repair_issues(FakeHass(), entry)

    issue = CREATED_ISSUES[repair_issue_id("foreign_active_route", entry.entry_id)]
    assert issue["translation_key"] == translation_key
    assert issue["translation_placeholders"]["model"] == model


@pytest.mark.parametrize("language", ["strings", "en", "de", "fr", "es", "it"])
def test_the_c100x_texts_after_a_reinstall_name_the_activation_button(language: str) -> None:
    """Its pages come back only when the user activates them: the texts say how, never that it happens alone."""

    texts = _texts(language)
    button = f"**{texts['entity']['button']['activate_display_pages']['name']}**"
    issues = texts["issues"]
    twin, base = issues["foreign_active_route_c100x"], issues["foreign_active_route"]
    assert twin["title"] == base["title"]
    assert twin["description"].startswith(base["description"]) and button in twin["description"]
    abort = texts["config"]["abort"]
    assert abort["reinstall_entry_updated_c100x"].startswith(abort["reinstall_entry_updated"])
    assert button in abort["reinstall_entry_updated_c100x"]
    if language in {"strings", "en"}:
        for text in (twin["description"], abort["reinstall_entry_updated_c100x"]):
            assert "automatic" not in text
        page = (Path(__file__).resolve().parents[1] / "docs/classe-100x/4-troubleshooting.md").read_text(encoding="utf-8")
        row = next(line for line in page.splitlines() if "(`foreign_active_route`)" in line)
        assert button in row

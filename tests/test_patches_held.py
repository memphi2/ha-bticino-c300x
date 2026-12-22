"""Home Assistant reports a station that left its patches off and lets it try again."""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest
from test_agent_update_repairs import FakeEntry, FakeHass, FakePatchApi, FakeRuntimeData
from test_repair_issues import CREATED_ISSUES, DELETED_ISSUES
from test_repair_issues import FakeEntry as IssueEntry
from test_repair_issues import FakeHass as IssueHass
from test_repair_issues import FakeRuntimeData as IssueRuntimeData
from test_repair_issues import repair_registry_boundary as repair_registry_boundary
from test_repair_survives_dropped_request import _settle

from custom_components.bticino_c300x import (
    agent_diagnostics,
    patches_held,
    repair_issues,
    repairs,
)
from custom_components.bticino_c300x._api_normalize import normalize_agent_diagnostics
from custom_components.bticino_c300x.api_errors import C300XAgentApiError
from custom_components.bticino_c300x.const import CONF_VIDEO_ENABLED
from custom_components.bticino_c300x.data import C300XRuntimeDiagnostics
from custom_components.bticino_c300x.repair_issues import (
    DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE,
    DEVICE_USER_REQUIRED_ISSUE,
    MEDIA_SETUP_REPAIR_REQUIRED_ISSUE,
    PATCHES_HELD_ISSUE,
    async_sync_entry_repair_issues,
    repair_issue_id,
)

HELD = repair_issue_id(PATCHES_HELD_ISSUE, "entry-1")
CORE = repair_issue_id(DEVICE_CORE_QML_HOOK_REQUIRED_ISSUE, "entry-1")


@pytest.fixture(autouse=True)
def _fresh_registry():
    CREATED_ISSUES.clear()
    DELETED_ISSUES.clear()


@pytest.fixture
def display_checks(monkeypatch) -> list[str]:
    """Each check whether the display pages need their repair."""
    checks: list[str] = []
    monkeypatch.setattr(repair_issues, "_sync_device_core_qml_hook_issue",
                        lambda _hass, entry: checks.append(entry.entry_id))
    return checks


def _issue_entry(held: bool | None) -> IssueEntry:
    return IssueEntry(
        runtime_data=IssueRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(agent_diagnostics={"patches_held": held}),
        ),
    )


def test_a_station_without_its_patches_gets_a_repair_instead_of_the_display_one(display_checks) -> None:
    entry = _issue_entry(True)
    async_sync_entry_repair_issues(IssueHass(), entry)
    issue = CREATED_ISSUES[HELD]
    assert (issue["severity"], issue["is_fixable"], issue["translation_key"]) == (
        "warning", True, PATCHES_HELD_ISSUE)
    assert CORE in DELETED_ISSUES and display_checks == []


@pytest.mark.parametrize("held", [False, None])
def test_with_its_patches_the_repair_goes(held: bool | None, display_checks) -> None:
    entry = _issue_entry(held)
    async_sync_entry_repair_issues(IssueHass(), entry)
    assert HELD not in CREATED_ISSUES and HELD in DELETED_ISSUES
    assert display_checks == [entry.entry_id]


_MEDIA_USER_MISSING = {
    "homeassistant_user_present": False, "media_identity_available": True, "routes_consistent": False,
}
_FIREWALL_AND_MEDIA_USER_FAILED = {
    "ok": False,
    "checks": {
        "capabilities": {"ok": True}, "firewall": {"ok": False, "reason": "ipv4_media_ports_missing"},
        "rtsp": {"ok": True}, "talkback_rtp": {"ok": True}, "homeassistant_user": {"ok": False},
        "device_routing": {"ok": False}, "startup": {"ok": True},
    },
}


@pytest.mark.parametrize(("self_test", "issue"), [
    (None, DEVICE_USER_REQUIRED_ISSUE),
    (_FIREWALL_AND_MEDIA_USER_FAILED, MEDIA_SETUP_REPAIR_REQUIRED_ISSUE),
])
def test_a_station_without_its_patches_gets_no_media_repair_it_would_refuse(self_test, issue) -> None:
    def entry(held: bool) -> IssueEntry:
        return IssueEntry(
            data={CONF_VIDEO_ENABLED: True},
            runtime_data=IssueRuntimeData(
                connection_state=types.SimpleNamespace(available=True),
                capabilities={
                    "doorbell_video": {"supported": True}, "doorbell_call": {"supported": True},
                    "maintenance": {"supported": True, "firewall_apply": True, "device_user_ensure": True},
                },
                device_user_status=dict(_MEDIA_USER_MISSING),
                self_test_status=self_test,
                diagnostics=C300XRuntimeDiagnostics(agent_diagnostics={"patches_held": held}),
            ),
        )

    media = repair_issue_id(issue, "entry-1")
    async_sync_entry_repair_issues(IssueHass(), entry(False))
    assert media in CREATED_ISSUES
    CREATED_ISSUES.clear()
    async_sync_entry_repair_issues(IssueHass(), entry(True))
    assert HELD in CREATED_ISSUES and media not in CREATED_ISSUES and media in DELETED_ISSUES


def test_a_write_the_agent_pushes_keeps_the_repair(monkeypatch, display_checks) -> None:
    entry = IssueEntry(
        runtime_data=IssueRuntimeData(
            capabilities={"doorbell_events": True, "diagnostics": {"supported": True}},
            diagnostics=C300XRuntimeDiagnostics(agent_diagnostics=normalize_agent_diagnostics(
                {"patches_held": True, "agent_write_count": 1, "agent_init_link_ok": True})),
        ),
    )
    async_sync_entry_repair_issues(IssueHass(), entry)
    assert HELD in CREATED_ISSUES
    # What the agent pushes after each of its writes.
    agent_diagnostics.apply_agent_diagnostics_event(IssueHass(), entry, {
        "agent_write_count": 2, "last_write_at": 1700000000, "last_write_class": "config",
        "last_write_reason": "settings", "qml_patch_last_action": ""})
    stored = entry.runtime_data.diagnostics.agent_diagnostics
    assert (stored["agent_write_count"], stored["patches_held"], stored["agent_init_link_ok"]) == (2, True, True)
    assert HELD in CREATED_ISSUES and HELD not in DELETED_ISSUES


def test_the_agent_field_reaches_home_assistant() -> None:
    assert normalize_agent_diagnostics({"patches_held": True})["patches_held"] is True
    assert normalize_agent_diagnostics({})["patches_held"] is None


class _Station(FakePatchApi):
    def __init__(self, fails: bool) -> None:
        super().__init__()
        self.fails = fails
        self.reboots: list[bool] = []

    async def async_reboot(self, *, retry_patches: bool = False) -> dict[str, Any]:
        self.reboots.append(retry_patches)
        if self.fails:
            raise C300XAgentApiError("unreachable")
        return {"ok": True}


async def _flow(monkeypatch, fails: bool) -> tuple[Any, _Station, FakeEntry, list[str]]:
    deleted: list[str] = []
    monkeypatch.setattr(patches_held, "async_delete_repair_issue", lambda _hass, _entry, issue: deleted.append(issue))
    api = _Station(fails)
    entry = FakeEntry(runtime_data=FakeRuntimeData(
        api, diagnostics=C300XRuntimeDiagnostics(agent_diagnostics={"patches_held": True})))
    flow = await repairs.async_create_fix_flow(
        FakeHass(entry), HELD, {"issue_type": PATCHES_HELD_ISSUE, "entry_id": "entry-1"})
    flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
    flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
    flow.async_abort = lambda **kwargs: {"type": "abort", **kwargs}
    return flow, api, entry, deleted


def test_the_repair_restarts_the_station_with_its_patches(monkeypatch) -> None:
    async def run() -> None:
        flow, api, entry, deleted = await _flow(monkeypatch, fails=False)
        assert isinstance(flow, patches_held.PatchesHeldRepairFlow)
        form = await flow.async_step_init()
        assert form["step_id"] == "confirm" and api.reboots == []
        assert await flow.async_step_confirm({}) == {"type": "create_entry", "data": {}}
        await _settle()
        assert api.reboots == [True]
        assert deleted == [PATCHES_HELD_ISSUE]
        # Until the station answers again after its start.
        assert entry.runtime_data.diagnostics.agent_diagnostics["patches_held"] is None

    asyncio.run(run())


def test_a_restart_the_station_refuses_keeps_the_repair(monkeypatch) -> None:
    async def run() -> None:
        flow, api, entry, deleted = await _flow(monkeypatch, fails=True)
        result = await flow.async_step_confirm({})
        assert result["errors"] == {"base": "reboot_failed"}
        assert api.reboots == [True] and deleted == []
        assert entry.runtime_data.diagnostics.agent_diagnostics["patches_held"] is True

    asyncio.run(run())

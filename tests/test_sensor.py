# ruff: noqa: E402

from __future__ import annotations

import asyncio
import types
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from custom_components.bticino_c300x import agent_diagnostics
from custom_components.bticino_c300x._api_normalize import (
    normalize_agent_diagnostics,
    normalize_self_test,
)
from custom_components.bticino_c300x.agent_report import agent_write_diagnostics
from custom_components.bticino_c300x.api_errors import C300XAgentApiError
from custom_components.bticino_c300x.const import (
    SIGNAL_AGENT_INFO_CHANGED,
    SIGNAL_CONNECTION_STATE_CHANGED,
    SIGNAL_PANEL_HELD_CHANGED,
    SIGNAL_SYSTEM_METRICS_CHANGED,
)
from custom_components.bticino_c300x.data import (
    C300XRuntimeDiagnostics,
    C300XRuntimeResources,
)
from custom_components.bticino_c300x.entity import C300XEntity
from custom_components.bticino_c300x.media_readiness import media_readiness
from custom_components.bticino_c300x.sensor import (
    C300XAgentStatusSensor,
    C300XDeviceCpuSensor,
    C300XDeviceMemorySensor,
    C300XDeviceTemperatureSensor,
    C300XFlashWritesSensor,
    C300XMediaReadinessSensor,
    C300XStationStartedSensor,
    C300XTextMemosSensor,
    C300XVoicemailMessagesSensor,
    C300XVoiceMemosSensor,
)
from custom_components.bticino_c300x.sensor import (
    async_setup_entry as async_setup_sensor_entry,
)
from custom_components.bticino_c300x.system_metrics import (
    async_system_metrics as _async_system_metrics,
)
from custom_components.bticino_c300x.webhook import _refresh_stored_items


class _FakeApi:
    def __init__(self) -> None:
        self.metrics_calls = 0
        self.answering_machine_messages_calls = 0
        self.memos_calls = 0
        self.diagnostics_calls = 0
        self.doorbell_video_status_calls = 0
        self.validate_setup_calls = 0
        self.system_metrics_error: Exception | None = None
        self.answering_machine_messages_error: Exception | None = None
        self.memos_error: Exception | None = None
        self.validate_setup_error: Exception | None = None
        self.doorbell_video_status_error: Exception | None = None
        self.doorbell_video_status: dict[str, Any] = {
            "available": True,
            "media_owner": "idle",
            "window_available": False,
            "external_media_active": False,
            "bridge": {"clients": 0},
        }

    async def async_system_metrics(self) -> dict[str, Any]:
        self.metrics_calls += 1
        if self.system_metrics_error is not None:
            raise self.system_metrics_error
        return {
            "cpu_count": 2,
            "cpu_usage_percent": 3.5,
            "load_1m": 0.11,
            "load_5m": 0.22,
            "load_15m": 0.33,
            "load_1m_percent": 5.5,
            "load_5m_percent": 11.0,
            "load_15m_percent": 16.5,
            "memory_total_kb": 262144,
            "memory_available_kb": 196608,
            "memory_used_kb": 65536,
            "memory_usage_percent": 25.0,
            "temperature_c": 40.0,
            "temperature_source": "sysfs",
            "instance_id": "f" * 32,
            "sample_sequence": self.metrics_calls,
            "sample_age_ms": 0,
            "sample_interval_ms": 30000,
            "sample_interval_seconds": 30,
            "heartbeat_seconds": 600,
            "raw": {},
        }

    async def async_memos(self) -> dict[str, Any]:
        self.memos_calls += 1
        if self.memos_error is not None:
            raise self.memos_error
        return {
            "available": True,
            "total": 2,
            "text_total": 1,
            "voice_total": 1,
            "unread": 1,
            "read": 1,
            "newest_at": "2024-03-09T16:02:02Z",
            "memos": [
                {
                    "id": "text/memo_1",
                    "kind": "text",
                    "read": False,
                    "iso_time": "2024-03-09T16:02:01Z",
                    "has_text": True,
                    "has_audio": False,
                    "text": "local memo",
                    "text_truncated": False,
                },
                {
                    "id": "voice/memo_1",
                    "kind": "voice",
                    "read": True,
                    "iso_time": "2024-03-09T16:02:02Z",
                    "has_text": False,
                    "has_audio": True,
                    "text": None,
                    "text_truncated": False,
                },
            ],
            "raw": {},
        }

    async def async_answering_machine_messages(self) -> dict[str, Any]:
        self.answering_machine_messages_calls += 1
        if self.answering_machine_messages_error is not None:
            raise self.answering_machine_messages_error
        return {
            "available": True,
            "total": 1,
            "unread": 1,
            "read": 0,
            "newest_at": "2024-03-09T16:02:02Z",
            "messages": [
                {
                    "id": "message_1",
                    "read": False,
                    "unix_time": 1710000122,
                    "iso_time": "2024-03-09T16:02:02Z",
                    "has_video": True,
                    "media_mime_type": "video/x-msvideo",
                    "media_size": 12,
                },
            ],
            "raw": {},
        }

    async def async_validate_setup(self) -> dict[str, Any]:
        self.validate_setup_calls += 1
        if self.validate_setup_error is not None:
            raise self.validate_setup_error
        return {
            "version": "0.2.0",
            "implementation": "native-c",
            "api_version": "1",
            "model": "C300X",
            "firmware": "1.7.19",
            "capabilities": {},
        }

    async def async_diagnostics(self) -> dict[str, Any]:
        self.diagnostics_calls += 1
        return {
            "agent_write_count": 2,
            "last_write_at": 1770000000,
            "last_write_reason": "updated",
            "last_write_class": "config",
            "qml_patch_last_action": "apply",
            "loop_iterations": 10,
            "poll_wakeups": 4,
            "accepted_clients": 3,
            "last_wake_reason": "api",
            "last_poll_timeout_ms": 5000,
            "last_poll_count": 6,
            "open_fd_count": 9,
            "agent_init_script_present": True,
            "agent_init_link_ok": True,
            "subscription_count": 1,
            "recent_event_count": 4,
            "recent_event_capacity": 16,
            "display_bridge_registered": True,
            "display_bridge_disabled": False,
            "home_assistant_connected_this_run": True,
            "home_assistant_last_seen_at": 1770000010,
            "ui_event_revision": 7,
            "video_running": False,
            "video_rtsp_server_running": True,
            "video_media_starting": False,
            "video_call_active": False,
            "video_clients": 0,
            "video_bridge_running": True,
            "video_bridge_media_active": False,
            "video_bridge_stop_in_progress": False,
            "video_bridge_open_fds": 1,
            "video_bridge_active_threads": 1,
            "ring_receiver_running": False,
            "ring_registered": False,
            "ring_call_active": False,
            "ring_media_active": False,
            "home_call_running": False,
            "home_call_active": False,
            "raw": {},
        }

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        self.doorbell_video_status_calls += 1
        if self.doorbell_video_status_error is not None:
            raise self.doorbell_video_status_error
        return self.doorbell_video_status


class _FakeHass:
    data: dict[str, Any] = {}

    def __init__(self) -> None:
        self.bus = types.SimpleNamespace(async_listen=lambda *_args: (lambda: None))

    def async_create_task(self, coro: Any) -> asyncio.Task[Any]:
        return asyncio.create_task(coro)

    def verify_event_loop_thread(self, _what: str) -> None:
        return


@dataclass
class _FakeConnectionState:
    available: bool = True
    connection_state: str = "connected"
    reconnect_count: int = 0
    last_connection_stage: str | None = None
    last_reconnect_reason: str | None = None
    last_connection_error: str | None = None
    next_reconnect_delay_seconds: int | None = None


@dataclass
class _FakeRuntimeData:
    api: _FakeApi = field(default_factory=_FakeApi)
    event_state: Any = field(default_factory=types.SimpleNamespace)
    capabilities: dict[str, Any] = field(default_factory=dict)
    agent_info: dict[str, Any] = field(
        default_factory=lambda: {
            "version": "0.2.0",
            "implementation": "native-c",
            "api_version": "1",
            "model": "C300X",
        }
    )
    connection_state: _FakeConnectionState = field(default_factory=_FakeConnectionState)
    system_metrics: dict[str, Any] = field(default_factory=dict)
    system_metrics_updated_at: Any = None
    answering_machine_messages: dict[str, Any] = field(default_factory=dict)
    answering_machine_messages_updated_at: Any = None
    resources: C300XRuntimeResources = field(default_factory=C300XRuntimeResources)
    memos: dict[str, Any] = field(default_factory=dict)
    memos_updated_at: Any = None

    diagnostics: C300XRuntimeDiagnostics = field(
        default_factory=C300XRuntimeDiagnostics
    )

    device_user_status: dict[str, Any] = field(default_factory=dict)
    self_test_status: dict[str, Any] = field(default_factory=dict)
    agent_update_state: Any = None


@dataclass
class _FakeEntry:
    entry_id: str = "entry-1"
    title: str = "C300X"
    data: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    runtime_data: _FakeRuntimeData = field(default_factory=_FakeRuntimeData)

    def __post_init__(self) -> None:
        # A set-up 3.1 entry: the config flow stored the station id.
        self.data.setdefault("station_id", "c300x-0123456789ab")


async def _drain_tasks() -> None:
    await asyncio.sleep(0)
    await asyncio.sleep(0)


def test_agent_status_sensor_reports_ok_with_safe_context() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_write_count": 2,
                    "last_write_at": 1770000000,
                    "last_write_reason": "updated",
                    "last_write_class": "config",
                    "last_wake_reason": "api",
                    "loop_iterations": 10,
                    "poll_wakeups": 4,
                    "last_poll_timeout_ms": 5000,
                    "last_poll_count": 6,
                    "open_fd_count": 9,
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "recent_event_count": 4,
                    "recent_event_capacity": 16,
                    "display_bridge_registered": True,
                    "display_bridge_disabled": False,
                    "home_assistant_connected_this_run": True,
                    "home_assistant_last_seen_at": 1770000010,
                    "ui_event_revision": 7,
                    "flexisip_backup_available": True,
                    "flexisip_restart_marker": True,
                    "flexisip_backup_marker": False,
                    "flexisip_reference_state": "legacy_mqtt_patch",
                }
            )
        )
    )
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    assert entity.available is True
    assert entity.native_value == "ok"
    assert entity.extra_state_attributes == {
        "reason": "agent_ok",
        "agent_version": "0.2.0",
        "api_version": "1",
        "model": "C300X",
        "connection_state": "connected",
        "last_connection_stage": None,
        "last_connection_error": None,
        "last_reconnect_reason": None,
        "next_reconnect_delay_seconds": None,
        "reconnect_count": 0,
        "agent_restart_count": 0,
        "agent_started_at": None,
        "media_watchdog_trigger_count": 0,
    }


def test_agent_status_sensor_shows_when_the_agent_started() -> None:
    """A start time instead of the uptime: it stays the same for one agent run, so it is recorded."""

    entry = _FakeEntry()
    entry.runtime_data.diagnostics.agent_started_at = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    assert entity.extra_state_attributes["agent_started_at"] == "2026-12-01T08:00:00+00:00"
    assert "agent_uptime_seconds" not in entity.extra_state_attributes
    assert entity._unrecorded_attributes == frozenset()


def test_agent_status_sensor_writes_a_state_for_a_new_agent_start_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Event renewals of one agent run write nothing; a restart writes its new start."""

    entry = _FakeEntry()
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]
    writes: list[Any] = []
    monkeypatch.setattr(
        C300XEntity, "async_write_ha_state",
        lambda self: writes.append(self.extra_state_attributes["agent_started_at"]),
    )
    first = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    entry.runtime_data.diagnostics.agent_started_at = first

    for _ in range(3):
        entity._handle_connection_state_changed(entry.entry_id)
        entity._handle_agent_info_changed(entry.entry_id)
    assert writes == [first.isoformat()]

    entry.runtime_data.diagnostics.agent_started_at = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    entity._handle_connection_state_changed(entry.entry_id)
    entity._handle_connection_state_changed("other-entry")
    assert writes == [first.isoformat(), "2026-12-01T09:00:00+00:00"]


def test_agent_status_sensor_reports_media_watchdog_trigger_count() -> None:
    entry = _FakeEntry()
    entry.runtime_data.agent_cpu_watchdog = types.SimpleNamespace(trigger_count=3)
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    assert entity.extra_state_attributes["media_watchdog_trigger_count"] == 3


PANEL_DIGEST = "ab12" * 16


def test_agent_status_sensor_shows_the_panel_of_the_agent_build() -> None:
    """The panel has no version of its own: the agent's, with the digest it allows, shortened."""

    entry = _FakeEntry()
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]
    # An agent build without a panel, or an agent that does not tell: nothing about a panel.
    for agent in ({}, {"panel_sha256": None}, {"panel_sha256": "ab12"}):
        entry.runtime_data.agent_info = {"version": "4.0.0", "agent": agent}
        assert not any(key.startswith("panel_") for key in entity.extra_state_attributes)

    entry.runtime_data.agent_info = {"version": "4.0.0", "agent": {"panel_sha256": PANEL_DIGEST}}
    attributes = entity.extra_state_attributes
    assert (attributes["panel_version"], attributes["panel_sha256"]) == ("4.0.0", "ab12ab12ab12")
    # Before Home Assistant asked the agent what it holds, nothing is said about RAM.
    assert "panel_loaded" not in attributes
    binary = types.SimpleNamespace(held=None)
    entry.runtime_data.smart_home = types.SimpleNamespace(binary=binary)
    assert entity.extra_state_attributes["panel_loaded"] is False
    binary.held = "cd34" * 16
    assert entity.extra_state_attributes["panel_loaded"] is False
    binary.held = PANEL_DIGEST
    assert entity.extra_state_attributes["panel_loaded"] is True


def test_agent_status_sensor_follows_the_panel_in_ram(monkeypatch: pytest.MonkeyPatch) -> None:
    signals: list[str] = []
    monkeypatch.setattr(
        "custom_components.bticino_c300x.sensor.async_dispatcher_connect",
        lambda _hass, signal, _target: signals.append(signal) or (lambda: None),
    )

    async def _run() -> None:
        entity = C300XAgentStatusSensor(_FakeEntry())  # type: ignore[arg-type]
        entity.hass = _FakeHass()
        await entity.async_added_to_hass()

    asyncio.run(_run())
    assert {SIGNAL_AGENT_INFO_CHANGED, SIGNAL_PANEL_HELD_CHANGED} <= set(signals)


def test_media_readiness_sensor_reports_ready_when_required_checks_pass() -> None:
    connection = _FakeConnectionState()
    connection.event_subscription_last_success_at = "2026-06-19T20:00:00Z"
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
            connection_state=connection,
            capabilities={
                "doorbell_video": {"supported": True},
                "doorbell_call": {"supported": True},
                "home_call": {"supported": True},
            },
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
                "device_routing_applied": True,
                "media_user_label_applied": False,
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
    entry.runtime_data.event_state.smartphone_forwarding_mode = "homeassistant"

    entity = C300XMediaReadinessSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == "ready"
    assert entity.extra_state_attributes["recommended_action"] == "no_action_needed"
    assert entity.extra_state_attributes["media_user_ok"] is True
    assert entity.extra_state_attributes["forwarding_homeassistant"] is True
    assert entity.extra_state_attributes["forwarding_state"] == "homeassistant"
    assert "https_microphone_ok" not in entity.extra_state_attributes
    assert entity.extra_state_attributes["failed_checks"] == []


def test_media_readiness_fallback_ignores_display_label_status() -> None:
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
            capabilities={"doorbell_video": {"supported": True}},
            device_user_status={
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
                "device_routing_applied": True,
                "media_user_label_applied": False,
            },
        ),
    )

    readiness = media_readiness(entry)  # type: ignore[arg-type]

    assert readiness["media_user_ok"] is True


def test_media_readiness_warns_when_ring_forwarding_is_not_homeassistant() -> None:
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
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
    for forwarding_mode in ("enabled", "blocked"):
        entry.runtime_data.event_state.smartphone_forwarding_mode = forwarding_mode

        readiness = media_readiness(entry)  # type: ignore[arg-type]

        assert readiness["status"] == "warning"
        assert readiness["forwarding_homeassistant"] is False
        assert readiness["forwarding_state"] == forwarding_mode
        assert readiness["failed_checks"] == []
        assert "forwarding_homeassistant" in readiness["warnings"]
        assert (
            readiness["recommended_action"]
            == "ring_call_requires_homeassistant_forwarding"
        )


def test_media_readiness_accepts_the_media_user_without_a_device_sip_user() -> None:
    connection = _FakeConnectionState()
    connection.event_subscription_last_success_at = "2026-10-04T10:00:00Z"
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
            connection_state=connection,
            capabilities={"doorbell_video": {"supported": True}},
        ),
    )

    entry.runtime_data.self_test_status = normalize_self_test({
        "ok": True,
        "checks": {
            "homeassistant_user": {
                "ok": True,
                "reason": "homeassistant_user_ok",
                "device_user_present": False,
                "homeassistant_user_present": True,
                "media_identity_available": True,
                "routes_consistent": True,
            },
            "device_routing": {"ok": True},
        },
    })
    readiness = media_readiness(entry)  # type: ignore[arg-type]
    assert readiness["status"] == "ready"
    assert readiness["media_user_ok"] is True
    assert readiness["warnings"] == []


def test_media_readiness_reports_unprovisioned_forwarding_state() -> None:
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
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
    entry.runtime_data.event_state.smartphone_forwarding_mode = "unprovisioned"

    readiness = media_readiness(entry)  # type: ignore[arg-type]

    assert readiness["status"] == "warning"
    assert readiness["forwarding_state"] == "unprovisioned"
    assert readiness["forwarding_homeassistant"] is False
    assert readiness["failed_checks"] == []
    assert "forwarding_unprovisioned" in readiness["warnings"]
    assert (
        readiness["recommended_action"]
        == "ring_call_requires_forwarding_provisioning"
    )


def test_media_readiness_sensor_refreshes_on_forwarding_event() -> None:
    entry = _FakeEntry()
    entity = C300XMediaReadinessSensor(entry)  # type: ignore[arg-type]
    entity.wrote_state = False

    entity._handle_agent_event(
        types.SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "smartphone_forwarding_changed",
            }
        )
    )

    assert entity.wrote_state is True


def test_media_readiness_sensor_skips_unchanged_state_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _FakeEntry()
    entity = C300XMediaReadinessSensor(entry)  # type: ignore[arg-type]
    writes: list[str] = []
    calls = []

    def readiness(entry):
        calls.append(entry)
        return media_readiness(entry)

    monkeypatch.setattr("custom_components.bticino_c300x.sensor.media_readiness", readiness)
    monkeypatch.setattr(C300XEntity, "async_write_ha_state", lambda self: writes.append("write"))

    entity._handle_readiness_changed(entry.entry_id)
    entity._handle_readiness_changed(entry.entry_id)
    entry.runtime_data.connection_state.available = False
    entity._handle_readiness_changed(entry.entry_id)

    assert writes == ["write", "write"]
    assert len(calls) == 3


@pytest.mark.parametrize("sensor", [C300XAgentStatusSensor, C300XMediaReadinessSensor])
def test_a_connection_renewal_alone_writes_no_diagnostic_state(monkeypatch: pytest.MonkeyPatch, sensor) -> None:
    """The connection signal comes with every event renewal; only a changed state is written."""

    entry = _FakeEntry()
    entity = sensor(entry)
    writes: list[str] = []
    monkeypatch.setattr(C300XEntity, "async_write_ha_state", lambda self: writes.append("write"))

    for _ in range(3):
        entity._handle_connection_state_changed(entry.entry_id)
    assert writes == ["write"]

    entry.runtime_data.connection_state.available = False
    entity._handle_connection_state_changed(entry.entry_id)
    entity._handle_connection_state_changed("other-entry")
    assert writes == ["write", "write"]


def test_a_write_by_another_path_counts_as_the_last_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """After a refresh wrote a newer state, a renewal back to the first one is written again."""

    entry = _FakeEntry()
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]
    writes: list[str] = []
    monkeypatch.setattr(C300XEntity, "async_write_ha_state", lambda self: writes.append(self.native_value))

    entity._handle_connection_state_changed(entry.entry_id)
    entry.runtime_data.connection_state.available = False
    entity._handle_agent_info_changed(entry.entry_id)
    entry.runtime_data.connection_state.available = True
    entity._handle_connection_state_changed(entry.entry_id)
    assert len(writes) == 3 and writes[0] == writes[2] != writes[1]


def test_media_readiness_sensor_ignores_unrelated_agent_events() -> None:
    entry = _FakeEntry()
    entity = C300XMediaReadinessSensor(entry)  # type: ignore[arg-type]
    entity.wrote_state = False

    entity._handle_agent_event(
        types.SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "doorbell_pressed",
            }
        )
    )
    entity._handle_agent_event(
        types.SimpleNamespace(
            data={
                "entry_id": "other",
                "event_type": "smartphone_forwarding_changed",
            }
        )
    )

    assert entity.wrote_state is False


def test_media_readiness_sensor_subscribes_to_readiness_sources() -> None:
    async def _run() -> None:
        hass = _FakeHass()
        entry = _FakeEntry()
        entity = C300XMediaReadinessSensor(entry)  # type: ignore[arg-type]
        entity.hass = hass
        entity.wrote_state = False

        await entity.async_added_to_hass()
        entity._handle_readiness_changed()

        assert entity.wrote_state is True

        entity.wrote_state = False
        entity._handle_readiness_changed("other")
        assert entity.wrote_state is False

    asyncio.run(_run())


def test_media_readiness_sensor_refreshes_on_deferred_startup_sync_signal(
    monkeypatch: Any,
) -> None:
    import custom_components.bticino_c300x.sensor as sensor_module

    async def _run() -> None:
        callbacks: dict[str, Any] = {}

        def _connect(_hass: Any, signal: str, callback: Any) -> Any:
            callbacks[signal] = callback
            return lambda: None

        monkeypatch.setattr(sensor_module, "async_dispatcher_connect", _connect)
        connection = _FakeConnectionState()
        connection.event_subscription_last_success_at = "2026-07-10T10:00:00Z"
        entry = _FakeEntry(
            options={"video_enabled": True},
            runtime_data=_FakeRuntimeData(
                connection_state=connection,
                capabilities={
                    "doorbell_video": {"supported": True},
                    "doorbell_call": {"supported": True},
                    "home_call": {"supported": True},
                },
            ),
        )
        entry.runtime_data.event_state.smartphone_forwarding_mode = "homeassistant"
        entity = C300XMediaReadinessSensor(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()
        writes: list[str] = []
        entity.async_write_ha_state = lambda: writes.append(entity.native_value)  # type: ignore[method-assign]

        await entity.async_added_to_hass()
        assert SIGNAL_SYSTEM_METRICS_CHANGED not in callbacks
        assert "bticino_c300x_agent_diagnostics_changed" not in callbacks
        entity._handle_readiness_changed(entry.entry_id)
        assert writes == ["warning"]

        entry.runtime_data.device_user_status = {
            "homeassistant_user_present": True,
            "media_identity_available": True,
            "routes_consistent": True,
            "device_routing_applied": True,
        }
        entry.runtime_data.self_test_status = {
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
        }
        callbacks[SIGNAL_CONNECTION_STATE_CHANGED](entry.entry_id)

        assert writes == ["warning", "ready"]

    asyncio.run(_run())


def test_media_readiness_treats_optional_ipv6_self_test_as_warning() -> None:
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
            capabilities={
                "doorbell_video": {"supported": True},
                "doorbell_call": {"supported": True},
            },
            self_test_status={
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": {
                        "ok": False,
                        "reason": "media_ports_open_ipv6_optional_missing",
                    },
                    "rtsp": {"ok": True},
                    "talkback_rtp": {
                        "ok": False,
                        "reason": "talkback_rtp_firewall_missing",
                    },
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": True},
                },
            },
        ),
    )
    entry.runtime_data.event_state.smartphone_forwarding_mode = "homeassistant"

    readiness = media_readiness(entry)  # type: ignore[arg-type]

    assert readiness["status"] == "warning"
    assert readiness["failed_checks"] == []
    assert "firewall:optional_ipv6" in readiness["warnings"]
    assert "talkback_rtp:optional_ipv6" in readiness["warnings"]


@pytest.mark.parametrize(
    ("firewall", "talkback"),
    [
        (
            {"ok": None, "reason": "ipv4_media_ports_unknown"},
            {"ok": None, "reason": "talkback_rtp_firewall_unknown"},
        ),
        (
            {"ok": True, "reason": "media_ports_open"},
            {"ok": None, "reason": "talkback_rtp_firewall_unknown"},
        ),
    ],
)
def test_unknown_firewall_is_diagnostic_not_a_media_failure(
    firewall: dict[str, Any], talkback: dict[str, Any]
) -> None:
    connection = _FakeConnectionState()
    connection.event_subscription_last_success_at = "2026-07-10T10:00:00Z"
    entry = _FakeEntry(
        options={"video_enabled": True},
        runtime_data=_FakeRuntimeData(
            connection_state=connection,
            capabilities={
                "doorbell_video": {"supported": True},
                "doorbell_call": {"supported": True},
            },
            self_test_status={
                "ok": False,
                "checks": {
                    "capabilities": {"ok": True},
                    "firewall": firewall,
                    "rtsp": {"ok": True},
                    "talkback_rtp": talkback,
                    "homeassistant_user": {"ok": True},
                    "device_routing": {"ok": True},
                    "startup": {"ok": True},
                },
            },
        ),
    )
    entry.runtime_data.event_state.smartphone_forwarding_mode = "homeassistant"

    readiness = media_readiness(entry)  # type: ignore[arg-type]

    assert readiness["status"] == "ready"
    assert readiness["firewall_ok"] is firewall["ok"]
    assert readiness["failed_checks"] == []
    assert readiness["warnings"] == []
    assert readiness["talkback_rtp_ok"] is None
    assert readiness["recommended_action"] == "no_action_needed"

    checks = entry.runtime_data.self_test_status["checks"]
    checks["firewall"] = {
        "ok": False, "api_tcp_ok": True, "rtsp_tcp_ok": False, "talkback_udp_ok": True,
        "api_port": 8091, "rtsp_port": 6554, "talkback_rtp_port": 40004,
    }
    checks["talkback_rtp"] = {"ok": True}
    blocked = media_readiness(entry)  # type: ignore[arg-type]
    assert blocked["status"] == "blocked"
    assert blocked["firewall_blocked_ports"] == ["TCP 6554"]
    assert blocked["talkback_rtp_ok"] is True


def test_agent_report_preserves_detailed_context() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_write_count": 2,
                    "last_write_at": 1770000000,
                    "last_write_reason": "updated",
                    "last_write_class": "config",
                    "last_wake_reason": "api",
                    "loop_iterations": 10,
                    "poll_wakeups": 4,
                    "last_poll_timeout_ms": 5000,
                    "last_poll_count": 6,
                    "open_fd_count": 9,
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "recent_event_count": 4,
                    "recent_event_capacity": 16,
                    "display_bridge_registered": True,
                    "display_bridge_disabled": False,
                    "home_assistant_connected_this_run": True,
                    "home_assistant_last_seen_at": 1770000010,
                    "ui_event_revision": 7,
                    "video_running": False,
                    "video_rtsp_server_running": True,
                    "video_media_starting": True,
                    "video_call_active": True,
                    "video_clients": 1,
                    "video_bridge_running": True,
                    "video_bridge_media_active": True,
                    "video_bridge_stop_in_progress": False,
                    "video_bridge_open_fds": 2,
                    "video_bridge_active_threads": 1,
                    "ring_receiver_running": True,
                    "ring_registered": True,
                    "ring_call_active": False,
                    "ring_media_active": False,
                    "home_call_running": False,
                    "home_call_active": False,
                    "flexisip_backup_available": True,
                    "flexisip_restart_marker": True,
                    "flexisip_backup_marker": False,
                    "flexisip_reference_state": "legacy_mqtt_patch",
                }
            )
        )
    )
    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report == {
        "status": "doorbell_call_active",
        "patches_held": None,
        "agent_started_after_boot_seconds": None,
        "video_media_owner": None,
        "video_last_block_reason": None,
        "video_external_media_active": None,
        "video_external_owner": None,
        "status_reason": "native_doorbell_call_active",
        "recommended_action": "use_doorstation_card_stop_when_finished",
        "agent_diagnostics_change_reason": None,
        "agent_diagnostics_updated_by": None,
        "agent_write_count": 2,
        "last_write_at": 1770000000,
        "last_write_reason": "updated",
        "last_write_class": "config",
        "qml_patch_last_action": None,
        "media_watchdog_trigger_count": 0,
        "media_watchdog_last_reason": None,
        "media_watchdog_last_percent": None,
        "last_wake_reason": "api",
        "loop_iterations": 10,
        "poll_wakeups": 4,
        "poll_wakeups_per_loop": 0.4,
        "last_poll_timeout_ms": 5000,
        "last_poll_count": 6,
        "accepted_clients": None,
        "open_fd_count": 9,
        "agent_init_script_present": True,
        "agent_init_link_ok": True,
        "subscription_count": 1,
        "recent_event_count": 4,
        "recent_event_capacity": 16,
        "display_bridge_registered": True,
        "display_bridge_disabled": False,
        "home_assistant_connected_this_run": True,
        "home_assistant_last_seen_at": 1770000010,
        "ui_event_revision": 7,
        "ui_event_waiters": None,
        "ui_event_waiter_capacity": None,
        "ui_event_waiter_overflows": None,
        "video_running": False,
        "video_rtsp_server_running": True,
        "video_media_starting": True,
        "video_call_active": True,
        "video_clients": 1,
        "video_bridge_running": True,
        "video_bridge_media_active": True,
        "video_bridge_stop_in_progress": False,
        "video_bridge_open_fds": 2,
        "video_bridge_active_threads": 1,
        "ring_receiver_running": True,
        "ring_registered": True,
        "ring_call_active": False,
        "ring_media_active": False,
        "home_call_running": False,
        "home_call_active": False,
        "flexisip_backup_available": True,
        "flexisip_restart_marker": True,
        "flexisip_backup_marker": False,
        "flexisip_reference_state": "legacy_mqtt_patch",
    }


def test_agent_report_reports_idle_despite_historical_writes() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_write_count": 2,
                    "last_write_at": 1770000000,
                    "last_write_reason": "updated",
                    "last_write_class": "config",
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "video_clients": 0,
                    "video_bridge_open_fds": 0,
                    "video_bridge_active_threads": 0,
                }
            )
        )
    )
    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "idle"
    assert report["status_reason"] == "native_agent_idle"
    assert report["recommended_action"] == "no_action_needed"
    assert report["agent_write_count"] == 2


def test_agent_report_reports_installation_and_subscription_issues() -> None:
    repair_entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": False,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                }
            )
        )
    )
    repair_report = agent_write_diagnostics(repair_entry)  # type: ignore[arg-type]

    assert repair_report["status"] == "repair_required"
    assert repair_report["status_reason"] == (
        "agent_installation_needs_repair"
    )
    assert repair_report["recommended_action"] == (
        "run_device_agent_repair_or_update"
    )

    subscription_entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 0,
                    "home_assistant_connected_this_run": True,
                }
            )
        )
    )
    subscription_report = agent_write_diagnostics(subscription_entry)  # type: ignore[arg-type]

    assert subscription_report["status"] == "subscription_missing"
    assert subscription_report["status_reason"] == (
        "ha_event_subscription_missing"
    )
    assert subscription_report["recommended_action"] == (
        "reload_integration_after_agent_is_online"
    )


def test_agent_report_reports_connection_and_watchdog_state() -> None:
    offline_entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            connection_state=_FakeConnectionState(available=False),
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                }
            ),
        )
    )
    offline_report = agent_write_diagnostics(offline_entry)  # type: ignore[arg-type]

    assert offline_report["status"] == "agent_offline"
    assert offline_report["status_reason"] == (
        "agent_connection_unavailable"
    )
    assert offline_report["recommended_action"] == (
        "check_agent_reachability_and_token"
    )

    watchdog_entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                }
            )
        )
    )
    watchdog_entry.runtime_data.agent_cpu_watchdog = types.SimpleNamespace(
        tripped=True,
        trigger_count=2,
        last_reason="agent_cpu_high_95.0_percent_300s",
        last_percent=1.0,
        last_trigger_percent=95.0,
    )
    watchdog_report = agent_write_diagnostics(watchdog_entry)  # type: ignore[arg-type]

    assert watchdog_report["status"] == "media_watchdog_tripped"
    assert watchdog_report["status_reason"] == (
        "sustained_high_cpu_media_watchdog"
    )
    assert watchdog_report["recommended_action"] == (
        "stop_live_media_reload_display_gui_and_check_device_load"
    )

    ui_event_entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "ui_event_waiters": 4,
                    "ui_event_waiter_capacity": 4,
                    "ui_event_waiter_overflows": 1,
                }
            )
        )
    )
    ui_event_report = agent_write_diagnostics(ui_event_entry)  # type: ignore[arg-type]

    assert ui_event_report["status"] == "display_event_watchdog"
    assert ui_event_report["status_reason"] == (
        "display_ui_event_watchdog_triggered"
    )
    assert ui_event_report["recommended_action"] == (
        "reload_c300x_display_gui_then_refresh_diagnostics"
    )
    assert watchdog_report["media_watchdog_trigger_count"] == 2
    assert watchdog_report["media_watchdog_last_percent"] == 95.0

    historical_ui_event_entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "ui_event_waiters": 0,
                    "ui_event_waiter_capacity": 4,
                    "ui_event_waiter_overflows": 1,
                }
            )
        )
    )
    historical_ui_event_report = agent_write_diagnostics(  # type: ignore[arg-type]
        historical_ui_event_entry
    )

    assert historical_ui_event_report["status"] == "idle"


def _diagnostics_entry_with_stale_call(**runtime_kwargs: Any) -> _FakeEntry:
    return _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                **runtime_kwargs,
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "video_call_active": True,
                    "video_bridge_media_active": True,
                    "video_clients": 1,
                },
            )
        )
    )


def test_agent_report_clears_finished_call_from_live_media_facts() -> None:
    """A finished call must not latch: the snapshot is only refetched rarely."""

    entry = _diagnostics_entry_with_stale_call(
        agent_media_facts={
            "video_media_starting": False,
            "video_call_active": False,
            "video_bridge_media_active": False,
            "video_bridge_stop_in_progress": False,
            "video_external_media_active": False,
            "ring_call_active": False,
            "ring_media_active": False,
            "home_call_running": False,
            "home_call_active": False,
            "video_clients": 0,
            "video_media_owner": "idle",
        },
    )

    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "idle"
    assert report["video_call_active"] is False
    assert report["video_clients"] == 0


def test_agent_report_reports_call_started_after_stale_idle_snapshot() -> (
    None
):
    """The reverse latch: a call started after the last snapshot must show up."""

    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "video_call_active": False,
                    "video_clients": 0,
                },
                agent_media_facts={
                    "video_media_starting": False,
                    "video_call_active": True,
                    "video_bridge_media_active": True,
                    "video_bridge_stop_in_progress": False,
                    "video_external_media_active": False,
                    "ring_call_active": False,
                    "ring_media_active": False,
                    "home_call_running": False,
                    "home_call_active": False,
                    "video_clients": 1,
                    "video_media_owner": "agent",
                },
            )
        )
    )

    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "doorbell_call_active"


def test_agent_report_keeps_snapshot_without_live_media_facts() -> None:
    """Without a camera feeding facts the snapshot stays the only source."""

    report = agent_write_diagnostics(  # type: ignore[arg-type]
        _diagnostics_entry_with_stale_call()
    )

    assert report["status"] == "doorbell_call_active"


def test_agent_report_reports_all_operator_statuses() -> None:
    base = {
        "agent_init_script_present": True,
        "agent_init_link_ok": True,
        "subscription_count": 1,
        "home_assistant_connected_this_run": True,
    }
    cases = [
        ({}, "unknown", "diagnostics_not_loaded", "refresh_agent_diagnostics"),
        (
            {**base, "video_external_media_active": True},
            "external_media_active",
            "device_reports_external_media_owner",
            "close_external_media_client_or_wait_until_idle",
        ),
        (
            {**base, "video_bridge_stop_in_progress": True},
            "media_stopping",
            "native_bridge_stop_in_progress",
            "wait_for_native_media_stop_to_finish",
        ),
        (
            {**base, "home_call_active": True},
            "home_call_active",
            "native_home_call_audio_active",
            "hang_up_home_call_when_finished",
        ),
        (
            {**base, "home_call_running": True},
            "home_call_starting",
            "native_home_call_starting",
            "wait_for_home_call_or_hang_up",
        ),
        (
            {**base, "ring_media_active": True},
            "ring_media_active",
            "native_ring_media_active",
            "answer_or_hang_up_ring_call",
        ),
        (
            {**base, "ring_call_active": True},
            "ring_call_active",
            "native_ring_call_active",
            "answer_or_hang_up_ring_call",
        ),
        (
            {**base, "video_media_starting": True},
            "media_starting",
            "native_media_starting",
            "wait_for_media_start_or_stop_doorbell_video",
        ),
        (
            {**base, "video_bridge_media_active": True},
            "doorbell_media_active",
            "native_doorbell_media_active",
            "use_doorstation_card_stop_when_finished",
        ),
        (
            {**base, "video_clients": 1},
            "rtsp_busy",
            "native_rtsp_client_connected",
            "close_other_viewers_or_capture_before_retrying",
        ),
    ]

    for diagnostics, status, reason, action in cases:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                diagnostics=C300XRuntimeDiagnostics(agent_diagnostics=diagnostics)
            )
        )
        report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

        assert report["status"] == status
        assert report["status_reason"] == reason
        assert report["recommended_action"] == action


def test_agent_report_reports_reconnecting_operator_status() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            connection_state=_FakeConnectionState(
                available=True,
                connection_state="reconnecting",
            ),
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                }
            ),
        )
    )
    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "agent_reconnecting"
    assert report["status_reason"] == (
        "agent_connection_reconnecting"
    )
    assert report["recommended_action"] == (
        "wait_for_reconnect_or_check_network"
    )


def test_agent_status_sensor_reports_connection_errors() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            connection_state=_FakeConnectionState(
                available=False,
                connection_state="disconnected",
                reconnect_count=3,
                last_connection_stage="agent_api",
                last_reconnect_reason="ClientConnectorError",
                last_connection_error="ClientConnectorError: connection refused",
                next_reconnect_delay_seconds=300,
            )
        )
    )
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    assert entity.available is True
    assert entity.native_value == "error"
    assert entity.extra_state_attributes["reason"] == "agent_disconnected"
    assert entity.extra_state_attributes["last_connection_stage"] == "agent_api"
    assert entity.extra_state_attributes["last_connection_error"] == (
        "ClientConnectorError: connection refused"
    )
    assert entity.extra_state_attributes["next_reconnect_delay_seconds"] == 300


def test_agent_status_sensor_reports_event_subscription_errors() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            connection_state=_FakeConnectionState(
                available=True,
                connection_state="reconnecting",
                last_connection_stage="event_subscription",
                last_reconnect_reason="event_subscription_registration",
                last_connection_error="device agent returned HTTP 404",
                next_reconnect_delay_seconds=30,
            )
        )
    )
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == "warning"
    assert entity.extra_state_attributes["reason"] == "agent_reconnecting"
    assert entity.extra_state_attributes["last_connection_stage"] == (
        "event_subscription"
    )
    assert entity.extra_state_attributes["last_reconnect_reason"] == (
        "event_subscription_registration"
    )


def test_agent_status_sensor_warns_for_pending_update() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            agent_update_state=types.SimpleNamespace(
                update_required=True,
                state="update_available",
                reason="bundle_hash_mismatch",
                installed_version="0.2.0",
                available_version="0.3.1",
            )
        )
    )
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == "warning"
    assert entity.extra_state_attributes["reason"] == "agent_update_required"
    assert entity.extra_state_attributes["agent_update_state"] == "update_available"
    assert entity.extra_state_attributes["agent_update_reason"] == "bundle_hash_mismatch"


def test_agent_status_sensor_updates_on_agent_info_signal() -> None:
    entry = _FakeEntry()
    entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]

    entity._handle_agent_info_changed("entry-1")

    assert entity.wrote_state is True


def test_agent_status_sensor_does_not_adopt_a_setup_answer_of_its_own() -> None:
    """The setup answer reaches the entry in one way (agent_setup), never half of it here.

    An update request only writes the state the sensor holds.
    """

    assert not hasattr(C300XAgentStatusSensor, "async_update")
    assert not hasattr(C300XAgentStatusSensor, "update")


def test_agent_status_sensor_subscribes_to_status_sources() -> None:
    async def _run() -> None:
        entry = _FakeEntry()
        entity = C300XAgentStatusSensor(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()
        entity.wrote_state = False

        await entity.async_added_to_hass()
        entity._handle_connection_state_changed(entry.entry_id)

        assert entity.wrote_state is True

    asyncio.run(_run())


def test_agent_report_refreshes_safe_write_diagnostics() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={"diagnostics": {"supported": True, "writes": True}},
            )
        )
        await agent_diagnostics.async_refresh_agent_diagnostics(_FakeHass(), entry)
        attrs = agent_write_diagnostics(entry)
        assert entry.runtime_data.api.diagnostics_calls == 1
        assert attrs["status"] == "idle"
        assert attrs["agent_write_count"] == 2
        assert attrs["last_write_reason"] == "updated"
        assert attrs["agent_diagnostics_change_reason"] == "api_refresh"
        assert entry.runtime_data.diagnostics.agent_diagnostics_updated_at is not None
        assert attrs["agent_diagnostics_updated_by"] == "api_refresh"
        assert attrs["qml_patch_last_action"] == "apply"
        assert attrs["accepted_clients"] == 3
        assert attrs["video_running"] is False
        assert attrs["video_bridge_active_threads"] == 1

    asyncio.run(_run())


def test_agent_report_reports_idle_for_ready_rtsp_bridge() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "video_bridge_running": True,
                    "video_bridge_media_active": False,
                    "video_bridge_stop_in_progress": False,
                    "video_bridge_open_fds": 2,
                    "video_bridge_active_threads": 2,
                    "video_clients": 0,
                    "video_running": False,
                    "home_call_running": False,
                    "home_call_active": False,
                    "ring_call_active": False,
                    "ring_media_active": False,
                }
            )
        )
    )
    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "idle"
    assert report["recommended_action"] == "no_action_needed"


def test_agent_report_reports_resources_when_bridge_stopped_with_fds() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "video_bridge_running": False,
                    "video_bridge_media_active": False,
                    "video_bridge_stop_in_progress": False,
                    "video_bridge_open_fds": 1,
                    "video_bridge_active_threads": 1,
                    "video_clients": 0,
                }
            )
        )
    )
    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "media_resources_open"


def test_agent_write_diagnostics_refresh_updates_the_download_once() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={"diagnostics": {"supported": True, "writes": True}},
            )
        )
        result = await agent_diagnostics.async_refresh_agent_diagnostics(  # type: ignore[arg-type]
            _FakeHass(), entry,  # type: ignore[arg-type]
        )

        assert result is not None
        assert entry.runtime_data.api.diagnostics_calls == 1
        assert (
            entry.runtime_data.diagnostics.agent_diagnostics["agent_write_count"] == 2
        )
        assert agent_write_diagnostics(entry) is not None  # type: ignore[arg-type]

    asyncio.run(_run())


def test_system_metric_sensor_registry_defaults() -> None:
    for sensor_class in (C300XDeviceCpuSensor, C300XDeviceTemperatureSensor):
        assert sensor_class(_FakeEntry()).entity_registry_enabled_default is True
    for sensor_class in (
        C300XFlashWritesSensor,
        C300XDeviceMemorySensor,
        C300XTextMemosSensor,
        C300XVoiceMemosSensor,
    ):
        assert sensor_class(_FakeEntry()).entity_registry_enabled_default is False


def test_non_connection_sensor_goes_unavailable_when_agent_disconnected() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            connection_state=_FakeConnectionState(
                available=False,
                connection_state="disconnected",
            )
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]

    assert entity.available is False


def test_sensor_setup_creates_all_capability_backed_sensors() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={
                    "doorbell_video": {"supported": True},
                    "system_metrics": {
                        "supported": True,
                        "cpu": True,
                        "temperature": True,
                        "load": True,
                        "memory": True,
                        "flash_writes": True,
                        "boot_time": True,
                    },
                    "diagnostics": {"supported": True},
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True},
                    },
                    "memos": {"supported": True, "text": True, "voice": True},
                }
            )
        )
        entities: list[Any] = []

        await async_setup_sensor_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]

        assert any(isinstance(entity, C300XAgentStatusSensor) for entity in entities)
        assert any(isinstance(entity, C300XMediaReadinessSensor) for entity in entities)
        # The call state is per outdoor unit now (tests/test_outdoor_unit_entities.py).
        assert not any("doorbell_state" in str(entity.unique_id) for entity in entities)
        assert any(isinstance(entity, C300XDeviceCpuSensor) for entity in entities)
        assert any(isinstance(entity, C300XDeviceTemperatureSensor) for entity in entities)
        # The load is an attribute of the CPU sensor, not a sensor of its own.
        assert not any(str(entity.unique_id).endswith("_device_load") for entity in entities)
        assert any(isinstance(entity, C300XDeviceMemorySensor) for entity in entities)
        assert any(isinstance(entity, C300XFlashWritesSensor) for entity in entities)
        assert any(isinstance(entity, C300XStationStartedSensor) for entity in entities)
        assert not any(str(entity.unique_id).endswith("_agent_diagnostics") for entity in entities)
        assert any(isinstance(entity, C300XVoicemailMessagesSensor) for entity in entities)
        assert any(isinstance(entity, C300XTextMemosSensor) for entity in entities)
        assert any(isinstance(entity, C300XVoiceMemosSensor) for entity in entities)
        assert entry.runtime_data.api.answering_machine_messages_calls == 1
        assert entry.runtime_data.api.memos_calls == 1

    asyncio.run(_run())


def test_system_metric_sensor_recovers_when_metrics_missing() -> None:
    async def _run() -> None:
        entry = _FakeEntry()
        entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()

        entity._schedule_recovery_refresh_if_needed()
        await _drain_tasks()

        assert entry.runtime_data.api.metrics_calls == 1
        assert entity.native_value == 3.5
        assert entity.available is True

    asyncio.run(_run())


def test_system_metric_sensor_skips_refresh_when_metrics_cached() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics_updated_at=datetime.now(UTC),
            system_metrics={
                "cpu_usage_percent": 8.0,
                "load_1m": 0.77,
                "load_5m": 0.66,
                "load_15m": 0.55,
                "load_1m_percent": 77.0,
                "load_5m_percent": 66.0,
                "load_15m_percent": 55.0,
                "memory_total_kb": 262144,
                "memory_available_kb": 196608,
                "memory_used_kb": 65536,
                "memory_usage_percent": 25.0,
                "cpu_count": 1,
                "temperature_c": 41.0,
                "temperature_source": "sysfs",
                "raw": {},
            }
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]
    entity.hass = _FakeHass()

    entity._schedule_recovery_refresh_if_needed()

    assert entry.runtime_data.api.metrics_calls == 0
    assert entity.native_value == 8.0


def test_system_metric_sensor_uses_pushed_metrics_without_api_call() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics_updated_at=datetime.now(UTC),
            system_metrics={
                "cpu_usage_percent": 3.0,
                "load_1m": 0.12,
                "load_5m": 0.0,
                "load_15m": 0.0,
                "load_1m_percent": 12.0,
                "load_5m_percent": 0.0,
                "load_15m_percent": 0.0,
                "memory_total_kb": 262144,
                "memory_available_kb": 196608,
                "memory_used_kb": 65536,
                "memory_usage_percent": 25.0,
                "cpu_count": 1,
                "temperature_c": 41.0,
                "temperature_source": "sysfs",
                "raw": {},
            }
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]
    entity._attr_available = False

    entity._handle_system_metrics_changed("entry-1")

    assert entry.runtime_data.api.metrics_calls == 0
    assert entity.native_value == 3.0
    assert entity.available is True
    assert entity.wrote_state is True


def test_system_metric_sensor_skips_unchanged_state_writes() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics={
                "cpu_usage_percent": 12.0,
                "load_1m": 0.12,
                "load_5m": 0.0,
                "load_15m": 0.0,
                "load_1m_percent": 12.0,
                "load_5m_percent": 0.0,
                "load_15m_percent": 0.0,
                "cpu_count": 1,
                "raw": {},
            }
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]
    writes: list[str] = []
    entity.async_write_ha_state = lambda: writes.append("write")  # type: ignore[method-assign]

    entity._handle_system_metrics_changed("entry-1")
    entity._handle_system_metrics_changed("entry-1")
    entry.runtime_data.system_metrics["cpu_usage_percent"] = 13.0
    entity._handle_system_metrics_changed("entry-1")

    assert entry.runtime_data.api.metrics_calls == 0
    assert writes == ["write", "write"]


def test_cpu_metric_sensor_uses_pushed_cpu_percent() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics={
                "cpu_count": 2,
                "cpu_usage_percent": 3.5,
                "raw": {},
            }
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 3.5
    assert entity.extra_state_attributes == {
        "cpu_count": 2,
        "load_1m_percent": None,
        "load_5m_percent": None,
        "load_15m_percent": None,
        "load_average_1m": None,
        "load_average_5m": None,
        "load_average_15m": None,
    }


def test_memory_metric_sensor_uses_pushed_memory_percent() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics={
                "memory_total_kb": 262144,
                "memory_available_kb": 196608,
                "memory_used_kb": 65536,
                "memory_usage_percent": 25.0,
                "raw": {},
            }
        )
    )
    entity = C300XDeviceMemorySensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 25.0
    assert entity.extra_state_attributes == {
        "memory_total_kb": 262144,
        "memory_available_kb": 196608,
        "memory_used_kb": 65536,
    }


def test_system_metric_sensor_does_not_refresh_while_reconnecting() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            connection_state=_FakeConnectionState(
                available=True,
                connection_state="reconnecting",
            )
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]
    entity.hass = _FakeHass()
    entity._attr_available = False
    entity.async_write_ha_state = lambda: None  # type: ignore[method-assign]

    entity._handle_c300x_connection_state_changed("entry-1")

    assert entry.runtime_data.api.metrics_calls == 0


def test_system_metric_sensor_recovers_when_cached_metric_is_unknown() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                system_metrics={
                    "cpu_usage_percent": None,
                    "load_1m": None,
                    "load_5m": 0.0,
                    "load_15m": 0.0,
                    "temperature_c": None,
                    "temperature_source": None,
                    "raw": {},
                }
            )
        )
        entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()
        entity.async_write_ha_state = lambda: None  # type: ignore[method-assign]

        entity._handle_c300x_connection_state_changed("entry-1")
        await _drain_tasks()

        assert entry.runtime_data.api.metrics_calls == 1
        assert entity.native_value == 3.5

    asyncio.run(_run())


def test_system_metrics_refresh_coalesces_concurrent_sensor_requests() -> None:
    async def _run() -> None:
        api = _FakeApi()
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        first_call_started = asyncio.Event()
        release_first_call = asyncio.Event()

        async def _slow_system_metrics() -> dict[str, Any]:
            api.metrics_calls += 1
            first_call_started.set()
            await release_first_call.wait()
            return {
                "cpu_count": 2,
                "cpu_usage_percent": 3.5,
                "load_1m": 0.11,
                "load_5m": 0.22,
                "load_15m": 0.33,
                "load_1m_percent": 5.5,
                "load_5m_percent": 11.0,
                "load_15m_percent": 16.5,
                "memory_total_kb": 262144,
                "memory_available_kb": 196608,
                "memory_used_kb": 65536,
                "memory_usage_percent": 25.0,
                "temperature_c": 40.0,
                "temperature_source": "sysfs",
                "instance_id": "f" * 32,
                "sample_sequence": 1,
                "sample_age_ms": 0,
                "sample_interval_ms": 30000,
                "sample_interval_seconds": 30,
                "heartbeat_seconds": 600,
                "raw": {},
            }

        api.async_system_metrics = _slow_system_metrics  # type: ignore[method-assign]
        tasks = [
            asyncio.create_task(
                _async_system_metrics(entry)
            ),
            asyncio.create_task(
                _async_system_metrics(entry)
            ),
            asyncio.create_task(
                _async_system_metrics(entry)
            ),
            asyncio.create_task(
                _async_system_metrics(entry)
            ),
        ]

        await first_call_started.wait()
        await asyncio.sleep(0)
        assert api.metrics_calls == 1

        release_first_call.set()
        results = await asyncio.gather(*tasks)

        assert api.metrics_calls == 1
        assert all(result is entry.runtime_data.system_metrics for result in results)

    asyncio.run(_run())


def test_system_metric_sensor_goes_unavailable_on_api_error() -> None:
    async def _run() -> None:
        api = _FakeApi()
        api.system_metrics_error = C300XAgentApiError("offline")
        entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
        entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]

        await entity.async_update()

        assert api.metrics_calls == 1
        assert entity.available is False

    asyncio.run(_run())


def test_cpu_sensor_shows_the_load_without_recording_it() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics={
                "cpu_usage_percent": 7.0,
                "load_1m": 0.5,
                "load_5m": 0.25,
                "load_15m": 0.125,
                "load_1m_percent": 25.0,
                "load_5m_percent": 12.5,
                "load_15m_percent": 6.2,
                "cpu_count": 2,
            }
        )
    )
    entity = C300XDeviceCpuSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 7.0
    assert entity.extra_state_attributes == {
        "cpu_count": 2,
        "load_1m_percent": 25.0,
        "load_5m_percent": 12.5,
        "load_15m_percent": 6.2,
        "load_average_1m": 0.5,
        "load_average_5m": 0.25,
        "load_average_15m": 0.125,
    }
    # They change with every sample: the history keeps only the CPU count.
    assert entity._unrecorded_attributes >= {
        "load_1m_percent", "load_5m_percent", "load_15m_percent",
        "load_average_1m", "load_average_5m", "load_average_15m",
    }
    assert "cpu_count" not in entity._unrecorded_attributes


def test_temperature_metric_sensor_exposes_source() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics={
                "temperature_c": 42.5,
                "temperature_source": "thermal_zone0",
            }
        )
    )
    entity = C300XDeviceTemperatureSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 42.5
    assert entity.extra_state_attributes == {"source": "thermal_zone0"}


def test_flash_writes_sensor_counts_from_the_station_start() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            system_metrics={
                "flash_written_bytes": 33592320,
                "flash_written_since_agent_start_bytes": 1048576,
                "overlay_ram_bytes": 13922304,
            }
        )
    )
    entity = C300XFlashWritesSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 33592320
    assert entity.native_unit_of_measurement == "B"
    assert entity.device_class == "data_size"
    # The counter starts again at 0 with every start of the station.
    assert entity.state_class == "total_increasing"
    assert entity.entity_registry_enabled_default is False
    assert entity.extra_state_attributes == {
        "written_since_agent_start_bytes": 1048576,
        "overlay_ram_bytes": 13922304,
    }


def test_station_started_sensor_shows_the_boot_time() -> None:
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(system_metrics={"boot_time": 1797606177}))
    entity = C300XStationStartedSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == datetime(2026, 12, 18, 15, 2, 57, tzinfo=UTC)
    assert entity.device_class == "timestamp"
    assert entity.state_class is None
    assert entity.entity_registry_enabled_default is True
    entry.runtime_data.system_metrics = {"boot_time": None}
    assert entity.native_value is None


def test_text_memos_sensor_exposes_counters_and_latest_text_metadata() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            memos={
                "available": True,
                "total": 2,
                "text_total": 1,
                "voice_total": 1,
                "newest_at": "2024-03-09T16:02:02Z",
                "memos": [
                    {
                        "id": "text/memo_1",
                        "kind": "text",
                        "read": False,
                        "text": "local memo",
                        "has_text": True,
                        "has_audio": False,
                        "text_truncated": False,
                    },
                    {
                        "id": "voice/memo_1",
                        "kind": "voice",
                        "read": True,
                        "text": None,
                        "has_text": False,
                        "has_audio": True,
                        "text_truncated": False,
                    },
                ],
            }
        )
    )
    entity = C300XTextMemosSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 1
    assert entity.extra_state_attributes == {
        "all_memos_total": 2,
        "newest_at": "2024-03-09T16:02:02Z",
        "kind": "text",
        "has_memo": True,
        "total": 1,
        "unread": 1,
        "read": 0,
        "latest_memo_id": "text/memo_1",
        "latest_memo_at": None,
        "latest_memo_read": False,
        "has_audio": False,
        "latest_text": "local memo",
        "text_truncated": False,
    }


def test_text_memos_sensor_flags_truncated_latest_text() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            memos={
                "available": True,
                "text_total": 1,
                "memos": [
                    {
                        "id": "text/long",
                        "kind": "text",
                        "text": "x" * 300,
                        "text_truncated": False,
                    },
                ],
            }
        )
    )
    entity = C300XTextMemosSensor(entry)  # type: ignore[arg-type]

    assert entity.extra_state_attributes["latest_text"] == "x" * 300
    assert "latest_text" in entity._unrecorded_attributes
    assert "newest_at" not in entity._unrecorded_attributes
    assert entity.extra_state_attributes["text_truncated"] is True


def test_text_memos_sensor_uses_empty_latest_metadata() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            memos={
                "available": True,
                "text_total": 0,
                "memos": [],
            }
        )
    )
    entity = C300XTextMemosSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 0
    assert entity.extra_state_attributes["has_memo"] is False
    assert entity.extra_state_attributes["latest_memo_id"] is None
    assert entity.extra_state_attributes["latest_text"] is None


def test_voice_memos_sensor_exposes_counters_and_latest_media_metadata() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            memos={
                "available": True,
                "total": 1,
                "text_total": 0,
                "voice_total": 1,
                "memos": [
                    {
                        "id": "voice/memo_1",
                        "kind": "voice",
                        "read": True,
                        "iso_time": "2024-03-09T16:02:02Z",
                        "text": None,
                        "has_text": False,
                        "has_audio": True,
                        "text_truncated": False,
                    },
                ],
            }
        )
    )
    entity = C300XVoiceMemosSensor(entry)  # type: ignore[arg-type]

    assert entity.native_value == 1
    attrs = entity.extra_state_attributes
    assert attrs["all_memos_total"] == 1
    assert attrs["total"] == 1
    assert attrs["unread"] == 0
    assert attrs["read"] == 1
    assert attrs["latest_memo_id"] == "voice/memo_1"
    assert attrs["latest_memo_at"] == "2024-03-09T16:02:02Z"
    assert attrs["has_audio"] is True
    assert attrs["media_content_id"] == (
        "media-source://bticino_c300x/voice/entry-1/memo_1"
    )


def test_video_messages_sensor_exposes_latest_media_metadata() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            answering_machine_messages={
                "available": True,
                "total": 1,
                "unread": 1,
                "read": 0,
                "messages": [
                    {
                        "id": "message_1",
                        "read": False,
                        "unix_time": 1710000122,
                        "iso_time": "2024-03-09T16:02:02Z",
                        "has_video": True,
                        "media_mime_type": "video/x-msvideo",
                        "media_size": 12,
                    },
                ],
            }
        )
    )
    entity = C300XVoicemailMessagesSensor(entry)  # type: ignore[arg-type]

    attrs = entity.extra_state_attributes
    assert entity.native_value == 1
    assert attrs["unread"] == 1
    assert attrs["read"] == 0
    assert attrs["has_message"] is True
    assert attrs["latest_message_id"] == "message_1"
    assert attrs["media_content_id"] == (
        "media-source://bticino_c300x/entry-1/message_1"
    )


def test_message_sensors_load_one_startup_snapshot() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={
                    "answering_machine": {
                        "supported": True,
                        "messages": {"supported": True},
                    },
                    "memos": {"supported": True, "text": True, "voice": True},
                },
            )
        )
        entities: list[Any] = []

        await async_setup_sensor_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]

        assert entry.runtime_data.api.answering_machine_messages_calls == 1
        assert entry.runtime_data.api.memos_calls == 1
        video_sensor = next(
            entity for entity in entities if isinstance(entity, C300XVoicemailMessagesSensor)
        )
        text_sensor = next(
            entity for entity in entities if isinstance(entity, C300XTextMemosSensor)
        )
        voice_sensor = next(
            entity for entity in entities if isinstance(entity, C300XVoiceMemosSensor)
        )
        assert len(entities) == 5
        assert video_sensor.native_value == 1
        assert video_sensor.extra_state_attributes["unread"] == 1
        assert video_sensor.extra_state_attributes["latest_message_id"] == "message_1"
        assert text_sensor.native_value == 1
        assert text_sensor.extra_state_attributes["latest_text"] == "local memo"
        assert voice_sensor.native_value == 1

    asyncio.run(_run())


def test_message_sensor_update_marks_unavailable_on_api_error() -> None:
    api = _FakeApi()
    api.answering_machine_messages_error = C300XAgentApiError("offline")
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    entity = C300XVoicemailMessagesSensor(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert api.answering_machine_messages_calls == 1


def test_memo_sensor_update_marks_unavailable_on_api_error() -> None:
    api = _FakeApi()
    api.memos_error = C300XAgentApiError("offline")
    entry = _FakeEntry(runtime_data=_FakeRuntimeData(api=api))
    entity = C300XTextMemosSensor(entry)  # type: ignore[arg-type]

    asyncio.run(entity.async_update())

    assert entity.available is False
    assert api.memos_calls == 1


def test_video_message_event_updates_cached_counts_and_schedules_refresh() -> None:
    async def _run() -> None:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                answering_machine_messages={
                    "available": True,
                    "messages": [
                        {
                            "id": "message_1",
                            "read": False,
                            "has_video": True,
                        }
                    ],
                }
            )
        )
        entity = C300XVoicemailMessagesSensor(entry)  # type: ignore[arg-type]
        entity.hass = _FakeHass()
        event = types.SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "answering_machine_messages_changed",
                "voicemail": {"available": True, "total": 2, "unread": 2},
            }
        )

        _refresh_stored_items(entity.hass, entry, entity._items_spec, event.data["voicemail"], snapshot=False)
        assert entity.native_value == 2
        assert entry.runtime_data.answering_machine_messages_updated_at is None
        await _drain_tasks()

        assert entity.native_value == 1
        assert entry.runtime_data.answering_machine_messages["total"] == 1
        assert entry.runtime_data.api.answering_machine_messages_calls == 1

    asyncio.run(_run())


def test_memo_refresh_signal_updates_availability() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(memos={"available": False, "text_total": 0})
    )
    entity = C300XTextMemosSensor(entry)  # type: ignore[arg-type]

    entity._handle_items_refreshed("other")
    assert getattr(entity, "wrote_state", False) is False

    entity._handle_items_refreshed("entry-1")

    assert entity.available is False
    assert entity.wrote_state is True


def test_video_messages_refresh_signal_updates_availability() -> None:
    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            answering_machine_messages={"available": False, "total": 0}
        )
    )
    entity = C300XVoicemailMessagesSensor(entry)  # type: ignore[arg-type]

    entity._handle_items_refreshed("other")
    assert getattr(entity, "wrote_state", False) is False

    entity._handle_items_refreshed("entry-1")

    assert entity.available is False
    assert entity.wrote_state is True


def test_memo_counters_do_not_make_a_stale_list_fresh() -> None:
    async def run() -> None:
        entry = _FakeEntry()
        runtime = entry.runtime_data
        runtime.memos_updated_at = datetime.now(UTC)
        memo = C300XTextMemosSensor(entry)  # type: ignore[arg-type]
        _refresh_stored_items(_FakeHass(), entry, memo._items_spec, {"text_total": 3}, snapshot=False)
        assert runtime.memos_updated_at is None
        assert memo.native_value == 3
        await _drain_tasks()
        assert runtime.api.memos_calls == 1
        assert runtime.memos_updated_at is not None

    asyncio.run(run())


def test_memo_sensor_cache_hits_do_not_slide_the_agent_timestamp() -> None:
    entry = _FakeEntry()
    runtime = entry.runtime_data
    runtime.memos = {"available": True, "total": 1}
    runtime.memos_updated_at = stamp = datetime.now(UTC)
    sensor = C300XTextMemosSensor(entry)  # type: ignore[arg-type]
    sensor.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    asyncio.run(sensor.async_update())
    assert runtime.api.memos_calls == 0
    assert runtime.memos_updated_at == stamp


def test_memo_sensor_recovery_shares_one_successful_read() -> None:
    async def run() -> None:
        entry = _FakeEntry()
        runtime = entry.runtime_data
        runtime.memos = {"available": False}
        runtime.memos_updated_at = datetime.now(UTC)
        sensors = [C300XTextMemosSensor(entry), C300XVoiceMemosSensor(entry)]  # type: ignore[arg-type]
        for sensor in sensors:
            sensor.async_write_ha_state = lambda: None  # type: ignore[method-assign]
        await asyncio.gather(*(sensor.async_update() for sensor in sensors))
        assert runtime.api.memos_calls == 1
        assert all(sensor.available for sensor in sensors)

    asyncio.run(run())


def test_memo_event_refresh_is_deduplicated_between_memo_sensors() -> None:
    async def _run() -> None:
        entry = _FakeEntry()
        text_sensor = C300XTextMemosSensor(entry)  # type: ignore[arg-type]
        voice_sensor = C300XVoiceMemosSensor(entry)  # type: ignore[arg-type]
        text_sensor.hass = _FakeHass()
        voice_sensor.hass = text_sensor.hass
        text_sensor.async_write_ha_state = lambda: None  # type: ignore[method-assign]
        voice_sensor.async_write_ha_state = lambda: None  # type: ignore[method-assign]
        event = types.SimpleNamespace(
            data={
                "entry_id": entry.entry_id,
                "event_type": "memos_changed",
                "memos": {
                    "available": True,
                    "total": 2,
                    "text_total": 1,
                    "voice_total": 1,
                },
            }
        )

        _refresh_stored_items(text_sensor.hass, entry, text_sensor._items_spec, event.data["memos"], snapshot=False)
        assert text_sensor.native_value == voice_sensor.native_value == 1
        await _drain_tasks()

        assert entry.runtime_data.api.memos_calls == 1
        assert entry.runtime_data.resources.memos_refresh_task is None
        assert entry.runtime_data.memos["memos"][0]["text"] == "local memo"

    asyncio.run(_run())


def test_agent_report_prefers_a_newer_snapshot_over_stale_facts() -> None:
    """The camera does not poll and ignores agent restarts, so its live view can
    itself go stale. A newer authoritative refresh has to win, otherwise the
    media half becomes uncorrectable."""

    entry = _diagnostics_entry_with_stale_call(
        agent_media_facts={
            "video_call_active": True,
            "video_bridge_media_active": True,
            "video_clients": 1,
            "video_media_owner": "agent",
        },
        agent_media_facts_updated_at=datetime(2026, 8, 22, 10, 0, tzinfo=UTC),
    )
    entry.runtime_data.diagnostics.agent_diagnostics = {
        "agent_init_script_present": True,
        "agent_init_link_ok": True,
        "subscription_count": 1,
        "home_assistant_connected_this_run": True,
        "video_call_active": False,
        "video_clients": 0,
    }
    entry.runtime_data.diagnostics.agent_diagnostics_updated_at = datetime(
        2026, 8, 22, 10, 5, tzinfo=UTC
    )

    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "idle"


def test_agent_report_prefers_newer_facts_over_an_older_snapshot() -> None:
    """The common case is unchanged: facts published after the last refresh
    still correct a snapshot that predates the call."""

    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={
                    "agent_init_script_present": True,
                    "agent_init_link_ok": True,
                    "subscription_count": 1,
                    "home_assistant_connected_this_run": True,
                    "video_call_active": False,
                    "video_clients": 0,
                },
                agent_diagnostics_updated_at=datetime(2026, 8, 22, 10, 0, tzinfo=UTC),
                agent_media_facts={
                    "video_call_active": True,
                    "video_bridge_media_active": True,
                    "video_clients": 1,
                    "video_media_owner": "agent",
                },
                agent_media_facts_updated_at=datetime(2026, 8, 22, 10, 5, tzinfo=UTC),
            )
        )
    )

    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "doorbell_call_active"


def test_agent_report_ignores_a_write_only_push_for_media() -> None:
    """The agent pushes diagnostics from writes only, and that payload replaces
    the whole snapshot: every media field normalizes to None while the
    timestamp is refreshed. It is newer without knowing anything about media,
    so it must not win the tiebreak and report an active call as idle."""

    entry = _FakeEntry(
        runtime_data=_FakeRuntimeData(
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics=normalize_agent_diagnostics(
                    {
                        "agent_write_count": 3,
                        "last_write_class": "qml_patch",
                        "last_write_reason": "apply",
                        "agent_init_script_present": True,
                        "agent_init_link_ok": True,
                        "subscription_count": 1,
                        "home_assistant_connected_this_run": True,
                    }
                ),
                agent_diagnostics_updated_at=datetime(2026, 8, 22, 10, 5, tzinfo=UTC),
                agent_media_facts={
                    "video_call_active": True,
                    "video_bridge_media_active": True,
                    "video_clients": 1,
                    "video_media_owner": "agent",
                },
                agent_media_facts_updated_at=datetime(2026, 8, 22, 10, 0, tzinfo=UTC),
            )
        )
    )

    report = agent_write_diagnostics(entry)  # type: ignore[arg-type]

    assert report["status"] == "doorbell_call_active"


def test_media_readiness_treats_the_unknown_sentinel_as_no_reading() -> None:
    """"unknown" is the select's display sentinel for "no reading", not a real
    non-Home-Assistant mode. Scoring it as one made the media-readiness sensor
    report "blocked" on a device whose forwarding simply could not be read."""

    def _readiness(mode: Any) -> dict[str, Any]:
        entry = _FakeEntry(
            runtime_data=_FakeRuntimeData(
                capabilities={"doorbell_call": {"supported": True}},
                event_state=types.SimpleNamespace(smartphone_forwarding_mode=mode),
            )
        )
        return media_readiness(entry)  # type: ignore[arg-type]

    unknown = _readiness("unknown")
    assert unknown["status"] == "warning"
    assert unknown["failed_checks"] == []
    assert "forwarding_unknown" in unknown["warnings"]

    # A real non-Home-Assistant mode is a Ring Call warning, not a media failure.
    blocked = _readiness("blocked")
    assert blocked["status"] == "warning"
    assert blocked["failed_checks"] == []
    assert "forwarding_homeassistant" in blocked["warnings"]


def test_stored_items_sensor_reads_again_after_a_failed_first_read() -> None:
    """A failed first read must not leave the sensors "unknown" until the next memo."""

    import custom_components.bticino_c300x.sensor as sensor_module

    async def _run() -> None:
        entry = _FakeEntry(runtime_data=_FakeRuntimeData())
        entry.runtime_data.api.memos_error = C300XAgentApiError("timeout")
        await sensor_module.async_refresh_messages(entry, "memos")  # type: ignore[arg-type]
        entity = C300XTextMemosSensor(entry)  # type: ignore[arg-type]
        entity.async_write_ha_state = lambda: None  # type: ignore[method-assign]

        assert entity._attr_available is False

        # The agent answers again; the failure record is still "fresh".
        entry.runtime_data.api.memos_error = None
        calls = entry.runtime_data.api.memos_calls
        await entity.async_update()

        assert entry.runtime_data.api.memos_calls == calls + 1
        assert entity._attr_available is True
        assert entity.native_value == 1

    asyncio.run(_run())


@pytest.mark.parametrize("model", ["C100X", "C300X"])
def test_a_c100x_gets_no_video_message_or_memo_sensor(model: str) -> None:
    from c100x_answering_capabilities import C100X, C300X

    async def _run() -> list[Any]:
        from custom_components.bticino_c300x.capabilities import gate_capabilities

        entry = _FakeEntry(runtime_data=_FakeRuntimeData(capabilities=gate_capabilities(
            dict(C100X if model == "C100X" else C300X), doorbell_video_enabled=True)))
        entities: list[Any] = []
        await async_setup_sensor_entry(_FakeHass(), entry, entities.extend)  # type: ignore[arg-type]
        return entities

    c300x = model == "C300X"
    entities = asyncio.run(_run())
    assert any(isinstance(entity, C300XVoicemailMessagesSensor) for entity in entities) is c300x
    assert any(isinstance(entity, C300XVoiceMemosSensor) for entity in entities) is c300x
    # The C100X has no memo page any more: no text memo sensor either.
    assert any(isinstance(entity, C300XTextMemosSensor) for entity in entities) is c300x

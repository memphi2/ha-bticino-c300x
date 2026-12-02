from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from custom_components.bticino_c300x import agent_diagnostics as diagnostics_module
from custom_components.bticino_c300x.agent_diagnostics import (
    _agent_diagnostics_change_reason,
    apply_agent_diagnostics_event,
    async_refresh_agent_diagnostics,
)
from custom_components.bticino_c300x.api import C300XAgentApiError
from custom_components.bticino_c300x.data import C300XRuntimeDiagnostics


@dataclass
class _FakeApi:
    diagnostics: dict[str, Any] = field(default_factory=dict)
    fail: bool = False

    async def async_diagnostics(self) -> dict[str, Any]:
        if self.fail:
            raise C300XAgentApiError("offline")
        return self.diagnostics


def _entry(*, api: _FakeApi | None = None, capabilities: dict[str, Any] | None = None):
    return SimpleNamespace(
        entry_id="entry-1",
        runtime_data=SimpleNamespace(
            api=api or _FakeApi(),
            capabilities=capabilities or {"diagnostics": {"supported": True}},
            diagnostics=C300XRuntimeDiagnostics(
                agent_diagnostics={},
                agent_diagnostics_updated_at=None,
                agent_diagnostics_updated_by=None,
                agent_diagnostics_change_reason=None,
                agent_restart_count=0,
                agent_uptime_seconds=None,
            ),
        ),
    )


def test_refresh_agent_diagnostics_stores_status_and_notifies(
    monkeypatch,
) -> None:
    sent: list[tuple[object, str, str]] = []
    synced: list[str] = []
    entry = _entry(api=_FakeApi({"agent_write_count": 2, "last_write_reason": "qml"}))

    monkeypatch.setattr(
        diagnostics_module,
        "async_dispatcher_send",
        lambda hass, signal, entry_id: sent.append((hass, signal, entry_id)),
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.repair_issues.async_sync_entry_repair_issues",
        lambda _hass, patched_entry: synced.append(patched_entry.entry_id),
    )

    result = asyncio.run(async_refresh_agent_diagnostics("hass", entry))

    assert result["agent_write_count"] == 2
    assert result["last_write_reason"] == "qml"
    assert entry.runtime_data.diagnostics.agent_diagnostics == result
    assert entry.runtime_data.diagnostics.agent_diagnostics_updated_at is not None
    assert entry.runtime_data.diagnostics.agent_diagnostics_updated_by == "api_refresh"
    assert (
        entry.runtime_data.diagnostics.agent_diagnostics_change_reason == "api_refresh"
    )
    assert sent == [("hass", "bticino_c300x_agent_diagnostics_changed", "entry-1")]
    assert synced == ["entry-1"]


def test_uptime_drop_does_not_claim_a_device_or_agent_restart(monkeypatch) -> None:
    entry = _entry()
    monkeypatch.setattr(
        diagnostics_module,
        "async_dispatcher_send",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.repair_issues.async_sync_entry_repair_issues",
        lambda *_args: None,
    )

    # First sample establishes the baseline -- no reboot counted.
    apply_agent_diagnostics_event(
        "hass", entry, {"agent_write_count": 1, "uptime_seconds": 500}
    )
    assert entry.runtime_data.diagnostics.agent_restart_count == 0
    assert entry.runtime_data.diagnostics.agent_uptime_seconds == 500

    # Uptime grows within the same process -> still no reboot.
    apply_agent_diagnostics_event(
        "hass", entry, {"agent_write_count": 2, "uptime_seconds": 800}
    )
    assert entry.runtime_data.diagnostics.agent_restart_count == 0

    # A lower uptime alone is not proof of a new agent process or device boot.
    apply_agent_diagnostics_event(
        "hass", entry, {"agent_write_count": 1, "uptime_seconds": 12}
    )
    assert entry.runtime_data.diagnostics.agent_restart_count == 0
    assert entry.runtime_data.diagnostics.agent_uptime_seconds == 12

    # An agent that does not report uptime leaves the counter untouched.
    apply_agent_diagnostics_event("hass", entry, {"agent_write_count": 5})
    assert entry.runtime_data.diagnostics.agent_restart_count == 0
    assert entry.runtime_data.diagnostics.agent_uptime_seconds == 12


def test_refresh_agent_diagnostics_skips_unsupported_or_failed_status() -> None:
    unsupported = _entry(capabilities={"diagnostics": {"supported": False}})
    failing = _entry(api=_FakeApi(fail=True))

    assert asyncio.run(async_refresh_agent_diagnostics("hass", unsupported)) is None
    assert asyncio.run(async_refresh_agent_diagnostics("hass", failing)) is None


def test_apply_agent_diagnostics_event_stores_valid_push_payload(monkeypatch) -> None:
    sent: list[str] = []
    entry = _entry()

    monkeypatch.setattr(
        diagnostics_module,
        "async_dispatcher_send",
        lambda _hass, _signal, entry_id: sent.append(entry_id),
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.repair_issues.async_sync_entry_repair_issues",
        lambda _hass, _entry: None,
    )

    result = apply_agent_diagnostics_event(
        "hass",
        entry,
        {"agent_write_count": 3, "video_clients": 1},
    )

    assert result["agent_write_count"] == 3
    assert result["video_clients"] == 1
    assert entry.runtime_data.diagnostics.agent_diagnostics == result
    assert entry.runtime_data.diagnostics.agent_diagnostics_updated_by == "push_event"
    assert (
        entry.runtime_data.diagnostics.agent_diagnostics_change_reason == "initial_push"
    )
    assert sent == ["entry-1"]


def test_apply_agent_diagnostics_event_skips_duplicate_push_payloads(monkeypatch) -> None:
    sent: list[str] = []
    synced: list[str] = []
    payload = {"agent_write_count": 3, "video_clients": 1}
    entry = _entry()

    monkeypatch.setattr(
        diagnostics_module,
        "async_dispatcher_send",
        lambda _hass, _signal, entry_id: sent.append(entry_id),
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.repair_issues.async_sync_entry_repair_issues",
        lambda _hass, patched_entry: synced.append(patched_entry.entry_id),
    )

    assert apply_agent_diagnostics_event("hass", entry, payload) is not None
    first_updated_at = entry.runtime_data.diagnostics.agent_diagnostics_updated_at
    assert apply_agent_diagnostics_event("hass", entry, payload) is not None

    assert (
        entry.runtime_data.diagnostics.agent_diagnostics_updated_at == first_updated_at
    )
    assert sent == ["entry-1"]
    assert synced == ["entry-1"]


def test_agent_diagnostics_event_records_specific_change_reason(monkeypatch) -> None:
    entry = _entry()
    monkeypatch.setattr(
        diagnostics_module,
        "async_dispatcher_send",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.repair_issues.async_sync_entry_repair_issues",
        lambda *_args: None,
    )

    apply_agent_diagnostics_event("hass", entry, {"agent_write_count": 1})
    apply_agent_diagnostics_event(
        "hass",
        entry,
        {"agent_write_count": 1, "ring_call_active": True},
    )

    assert entry.runtime_data.diagnostics.agent_diagnostics_change_reason == (
        "media_diagnostics_changed"
    )


def test_agent_diagnostics_change_reason_prioritizes_known_groups() -> None:
    assert (
        _agent_diagnostics_change_reason(
            {"agent_write_count": 1},
            {"agent_write_count": 2},
        )
        == "write_diagnostics_changed"
    )
    assert (
        _agent_diagnostics_change_reason(
            {"last_wake_reason": "poll"},
            {"last_wake_reason": "api"},
        )
        == "agent_wake_reason_changed"
    )
    assert (
        _agent_diagnostics_change_reason(
            {"poll_wakeups": 1},
            {"poll_wakeups": 2},
        )
        == "agent_poll_activity_changed"
    )
    assert (
        _agent_diagnostics_change_reason(
            {"ui_event_waiters": 1},
            {"ui_event_waiters": 4},
        )
        == "display_event_watchdog_changed"
    )
    assert (
        _agent_diagnostics_change_reason(
            {"accepted_clients": 1},
            {"accepted_clients": 2},
        )
        == "agent_diagnostics_changed"
    )


def test_apply_agent_diagnostics_event_ignores_invalid_or_unsupported_payloads() -> None:
    unsupported = _entry(capabilities={"diagnostics": {"supported": False}})
    supported = _entry()

    assert apply_agent_diagnostics_event("hass", unsupported, {"agent_write_count": 1}) is None
    assert apply_agent_diagnostics_event("hass", supported, []) is None  # type: ignore[arg-type]
    assert supported.runtime_data.diagnostics.agent_diagnostics == {}


@dataclass
class _AgentApi(_FakeApi):
    """Answers like the client: with the normalized snapshot."""

    async def async_diagnostics(self) -> Any:  # type: ignore[override]
        from custom_components.bticino_c300x.api import normalize_agent_diagnostics

        return normalize_agent_diagnostics(dict(self.diagnostics))


def _announcements(monkeypatch) -> tuple[list[str], list[str]]:
    sent: list[str] = []
    synced: list[str] = []
    monkeypatch.setattr(
        diagnostics_module, "async_dispatcher_send", lambda _hass, _signal, entry_id: sent.append(entry_id),
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.repair_issues.async_sync_entry_repair_issues",
        lambda _hass, patched_entry: synced.append(patched_entry.entry_id),
    )
    return sent, synced


_IDLE_SNAPSHOT = {
    "agent_write_count": 2, "subscription_count": 1, "agent_init_link_ok": True,
    "video_call_active": False, "video_clients": 0, "ui_event_waiters": 0,
    "uptime_seconds": 300, "loop_iterations": 10, "poll_wakeups": 9, "accepted_clients": 4,
    "last_wake_reason": "http", "last_poll_timeout_ms": 500, "last_poll_count": 1,
    "open_fd_count": 12, "recent_event_count": 3, "home_assistant_last_seen_at": 1770000000,
    "ui_event_revision": 7,
}


def test_a_renewal_announces_the_same_diagnostics_once(monkeypatch) -> None:
    """Every 300 s renewal reads the snapshot; only its counters differ while idle."""

    sent, synced = _announcements(monkeypatch)
    api = _AgentApi(dict(_IDLE_SNAPSHOT))
    entry = _entry(api=api)

    async def renew(**changes: Any) -> None:
        api.diagnostics = {**api.diagnostics, **changes}
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)

    async def run() -> None:
        await renew()
        await renew(uptime_seconds=600, loop_iterations=20, poll_wakeups=17, accepted_clients=6,
                    last_wake_reason="timer", last_poll_timeout_ms=1000, last_poll_count=0,
                    open_fd_count=13, recent_event_count=4, home_assistant_last_seen_at=1770000300,
                    ui_event_revision=8)
        await renew(uptime_seconds=900)
        assert (sent, synced) == (["entry-1"], ["entry-1"])
        # Stored all the same: the status sensor and the download read the newest.
        state = entry.runtime_data.diagnostics
        assert state.agent_uptime_seconds == state.agent_diagnostics["agent_uptime_seconds"] == 900
        assert state.agent_diagnostics["loop_iterations"] == 20

        # A Repair condition is announced at once.
        await renew(uptime_seconds=1200, agent_init_link_ok=False)
        assert (sent, synced) == (["entry-1"] * 2, ["entry-1"] * 2)
        await renew(uptime_seconds=1500)
        assert len(sent) == 2

        # Any other caller announces what it read, changed or not.
        await async_refresh_agent_diagnostics("hass", entry)
        assert (len(sent), len(synced)) == (3, 3)

    asyncio.run(run())


def test_every_field_but_the_volatile_ones_is_announced_by_a_renewal(monkeypatch) -> None:
    from custom_components.bticino_c300x.agent_diagnostics import (
        _VOLATILE_DIAGNOSTIC_KEYS,
        _store_agent_diagnostics,
    )
    from custom_components.bticino_c300x.api import normalize_agent_diagnostics

    sent, _synced = _announcements(monkeypatch)
    base = normalize_agent_diagnostics(dict(_IDLE_SNAPSHOT)).to_dict()
    assert set(base) > _VOLATILE_DIAGNOSTIC_KEYS

    def renewed(snapshot: dict[str, Any]) -> bool:
        entry = _entry()
        for stored in (base, snapshot):
            announced = _store_agent_diagnostics(
                "hass", entry, stored, updated_by="api_refresh", reason="api_refresh",  # type: ignore[arg-type]
                notify_if_unchanged=True, announce_unchanged=False,
            )
        return announced

    for key, value in base.items():
        other = {"changed": True} if key == "raw" else ("other" if isinstance(value, str) or value is None else not value
                                                       if isinstance(value, bool) else value + 1)
        assert renewed({**base, key: other}) is (key not in _VOLATILE_DIAGNOSTIC_KEYS), key
    assert sent


def test_a_renewed_snapshot_that_takes_over_from_older_media_facts_is_announced(monkeypatch) -> None:
    from datetime import UTC, datetime, timedelta

    sent, _synced = _announcements(monkeypatch)
    api = _AgentApi(dict(_IDLE_SNAPSHOT))
    entry = _entry(api=api)

    async def run() -> None:
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        state = entry.runtime_data.diagnostics
        # The camera saw a call since; its facts are newer and shown.
        state.agent_media_facts = {"video_call_active": True, "video_media_owner": "agent"}
        state.agent_media_facts_updated_at = datetime.now(UTC) + timedelta(seconds=1)
        assert diagnostics_module.diagnostics_with_live_media(entry)["video_call_active"] is True
        state.agent_media_facts_updated_at = datetime.now(UTC) - timedelta(seconds=1)
        state.agent_diagnostics_updated_at = datetime.now(UTC) - timedelta(seconds=2)
        assert diagnostics_module.diagnostics_with_live_media(entry)["video_call_active"] is True
        # The renewal reads the same idle snapshot: it is the newer one now.
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        assert diagnostics_module.diagnostics_with_live_media(entry)["video_call_active"] is False
        assert len(sent) == 2

    asyncio.run(run())


def test_a_renewal_after_a_push_announces_who_stored_the_snapshot(monkeypatch) -> None:
    sent, _synced = _announcements(monkeypatch)
    api = _AgentApi({"agent_write_count": 3})
    entry = _entry(api=api)

    async def run() -> None:
        apply_agent_diagnostics_event("hass", entry, {"agent_write_count": 3})
        assert len(sent) == 1
        # The sensor shows updated_by and change_reason: they change once.
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        assert len(sent) == 2
        assert entry.runtime_data.diagnostics.agent_diagnostics_updated_by == "api_refresh"

    asyncio.run(run())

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
            ),
        ),
    )


def test_refresh_agent_diagnostics_stores_status_and_notifies(
    monkeypatch,
) -> None:
    synced: list[str] = []
    entry = _entry(api=_FakeApi({"agent_write_count": 2, "last_write_reason": "qml"}))

    monkeypatch.setattr(
        "custom_components.bticino_c300x.agent_diagnostics.async_sync_entry_repair_issues",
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
    assert synced == ["entry-1"]


def test_uptime_drop_does_not_claim_a_device_or_agent_restart(monkeypatch) -> None:
    entry = _entry()
    monkeypatch.setattr(
        "custom_components.bticino_c300x.agent_diagnostics.async_sync_entry_repair_issues",
        lambda *_args: None,
    )

    # First sample establishes the baseline -- no reboot counted.
    apply_agent_diagnostics_event(
        "hass", entry, {"agent_write_count": 1, "uptime_seconds": 500}
    )
    assert entry.runtime_data.diagnostics.agent_restart_count == 0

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

    # An agent that does not report uptime leaves the counter untouched.
    apply_agent_diagnostics_event("hass", entry, {"agent_write_count": 5})
    assert entry.runtime_data.diagnostics.agent_restart_count == 0


def test_refresh_agent_diagnostics_skips_unsupported_or_failed_status() -> None:
    unsupported = _entry(capabilities={"diagnostics": {"supported": False}})
    failing = _entry(api=_FakeApi(fail=True))

    assert asyncio.run(async_refresh_agent_diagnostics("hass", unsupported)) is None
    assert asyncio.run(async_refresh_agent_diagnostics("hass", failing)) is None


def test_apply_agent_diagnostics_event_stores_valid_push_payload(monkeypatch) -> None:
    entry = _entry()

    monkeypatch.setattr(
        "custom_components.bticino_c300x.agent_diagnostics.async_sync_entry_repair_issues",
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


def test_apply_agent_diagnostics_event_skips_duplicate_push_payloads(monkeypatch) -> None:
    synced: list[str] = []
    payload = {"agent_write_count": 3, "video_clients": 1}
    entry = _entry()

    monkeypatch.setattr(
        "custom_components.bticino_c300x.agent_diagnostics.async_sync_entry_repair_issues",
        lambda _hass, patched_entry: synced.append(patched_entry.entry_id),
    )

    assert apply_agent_diagnostics_event("hass", entry, payload) is not None
    first_updated_at = entry.runtime_data.diagnostics.agent_diagnostics_updated_at
    assert apply_agent_diagnostics_event("hass", entry, payload) is not None

    assert (
        entry.runtime_data.diagnostics.agent_diagnostics_updated_at == first_updated_at
    )
    assert synced == ["entry-1"]


def test_agent_diagnostics_event_records_specific_change_reason(monkeypatch) -> None:
    entry = _entry()
    monkeypatch.setattr(
        "custom_components.bticino_c300x.agent_diagnostics.async_sync_entry_repair_issues",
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


def _repair_syncs(monkeypatch) -> list[str]:
    synced: list[str] = []
    monkeypatch.setattr(
        "custom_components.bticino_c300x.agent_diagnostics.async_sync_entry_repair_issues",
        lambda _hass, patched_entry: synced.append(patched_entry.entry_id),
    )
    return synced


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

    synced = _repair_syncs(monkeypatch)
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
        assert synced == ["entry-1"]
        # Stored all the same: the status sensor and the download read the newest.
        state = entry.runtime_data.diagnostics
        assert state.agent_diagnostics["agent_uptime_seconds"] == 900
        assert state.agent_diagnostics["loop_iterations"] == 20

        # A Repair condition is announced at once.
        await renew(uptime_seconds=1200, agent_init_link_ok=False)
        assert synced == ["entry-1"] * 2
        await renew(uptime_seconds=1500)
        assert len(synced) == 2

        # Any other caller announces what it read, changed or not.
        await async_refresh_agent_diagnostics("hass", entry)
        assert len(synced) == 3

    asyncio.run(run())


def test_a_renewal_that_announces_nothing_keeps_the_time_the_sensor_shows(monkeypatch) -> None:
    """The diagnostics sensor shows updated_at: a newer one alone would record its state again."""

    synced = _repair_syncs(monkeypatch)
    api = _AgentApi(dict(_IDLE_SNAPSHOT))
    entry = _entry(api=api)

    async def run() -> None:
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        state = entry.runtime_data.diagnostics
        shown_at = state.agent_diagnostics_updated_at
        await asyncio.sleep(0.01)
        api.diagnostics = {**api.diagnostics, "loop_iterations": 20}
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        assert len(synced) == 1
        assert state.agent_diagnostics["loop_iterations"] == 20
        assert state.agent_diagnostics_updated_at == shown_at

    asyncio.run(run())


def test_every_field_but_the_volatile_ones_is_announced_by_a_renewal(monkeypatch) -> None:
    from custom_components.bticino_c300x.agent_diagnostics import (
        _VOLATILE_DIAGNOSTIC_KEYS,
        _store_agent_diagnostics,
    )
    from custom_components.bticino_c300x.api import normalize_agent_diagnostics

    synced = _repair_syncs(monkeypatch)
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
    assert synced


def test_a_renewed_snapshot_that_takes_over_from_older_media_facts_is_announced(monkeypatch) -> None:
    from datetime import UTC, datetime, timedelta

    synced = _repair_syncs(monkeypatch)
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
        assert len(synced) == 2

    asyncio.run(run())


def test_a_renewal_after_a_push_announces_who_stored_the_snapshot(monkeypatch) -> None:
    synced = _repair_syncs(monkeypatch)
    api = _AgentApi({"agent_write_count": 3})
    entry = _entry(api=api)

    async def run() -> None:
        apply_agent_diagnostics_event("hass", entry, {"agent_write_count": 3})
        assert len(synced) == 1
        # The sensor shows updated_by and change_reason: they change once.
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        await async_refresh_agent_diagnostics("hass", entry, announce_unchanged=False)
        assert len(synced) == 2
        assert entry.runtime_data.diagnostics.agent_diagnostics_updated_by == "api_refresh"

    asyncio.run(run())


def test_a_display_setting_left_to_do_is_applied_once_the_station_has_its_patches_again(
    monkeypatch,
) -> None:
    """The held Repair restarts the station; its next answer without held patches applies the setting."""

    from custom_components.bticino_c300x.agent_diagnostics import (
        _store_agent_diagnostics,
    )

    _repair_syncs(monkeypatch)
    settled: list[str] = []
    pending = {"value": True}

    async def fake_settle(_hass, entry) -> None:
        settled.append(entry.entry_id)

    monkeypatch.setattr(diagnostics_module, "async_settle_display_setting", fake_settle)
    monkeypatch.setattr(diagnostics_module, "display_setting_pending", lambda _entry: pending["value"])

    def store(entry, held) -> None:
        _store_agent_diagnostics(
            "hass", entry, {"patches_held": held}, updated_by="api_refresh",  # type: ignore[arg-type]
            reason="api_refresh", notify_if_unchanged=False,
        )

    async def run(previous: dict[str, Any], held: Any, *, to_do: bool = True) -> list[str]:
        settled.clear()
        pending["value"] = to_do
        entry = _entry()
        tasks: list[asyncio.Task] = []
        entry.async_create_background_task = lambda _hass, coro, _name: tasks.append(asyncio.create_task(coro))
        entry.runtime_data.diagnostics.agent_diagnostics = previous
        store(entry, held)
        await asyncio.gather(*tasks)
        return list(settled)

    # Held, or unknown since the held Repair's restart, then released.
    assert asyncio.run(run({"patches_held": True}, False)) == ["entry-1"]
    assert asyncio.run(run({"patches_held": None}, False)) == ["entry-1"]
    # A first read is left to the start sync; still held or nothing to do: nothing.
    assert asyncio.run(run({}, False)) == []
    assert asyncio.run(run({"patches_held": True}, True)) == []
    assert asyncio.run(run({"patches_held": True}, False, to_do=False)) == []


def test_the_agent_start_moves_only_with_a_new_agent_run(monkeypatch) -> None:
    """Each read gives a larger uptime; the start it means stays until the agent starts anew."""

    from datetime import UTC, datetime, timedelta

    now = [datetime(2026, 12, 1, 8, 0, 0, 400000, tzinfo=UTC)]

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return now[0]

    monkeypatch.setattr(diagnostics_module, "datetime", _Clock)
    state = C300XRuntimeDiagnostics()

    diagnostics_module._note_agent_start(state, 500)  # noqa: SLF001
    first = state.agent_started_at
    assert first == datetime(2026, 12, 1, 7, 51, 40, tzinfo=UTC)
    for elapsed, uptime in ((300, 801), (600, 1099), (900, 1400)):
        now[0] = datetime(2026, 12, 1, 8, 0, 0, 400000, tzinfo=UTC) + timedelta(seconds=elapsed)
        diagnostics_module._note_agent_start(state, uptime)  # noqa: SLF001
        assert state.agent_started_at == first
    diagnostics_module._note_agent_start(state, 12)  # noqa: SLF001
    assert state.agent_started_at == datetime(2026, 12, 1, 8, 14, 48, tzinfo=UTC)

"""Only a matching terminal agent record settles an unattended visit."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

import pytest
from test_station_call_state import _entry
from test_visitor_journal import event, fixture

from custom_components.bticino_c300x import session_sensors as sensors
from custom_components.bticino_c300x._api_calls import normalize_calls
from custom_components.bticino_c300x.visitor_journal import VisitorJournal

RING = "0badc0de-1"


def send(journal, event_type, number, **fields):
    message = event(event_type, number, call_id=RING)
    message.data["data"].update(fields)
    message.data["call_id"] = RING
    journal.event(message)


@pytest.mark.parametrize("case", [
    "missed", "station", "ha", "answering_machine", "missing", "malformed", "other_press",
    "timeout", "duplicate", "restart", "answered", "closed", "repress", "other_kind",
])
def test_confirm_exact_final_ring_only(tmp_path, monkeypatch, case):
    manager, journal = fixture(tmp_path, monkeypatch)
    row = {"call_id": RING, "kind": "ring", "state": "ended", "end_reason": "station_idle",
           "press_seq": 1, "answered_by": None}
    if case in ("ha", "station", "answering_machine"):
        row["answered_by"] = case
    elif case == "missing":
        del row["answered_by"]
    elif case == "malformed":
        row["answered_by"] = False
    elif case in ("other_press", "repress"):
        row["press_seq"] = 2
    elif case == "other_kind":
        row["kind"] = "view"
    payload = normalize_calls({"boot_id": "0badc0de", "calls": [row] * (2 if case == "duplicate" else 1)})
    api = SimpleNamespace(async_calls=AsyncMock(return_value=payload))
    manager.entry.runtime_data = SimpleNamespace(api=api)
    pending = []
    manager.entry.async_create_background_task = lambda _, work, *a, **kw: pending.append(work)
    send(journal, "doorbell_pressed", 1, press_seq=1)
    if case == "repress":
        send(journal, "doorbell_pressed", 2, press_seq=2)
    if case == "answered":
        send(journal, "call_answered", 2, answered_by="station")
    key = journal.active
    for number in [3, 4]:
        send(journal, "call_ended", number, kind="ring", press_seq=1, duration_ms=7000,
             reason="timeout" if case == "timeout" else "station_idle")
    if case == "closed":
        journal.close()
    if case == "restart":
        manager.entry.runtime_data = SimpleNamespace(api=api)
    for work in pending:
        asyncio.run(work)
    item = journal.records[key]
    if case in ("missed", "repress"):
        assert item["outcome"] == "missed"
        manager.hass.bus.async_fire.assert_called_once_with("bticino_c300x_agent_event_received", {
            "entry_id": "one", "event_type": "call_missed", "event_at": ANY,
            "call_id": RING, "unit": None, "device_id": None,
            "data": {"visit_id": key, "press_seq": row["press_seq"], "at": item["at"],
                     **({"duration_ms": 7000} if case == "missed" else {})},
        })
        restored = VisitorJournal(manager.hass, manager.entry)
        restored.store = journal.store
        restored.store.async_load.return_value = journal._payload()
        asyncio.run(restored.load())
        manager.hass.bus.async_fire.assert_called_once()
        monkeypatch.setattr(sensors, "get_journal", lambda *_: restored)
        sensor = sensors.MissedCallsSensor(_entry())
        sensor.hass = manager.hass
        sensor._read()
        assert sensor.native_value == 1
        # Advance the clock without reordering the two presses of a repeated ring.
        monkeypatch.setattr("time.time", lambda: item["at"] + 400 * 86400)
        sensor._read()
        assert sensor.native_value == 0
    else:
        answered = case in ("ha", "station", "answering_machine", "answered")
        assert item["outcome"] == ("answered" if answered else "unknown")
        manager.hass.bus.async_fire.assert_not_called()


@pytest.mark.parametrize("answered", [False, True])
def test_media_close_stops_capture_but_not_ring_outcome(tmp_path, monkeypatch, answered):
    manager, journal = fixture(tmp_path, monkeypatch)
    row = {"call_id": RING, "kind": "ring", "state": "ended", "end_reason": "station_idle",
           "press_seq": 1, "answered_by": "station" if answered else None}
    calls = AsyncMock(return_value=normalize_calls({"boot_id": "0badc0de", "calls": [row]}))
    manager.entry.runtime_data = SimpleNamespace(api=SimpleNamespace(async_calls=calls))
    pending = []
    manager.entry.async_create_background_task = lambda _, work, *a, **kw: pending.append(work)
    send(journal, "doorbell_pressed", 1, press_seq=1)
    key = journal.active
    send(journal, "doorbell_media_closed", 2, kind="ring")
    assert journal.active is None and not pending
    send(journal, "call_ended", 3, kind="ring", reason="station_idle")
    send(journal, "call_ended", 4, kind="ring", reason="station_idle")
    for work in pending:
        asyncio.run(work)
    assert journal.records[key]["outcome"] == ("answered" if answered else "missed")
    calls.assert_awaited_once()
    assert manager.hass.bus.async_fire.call_count == int(not answered)


def test_session_overlap_and_restart(monkeypatch):
    entry = _entry()
    registry = entry.runtime_data.calls
    sensor = sensors.ActiveSessionSensor(entry)
    registry.call_revision.read_at = 1
    sensor._read()
    assert sensor.native_value == "idle"
    assert sensor.extra_state_attributes == {"previous_session": None}
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(sensors.dt_util, "utcnow", lambda: now)
    registry.apply_event("call_view_started", {"call_id": "0badc0de-2", "unit": "20"})
    sensor._read()
    assert sensor.native_value == "view"
    registry.apply_event("doorbell_pressed", {"call_id": RING, "press_seq": 1})
    sensor._read()
    assert sensor.native_value == "outdoor_call"
    start = now
    now += timedelta(seconds=3)
    registry.apply_event("call_answered", {"call_id": RING, "answered_by": "station"})
    sensor._read()
    assert sensor.extra_state_attributes["previous_session"] is None
    answered = now
    now += timedelta(seconds=5)
    registry.apply_event("call_ended", {"call_id": RING, "reason": "station_idle"})
    sensor._read()
    assert sensor.native_value == "view"
    previous = sensor.extra_state_attributes["previous_session"]
    assert previous["started_at"] == start.isoformat()
    assert previous["answered_at"] == answered.isoformat()
    assert previous["ended_at"] == now.isoformat()
    assert previous["duration_seconds"] == 8
    assert previous["answered_by"] == "station"
    assert previous["end_reason"] == "station_idle"
    registry.clear_calls()
    sensor._read()
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["previous_session"] == previous

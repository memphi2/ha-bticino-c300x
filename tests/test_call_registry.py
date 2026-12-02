"""The HA mirror of the agent's outdoor units and calls."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bticino_c300x import call_sync
from custom_components.bticino_c300x._api_calls import (
    normalize_calls,
    normalize_outdoor_units,
)
from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.call_registry import (
    SIGNAL_OUTDOOR_UNITS_CHANGED,
    C300XCallRegistry,
    units_from_stored,
    units_to_stored,
)
from custom_components.bticino_c300x.const import CONF_OUTDOOR_UNITS, CONF_STATION_ID

UNITS = {
    "default_unit": "20_2",
    "archive": "ok",
    "units": [
        {"id": "20_2", "where": "20#2", "action_where": "20", "lock_where": "20",
         "name": "Gate", "source": "archive", "default": True},
        {"id": "21", "where": "21", "action_where": "21", "lock_where": "21",
         "name": "", "source": "seen", "default": False},
    ],
}


def test_unit_states_follow_ring_view_answer_and_end() -> None:
    registry = C300XCallRegistry()
    registry.set_units(normalize_outdoor_units(UNITS))

    assert registry.unit_state("20_2") == ("idle", None)
    registry.apply_event("call_view_started", {"call_id": "0badc0de-1", "unit": "21"})
    assert registry.unit_state("21") == ("viewing", "0badc0de-1")
    # Without a ring the view is the current call: the card hangs it up.
    assert registry.current_call_id == "0badc0de-1"

    registry.apply_event("doorbell_pressed", {"call_id": "0badc0de-2", "unit": None})
    assert registry.current_call_id == "0badc0de-2"
    registry.apply_event("call_caller_identified", {"call_id": "0badc0de-2", "unit": "21"})
    # The same identification again changes nothing.
    assert registry.apply_event("call_caller_identified", {"call_id": "0badc0de-2", "unit": "21"}) is None
    assert registry.unit_state("21") == ("ringing", "0badc0de-2")

    registry.apply_event("call_answered", {"call_id": "0badc0de-2", "answered_by": "ha"})
    assert registry.unit_state("21") == ("answered", "0badc0de-2")
    registry.apply_event("call_ended", {"call_id": "0badc0de-2", "reason": "hangup"})
    assert registry.unit_state("21") == ("viewing", "0badc0de-1")
    assert registry.current_call_id == "0badc0de-1"
    assert registry.call("0badc0de-2").end_reason == "hangup"  # type: ignore[union-attr]

    registry.clear_calls()
    assert registry.unit_state("21") == ("idle", None)


def test_a_later_caller_frame_moves_the_call_to_its_unit() -> None:
    registry = C300XCallRegistry()
    registry.set_units(normalize_outdoor_units(UNITS))
    registry.apply_event("doorbell_pressed", {"call_id": "0badc0de-1", "unit": None, "attribution": "pending"})
    registry.apply_event("call_caller_identified", {
        "call_id": "0badc0de-1", "unit": "20_2", "attribution": "default_fallback"})
    registry.apply_event("call_answered", {"call_id": "0badc0de-1", "answered_by": "station"})
    assert registry.unit_state("20_2") == ("answered", "0badc0de-1")

    # The caller frame came late, after the answer: the call is unit 21's now.
    moved = registry.apply_event("call_caller_identified", {
        "call_id": "0badc0de-1", "unit": "21", "attribution": "caller_frame"})
    assert moved is not None and (moved.unit, moved.attribution, moved.state) == ("21", "caller_frame", "answered")
    assert registry.unit_state("20_2") == ("idle", None)
    assert registry.unit_state("21") == ("answered", "0badc0de-1")
    # An identification without a unit moves nothing.
    assert registry.apply_event("call_caller_identified", {"call_id": "0badc0de-1", "unit": None}) is None
    assert registry.call("0badc0de-1").unit == "21"  # type: ignore[union-attr]


def test_a_later_press_of_the_same_ring_keeps_the_call() -> None:
    registry = C300XCallRegistry()
    registry.set_units(normalize_outdoor_units(UNITS))
    registry.apply_event("doorbell_pressed", {"call_id": "0badc0de-1", "unit": None, "attribution": "pending"})
    registry.apply_event("call_caller_identified", {"call_id": "0badc0de-1", "unit": "21", "attribution": "caller_frame"})
    registry.apply_event("call_answered", {"call_id": "0badc0de-1", "answered_by": "ha"})

    # The visitor presses again while the call is answered: same call id.
    again = registry.apply_event("doorbell_pressed", {"call_id": "0badc0de-1", "unit": "21", "attribution": "caller_frame"})
    assert again is not None
    assert (again.state, again.unit, again.answered_by) == ("answered", "21", "ha")
    assert list(registry.calls) == ["0badc0de-1"]
    # A pending new press is not evidence of the previous entrance.
    again = registry.apply_event("doorbell_pressed", {"call_id": "0badc0de-1", "unit": None, "attribution": "pending"})
    assert again is not None and (again.state, again.unit, again.attribution) == ("answered", None, "pending")


def test_events_without_a_valid_call_id_change_nothing() -> None:
    registry = C300XCallRegistry()
    for call_id in (None, "", "../x", "0badc0de", 7):
        assert registry.apply_event("doorbell_pressed", {"call_id": call_id}) is None
    assert registry.calls == {}
    # An event for a call the registry never saw is not invented.
    assert registry.apply_event("call_answered", {"call_id": "0badc0de-9"}) is None


def test_the_registry_keeps_at_most_eight_calls() -> None:
    registry = C300XCallRegistry()
    for sequence in range(1, 12):
        registry.apply_event("doorbell_pressed", {"call_id": f"0badc0de-{sequence}"})
    assert list(registry.calls) == [f"0badc0de-{sequence}" for sequence in range(4, 12)]


def test_set_calls_takes_the_agents_list() -> None:
    registry = C300XCallRegistry()
    registry.set_calls(normalize_calls({
        "boot_id": "0badc0de", "current_call_id": "0badc0de-2",
        "calls": [
            {"call_id": "0badc0de-2", "kind": "ring", "state": "ringing", "unit": "21"},
            {"call_id": "0badc0de-1", "kind": "ring", "state": "ended", "unit": "20_2",
             "end_reason": "superseded"},
        ],
    }))
    assert registry.current_call_id == "0badc0de-2"
    assert registry.unit_state("20_2") == ("idle", None)


def test_the_answering_machine_and_the_station_idle_end_reach_the_calls() -> None:
    """The agent's 3.1.0 values: answered_by answering_machine, reason station_idle."""

    payload = normalize_calls({
        "boot_id": "0badc0de", "current_call_id": None,
        "calls": [
            {"call_id": "0badc0de-2", "kind": "ring", "state": "answered", "unit": "21",
             "answered_by": "answering_machine"},
            {"call_id": "0badc0de-1", "kind": "ring", "state": "ended", "unit": "21",
             "answered_by": "station", "end_reason": "station_idle"},
        ],
    })
    assert [(call.answered_by, call.end_reason) for call in payload.calls] == [
        ("answering_machine", None), ("station", "station_idle")]
    registry = C300XCallRegistry()
    registry.set_calls(payload)
    registry.apply_event("call_ended", {"call_id": "0badc0de-2", "reason": "station_idle"})
    assert (registry.calls["0badc0de-2"].answered_by, registry.calls["0badc0de-2"].end_reason) == (
        "answering_machine", "station_idle")


def test_stored_units_round_trip() -> None:
    payload = normalize_outdoor_units(UNITS)
    stored = units_to_stored(payload)
    restored = units_from_stored(stored)
    assert restored is not None
    assert (restored.units, restored.default_unit) == (payload.units, payload.default_unit)
    assert units_from_stored(None) is None
    assert units_from_stored({"units": "x"}) is None


class _Entries:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []

    def async_update_entry(self, entry: Any, *, data: dict[str, Any]) -> None:
        self.updates.append(data)
        entry.data = data


def _entry(api: Any) -> SimpleNamespace:
    return SimpleNamespace(
        async_create_background_task=lambda hass, work, name, **kw: hass.async_create_background_task(work, name),
        entry_id="entry-1",
        data={},
        runtime_data=SimpleNamespace(
            api=api, capabilities={"calls": True, "outdoor_units": True}, calls=C300XCallRegistry(),
        ),
    )


def test_refreshed_units_are_kept_in_the_entry_and_announced(monkeypatch: pytest.MonkeyPatch) -> None:
    signals: list[tuple[Any, ...]] = []
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: signals.append(args))

    class Api:
        async def async_outdoor_units(self) -> Any:
            return normalize_outdoor_units(UNITS)

    hass = SimpleNamespace(config_entries=_Entries())
    entry = _entry(Api())
    assert asyncio.run(call_sync.async_refresh_units(hass, entry))  # type: ignore[arg-type]
    assert entry.data[CONF_OUTDOOR_UNITS]["default_unit"] == "20_2"
    assert signals == [(hass, SIGNAL_OUTDOOR_UNITS_CHANGED, "entry-1")]

    # The same answer again: no entry write, no signal.
    assert asyncio.run(call_sync.async_refresh_units(hass, entry))  # type: ignore[arg-type]
    assert len(hass.config_entries.updates) == 1 and len(signals) == 1

    # A restart with the station offline starts from the kept units.
    restarted = _entry(Api())
    restarted.data = entry.data
    call_sync.load_stored_units(restarted, restarted.runtime_data.calls)  # type: ignore[arg-type]
    assert list(restarted.runtime_data.calls.units) == ["20_2", "21"]


def test_an_unreachable_agent_keeps_the_known_units(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)

    class Api:
        async def async_outdoor_units(self) -> Any:
            raise C300XAgentApiConnectionError("offline")

    hass = SimpleNamespace(config_entries=_Entries())
    entry = _entry(Api())
    entry.runtime_data.calls.set_units(normalize_outdoor_units(UNITS))
    assert not asyncio.run(call_sync.async_refresh_units(hass, entry))  # type: ignore[arg-type]
    assert list(entry.runtime_data.calls.units) == ["20_2", "21"]
    assert hass.config_entries.updates == []


def _calls(*calls: dict[str, Any], current: str | None) -> Any:
    return normalize_calls({"boot_id": "0badc0de", "current_call_id": current, "calls": list(calls)})


def _ring(call_id: str, state: str) -> dict[str, Any]:
    return {"call_id": call_id, "kind": "ring", "state": state, "unit": "20_2", "attribution": "caller_frame"}


def test_numbered_pending_repress_revokes_old_unit_and_rejects_old_attribution(monkeypatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    entry = _entry(SimpleNamespace())
    registry = entry.runtime_data.calls
    registry.set_units(normalize_outdoor_units(UNITS))
    call_id = "0badc0de-1"
    previous = {**_ring(call_id, "answered"), "press_seq": 1, "can_hangup": True}
    registry.set_calls(_calls(previous, current=call_id))

    def event(name, **data):
        return call_sync.async_apply_call_event(SimpleNamespace(), entry, name, {"call_id": call_id, **data})

    pending = event("doorbell_pressed", unit=None, attribution="pending", press_seq=2)
    assert pending == {"call_id": call_id, "unit": None}
    assert registry.unit_state("20_2") == ("idle", None)
    assert registry.current_call.state == "answered" and registry.current_call.can_hangup
    assert event("call_caller_identified", unit="20_2", attribution="caller_frame", press_seq=1) == pending
    assert event("call_caller_identified", unit="21", attribution="caller_frame", press_seq=2)["ring_unit_id"] == "21"
    assert registry.unit_state("21") == ("answered", call_id)


@pytest.mark.parametrize("callback_order", [("press", "caller"), ("caller", "press")])
def test_status_before_webhooks_emits_one_ring_for_this_press(monkeypatch, callback_order) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    entry = _entry(SimpleNamespace())
    registry = entry.runtime_data.calls
    call_id = "0badc0de-1"
    registry.set_units(normalize_outdoor_units(UNITS))
    registry.set_calls(_calls({**_ring(call_id, "ringing"), "press_seq": 2}, current=call_id))
    payloads = {
        "press": ("doorbell_pressed", {"unit": None, "attribution": "pending"}),
        "caller": ("call_caller_identified", {"unit": "20_2", "attribution": "caller_frame"}),
    }
    rings = []
    for key in (*callback_order, *callback_order):
        event, data = payloads[key]
        fields = call_sync.async_apply_call_event(
            SimpleNamespace(), entry, event, {**data, "call_id": call_id, "press_seq": 2},
        )
        if "ring_unit_id" in fields:
            rings.append(fields["ring_unit_id"])
    assert rings == ["20_2"]
    assert registry.unit_state("20_2") == ("ringing", call_id)


def test_snapshot_does_not_consume_its_matching_caller_webhook(monkeypatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    entry = _entry(SimpleNamespace())
    registry = entry.runtime_data.calls
    registry.set_units(normalize_outdoor_units(UNITS))
    call_id = "0badc0de-1"
    row = {**_ring(call_id, "ringing"), "press_seq": 1}
    registry.set_calls(_calls(row, current=call_id))
    event = call_sync.async_apply_call_event(SimpleNamespace(), entry, "call_caller_identified", row)
    assert event["ring_unit_id"] == "20_2"
    registry.set_calls(_calls({**row, "press_seq": 2}, current=call_id))
    assert registry.take_waiting_rings("20_2") == []
    for name, data in (("doorbell_pressed", {**row, "unit": None, "attribution": "pending"}),
                       ("call_caller_identified", row)):
        # The first press's callbacks cannot take over or ring the second press.
        assert call_sync.async_apply_call_event(SimpleNamespace(), entry, name, data) == {
            "call_id": call_id, "unit": None,
        }
    latest = {**row, "press_seq": 2}
    assert call_sync.async_apply_call_event(SimpleNamespace(), entry, "call_caller_identified", latest)["ring_unit_id"] == "20_2"


def test_late_caller_webhook_does_not_ring_an_already_ended_call(monkeypatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    entry = _entry(SimpleNamespace())
    registry = entry.runtime_data.calls
    registry.set_units(normalize_outdoor_units(UNITS))
    call_id = "0badc0de-1"
    row = {**_ring(call_id, "ended"), "press_seq": 1}
    registry.set_calls(_calls(row, current=None))
    event = call_sync.async_apply_call_event(SimpleNamespace(), entry, "call_caller_identified", row)
    assert "ring_unit_id" not in event


@pytest.mark.parametrize(("raw", "expected"), [(1, 1), (2, 2), (None, None), (0, None), (-1, None),
                                                (True, None), ("1", None), (1.0, None), (2**32, None)])
def test_calls_press_sequence_is_a_positive_native_integer(raw, expected) -> None:
    call = _calls({**_ring("0badc0de-1", "ringing"), "press_seq": raw}, current="0badc0de-1").calls[0]
    assert call.press_seq == expected


@pytest.mark.parametrize("target", ["calls", "units"])
def test_webhook_during_refresh_is_not_rolled_back(target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The agent took its snapshot before the callback reached HA."""

    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    hass = SimpleNamespace(config_entries=_Entries())
    entry = _entry(SimpleNamespace())
    registry = entry.runtime_data.calls
    call_id = "aaaaaaaa-1"

    def doors(state: str) -> Any:
        return normalize_outdoor_units({**UNITS, "units": [
            {**unit, "door": {"state": state}} for unit in UNITS["units"]
        ]})

    async def run() -> None:
        first = True

        async def read() -> Any:
            nonlocal first
            before = first
            first = False
            if before:
                event, data = (("call_ended", {"call_id": call_id}) if target == "calls"
                               else ("door_closed", {"unit": "21"}))
                call_sync.async_apply_call_event(hass, entry, event, data)  # type: ignore[arg-type]
            if target == "calls":
                return _calls(_ring(call_id, "ringing" if before else "ended"), current=call_id if before else None)
            return doors("open" if before else "closed")

        registry.set_units(doors("open"))
        registry.set_calls(_calls(_ring(call_id, "ringing"), current=call_id))
        if target == "calls":
            entry.runtime_data.api.async_calls = read
            await call_sync.async_refresh_calls(hass, entry)  # type: ignore[arg-type]
            assert registry.current_call_id is None
        else:
            entry.runtime_data.api.async_outdoor_units = read
            await call_sync.async_refresh_units(hass, entry)  # type: ignore[arg-type]
            assert registry.door_states()["21"] == "closed"

    asyncio.run(run())


def test_a_new_ring_resyncs_a_stale_answered_call(monkeypatch: pytest.MonkeyPatch) -> None:
    # The agent does not retry a callback: a lost call_ended left aaaaaaaa-1
    # "answered" in the mirror, which would shadow every later ring.
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)

    class Api:
        async def async_calls(self) -> Any:
            return _calls(_ring("bbbbbbbb-1", "ringing"), current="bbbbbbbb-1")

    tasks: list[Any] = []
    hass = SimpleNamespace(
        config_entries=_Entries(),
        async_create_background_task=lambda work, _name: tasks.append(work),
    )
    entry = _entry(Api())
    registry = entry.runtime_data.calls
    registry.set_units(normalize_outdoor_units(UNITS))
    registry.set_calls(_calls(_ring("aaaaaaaa-1", "answered"), current="aaaaaaaa-1"))

    call_sync.async_apply_call_event(hass, entry, "doorbell_pressed", {"call_id": "bbbbbbbb-1", "unit": "20_2"})  # type: ignore[arg-type]
    assert tasks, "a ring next to a live call must ask the agent"

    async def run() -> None:
        for work in tasks:
            await work

    asyncio.run(run())
    assert registry.current_call_id == "bbbbbbbb-1"
    assert registry.call("aaaaaaaa-1") is None


def test_a_ring_with_no_other_live_call_asks_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    tasks: list[Any] = []
    hass = SimpleNamespace(async_create_background_task=lambda work, _name: tasks.append(work))
    entry = _entry(SimpleNamespace())
    entry.runtime_data.calls.set_units(normalize_outdoor_units(UNITS))
    call_sync.async_apply_call_event(hass, entry, "doorbell_pressed", {"call_id": "bbbbbbbb-1", "unit": "20_2"})  # type: ignore[arg-type]
    assert tasks == []
    assert entry.runtime_data.calls.current_call_id == "bbbbbbbb-1"


def test_a_door_event_names_the_unit_whose_lock_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    # The agent takes the door event's unit from the lock address. The call
    # it carries may name another unit here (a ring still waiting for the
    # caller frame, or one attributed to the default unit).
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    hass = SimpleNamespace(async_create_background_task=lambda work, _name: work.close())
    entry = _entry(SimpleNamespace())
    entry.runtime_data.calls.set_units(normalize_outdoor_units(UNITS))
    call_sync.async_apply_call_event(hass, entry, "doorbell_pressed", {"call_id": "bbbbbbbb-1", "unit": "20_2"})  # type: ignore[arg-type]

    def fields(event: str, data: dict[str, Any]) -> tuple[Any, Any]:
        result = call_sync.async_apply_call_event(hass, entry, event, data)  # type: ignore[arg-type]
        return result["call_id"], result["unit"]

    for event in ("door_unlock_started", "door_unlock_ended"):
        assert fields(event, {"address": "21", "unit": "21", "call_id": "bbbbbbbb-1"}) == ("bbbbbbbb-1", "21")
        # No unit from the agent (a lock it does not know): the call's unit.
        assert fields(event, {"address": "99", "call_id": "bbbbbbbb-1"}) == ("bbbbbbbb-1", "20_2")
        assert fields(event, {"address": "21", "unit": "../x", "call_id": "bbbbbbbb-1"}) == ("bbbbbbbb-1", "20_2")
    assert fields("door_opened", {"unit": "21", "call_id": "bbbbbbbb-1"}) == ("bbbbbbbb-1", "21")
    # Call events keep the call's unit.
    assert fields("call_answered", {"call_id": "bbbbbbbb-1", "unit": "21", "answered_by": "station"}) == (
        "bbbbbbbb-1", "20_2")


def test_an_agent_restart_reads_the_calls_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    names: list[str] = []

    def schedule(work: Any, name: str) -> None:
        names.append(name)
        work.close()

    hass = SimpleNamespace(async_create_background_task=schedule)
    entry = _entry(SimpleNamespace())
    call_sync.async_apply_call_event(hass, entry, "agent_restarted", {})  # type: ignore[arg-type]
    assert any("calls" in name for name in names), names


def test_topology_burst_shares_entry_owned_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)

    async def run() -> None:
        reads = 0
        started, released = asyncio.Event(), asyncio.Event()

        async def units() -> Any:
            nonlocal reads
            reads += 1
            started.set()
            await released.wait()
            return normalize_outdoor_units(UNITS)

        entry = _entry(SimpleNamespace(async_outdoor_units=units))
        owned: list[asyncio.Task[Any]] = []
        global_jobs: list[asyncio.Task[Any]] = []

        def spawn(work: Any, _name: str) -> asyncio.Task[Any]:
            task = asyncio.create_task(work)
            global_jobs.append(task)
            return task

        def entry_spawn(_hass: Any, work: Any, _name: str, **_kwargs: Any) -> asyncio.Task[Any]:
            task = asyncio.create_task(work)
            owned.append(task)
            return task

        entry.async_create_background_task = entry_spawn
        hass = SimpleNamespace(config_entries=_Entries(), async_create_background_task=spawn)
        for _ in range(20):
            call_sync.async_apply_call_event(hass, entry, "outdoor_units_changed", {})  # type: ignore[arg-type]
        await started.wait()
        await asyncio.sleep(0)
        assert reads == 1
        assert len(owned) == 1 and not global_jobs
        for _ in range(10):
            call_sync.async_apply_call_event(hass, entry, "outdoor_units_changed", {})  # type: ignore[arg-type]
        released.set()
        await asyncio.gather(*owned)
        assert 1 < reads <= 3
        assert len(hass.config_entries.updates) == 1

        released.clear()
        started.clear()
        call_sync.async_apply_call_event(hass, entry, "outdoor_units_changed", {})  # type: ignore[arg-type]
        await started.wait()
        owned[-1].cancel()  # HA cancels the entry's background tasks at unload.
        with pytest.raises(asyncio.CancelledError):
            await owned[-1]
        assert len(hass.config_entries.updates) == 1

    asyncio.run(run())


@pytest.mark.parametrize(("default", "during_setup"), [
    ("21", False), ("20_2", False), ("21", True), (None, False),
])
def test_a_default_unit_change_does_not_reload_the_station(
    monkeypatch: pytest.MonkeyPatch, default: str | None, during_setup: bool,
) -> None:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    units = {**UNITS, "default_unit": default, "units": [
        {**unit, "default": unit["id"] == default} for unit in UNITS["units"]]}

    class Api:
        async def async_outdoor_units(self) -> Any:
            return normalize_outdoor_units(units)

    scheduled: list[str] = []
    entries = _Entries()
    entries.async_schedule_reload = scheduled.append  # type: ignore[attr-defined]
    hass = SimpleNamespace(config_entries=entries)
    entry = _entry(Api())
    entry.data[CONF_STATION_ID] = "c300x-0123456789ab"
    entry.version = 2
    entry.runtime_data.agent_info = {"device_id": "c300x-0123456789ab"}
    entry.runtime_data.calls.set_units(normalize_outdoor_units(UNITS))

    assert asyncio.run(call_sync.async_refresh_units(hass, entry, during_setup=during_setup))  # type: ignore[arg-type]
    assert not scheduled


@pytest.mark.parametrize("during_setup", [False, True])
def test_units_read_after_a_failed_setup_read_reload_for_the_migration(
    monkeypatch: pytest.MonkeyPatch, during_setup: bool,
) -> None:
    # The setup read of the units failed: the 2.x entry kept its old ids. The
    # next successful read reloads the entry, whose setup then migrates.
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)

    class Api:
        async def async_outdoor_units(self) -> Any:
            return normalize_outdoor_units(UNITS)

    reloads: list[str] = []
    entries = _Entries()
    entries.async_schedule_reload = reloads.append  # type: ignore[attr-defined]
    hass = SimpleNamespace(config_entries=entries)
    entry = _entry(Api())
    entry.version = 1
    entry.runtime_data.agent_info = {"device_id": "c300x-0123456789ab"}
    assert asyncio.run(call_sync.async_refresh_units(hass, entry, during_setup=during_setup))  # type: ignore[arg-type]
    assert reloads == ([] if during_setup else ["entry-1"])

    # Migrated: a later read reloads nothing.
    entry.version = 2
    entry.data = {**entry.data, "station_id": "c300x-0123456789ab"}
    reloads.clear()
    assert asyncio.run(call_sync.async_refresh_units(hass, entry))  # type: ignore[arg-type]
    assert reloads == []


def test_a_unit_door_contact_is_parsed_and_only_its_presence_changes_the_unit() -> None:
    """``door``: null without a contact, else its state (open, closed, null) and age."""

    def units(door_20: Any, door_21: Any = None) -> Any:
        return normalize_outdoor_units({"default_unit": "20", "units": [
            {"id": "20", "where": "20", "name": "Gate", "default": True, "door": door_20},
            {"id": "21", "where": "21", "name": "", "door": door_21},
        ]})

    payload = units({"state": "open", "age_ms": 1200}, {"state": None, "age_ms": None})
    gate, side = payload.units
    assert (gate.door.state, gate.door.age_ms) == ("open", 1200)
    assert (side.door.state, side.door.age_ms) == (None, None)
    assert units(None).units[0].door is None
    for malformed in ({"state": "ajar", "age_ms": -1}, {"state": True, "age_ms": True}):
        door = units(malformed).units[0].door
        assert (door.state, door.age_ms) == (None, None)
    assert units("open").units[0].door is None

    registry = C300XCallRegistry()
    assert registry.set_units(units(None)) is True
    # A unit gains a contact: the unit changed (an entity is due).
    assert registry.set_units(units({"state": None, "age_ms": None})) is True
    # Its door opens: the units are the same, the registry has the new state.
    assert registry.set_units(units({"state": "open", "age_ms": 5})) is False
    assert registry.units["20"].door.state == "open"

    # The entry keeps the contact, not a state that is stale after a restart.
    stored = units_to_stored(units({"state": "open", "age_ms": 5}))
    assert stored["units"][0]["door"] == {"state": None, "age_ms": None}
    assert stored["units"][1]["door"] is None
    restored = units_from_stored(stored)
    assert restored is not None
    assert restored.units[0].door is not None and restored.units[0].door.state is None
    assert restored.units[1].door is None


class _CountedApi:
    def __init__(self) -> None:
        self.requests: list[str] = []

    async def async_outdoor_units(self) -> Any:
        self.requests.append("units")
        return normalize_outdoor_units({**UNITS, "units": [
            {**unit, "door": {"state": "open"}} for unit in UNITS["units"]
        ]})

    async def async_calls(self) -> Any:
        self.requests.append("calls")
        return _calls(current=None)


async def _setup_reads(hass: Any, entry: Any) -> None:
    from custom_components.bticino_c300x.runtime_manager import C300XRuntimeManager

    manager = SimpleNamespace(
        hass=hass, entry=entry, connection_state=SimpleNamespace(available=True), setup_data={},
    )
    await C300XRuntimeManager.async_sync_calls(manager)  # type: ignore[arg-type]


def _resync_lab(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, _CountedApi]:
    monkeypatch.setattr(call_sync, "async_dispatcher_send", lambda *args: None)
    monkeypatch.setattr(call_sync, "note_station_call_state", lambda *args, **kwargs: None)
    api = _CountedApi()
    return SimpleNamespace(config_entries=_Entries()), _entry(api), api


def test_the_setup_read_after_the_subscription_is_not_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    """The event registration runs beside the setup; both read units and calls."""

    hass, entry, api = _resync_lab(monkeypatch)

    async def run() -> None:
        call_sync.note_subscription_confirmed(entry)
        await _setup_reads(hass, entry)
        assert api.requests == ["units", "calls"]
        # The registration pass reaches its call stage seconds later.
        await call_sync.async_resync_after_registration(hass, entry)
        assert api.requests == ["units", "calls"]
        # The renewal confirms the subscription again and reads again: a
        # callback the agent could not deliver is never resent.
        call_sync.note_subscription_confirmed(entry)
        await call_sync.async_resync_after_registration(hass, entry)
        assert api.requests == ["units", "calls"] * 2
        # A restart of the agent reads in any case.
        await call_sync.async_resync(hass, entry)
        assert api.requests == ["units", "calls"] * 3

    asyncio.run(run())


def test_the_registration_read_is_not_repeated_by_the_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, entry, api = _resync_lab(monkeypatch)

    async def run() -> None:
        call_sync.note_subscription_confirmed(entry)
        await call_sync.async_resync_after_registration(hass, entry)
        assert api.requests == ["units", "calls"]
        await _setup_reads(hass, entry)
        assert api.requests == ["units", "calls"]
        # The units the station just reported stay, with their door states.
        assert entry.runtime_data.calls.door_states() == {"20_2": "open", "21": "open"}

    asyncio.run(run())


def test_a_setup_read_before_the_subscription_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """What happened between that read and the subscription was never pushed."""

    hass, entry, api = _resync_lab(monkeypatch)

    async def run() -> None:
        await _setup_reads(hass, entry)
        call_sync.note_subscription_confirmed(entry)
        await call_sync.async_resync_after_registration(hass, entry)
        assert api.requests == ["units", "calls"] * 2

    asyncio.run(run())


def test_a_failed_setup_read_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, entry, api = _resync_lab(monkeypatch)

    async def run() -> None:
        async def offline() -> Any:
            api.requests.append("calls")
            raise C300XAgentApiConnectionError("offline")

        read_calls, api.async_calls = api.async_calls, offline  # type: ignore[method-assign]
        call_sync.note_subscription_confirmed(entry)
        await _setup_reads(hass, entry)
        api.async_calls = read_calls  # type: ignore[method-assign]
        await call_sync.async_resync_after_registration(hass, entry)
        assert api.requests == ["units", "calls"] * 2

    asyncio.run(run())

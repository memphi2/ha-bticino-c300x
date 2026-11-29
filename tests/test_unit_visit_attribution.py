"""Synthetic ring and caller evidence for an individual entrance."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from test_visitor_journal import event, fixture

from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.visitor_journal import VisitorJournal

CALL = "0badc0de-1"


def wire(
    kind, seq, unit=None, attribution="pending", *, call=CALL, press=1, where=None
):
    result = event(
        kind,
        seq,
        unit=unit,
        call_id=call,
        press_seq=press,
        where=where,
        attribution=attribution,
    )
    result.data.update(unit=unit, call_id=call)
    return result


def replay(tmp_path, monkeypatch):
    manager, journal = fixture(tmp_path, monkeypatch)
    manager.hass.data[DOMAIN] = {"stream_snapshots": {manager.entry.entry_id: manager}}
    return manager, journal


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (2, 1, 0)])
def test_identification_even_if_delivered_before_press(tmp_path, monkeypatch, order):
    _, journal = replay(tmp_path, monkeypatch)
    events = [
        wire("doorbell_pressed", 1),
        wire("call_caller_identified", 2, "21", "default_fallback"),
        wire("call_caller_identified", 3, "20", "caller_frame", where="20#2"),
    ]
    for index in order:
        journal.event(events[index])
    assert journal.items()[0]["unit"] == "20"


def test_repeat_press_does_not_move_prior_visit_or_use_previous_caller(
    tmp_path, monkeypatch
):
    _, journal = replay(tmp_path, monkeypatch)
    journal.event(wire("doorbell_pressed", 1))
    journal.event(wire("call_caller_identified", 2, "20", "caller_frame", where="20#2"))
    journal.event(wire("doorbell_pressed", 3, "20", "caller_frame", press=2))
    assert [item["unit"] for item in journal.items()] == [None, "20"]
    journal.event(
        wire("call_caller_identified", 4, "21", "caller_frame", where="21", press=2)
    )
    assert [item["unit"] for item in journal.items()] == ["21", "20"]


def test_neither_unobserved_press_nor_fallback_can_attribute_a_photo(
    tmp_path, monkeypatch
):
    _, journal = replay(tmp_path, monkeypatch)
    journal.event(wire("doorbell_pressed", 3))
    journal.event(wire("call_caller_identified", 4, "20", "default_fallback"))
    journal.event(wire("call_caller_identified", 6, "21", "caller_frame", press=2))
    assert journal.items()[0]["unit"] is None
    journal.event(wire("doorbell_pressed", 5, "20", "default_fallback", press=2))
    assert [item["unit"] for item in journal.items()] == ["21", None]


@pytest.mark.parametrize("press", [None, 0, -1, True, "1", 1.5])
def test_unsequenced_or_malformed_identification_cannot_bind(
    tmp_path, monkeypatch, press
):
    _, journal = replay(tmp_path, monkeypatch)
    journal.event(wire("doorbell_pressed", 1))
    journal.event(wire("call_caller_identified", 2, "20", "caller_frame", press=press))
    assert journal.items()[0]["unit"] is None


def test_conflicting_frame_does_not_rehome_the_image_to_either_door(
    tmp_path, monkeypatch
):
    _, journal = replay(tmp_path, monkeypatch)
    journal.event(wire("doorbell_pressed", 1))
    journal.event(wire("call_caller_identified", 2, "20", "caller_frame"))
    journal.event(wire("call_caller_identified", 3, "21", "caller_frame"))
    journal.event(wire("call_caller_identified", 4, "20", "caller_frame"))
    assert (journal.items()[0]["unit"], journal.items()[0]["caller_source"]) == (
        None,
        None,
    )


def test_confirmed_presses_survive_reload_but_legacy_unit_labels_are_not_evidence(
    tmp_path, monkeypatch
):
    async def run():
        manager, journal = replay(tmp_path, monkeypatch)
        journal.event(wire("doorbell_pressed", 10))
        journal.event(
            wire("call_caller_identified", 12, "20", "caller_frame", call="0badc0de-2")
        )
        assert journal.items()[0]["unit"] is None
        journal.event(wire("call_caller_identified", 13, "20", "caller_frame"))
        payload = journal._saved_payload()
        restored = VisitorJournal(manager.hass, manager.entry)
        restored.store = journal.store
        restored.store.async_load = AsyncMock(return_value=payload)
        await restored.load()
        assert restored.items()[0]["unit"] == "20"
        del payload["visits"][0]["caller_source"]
        await restored.load()
        assert restored.items()[0]["unit"] is None

    asyncio.run(run())



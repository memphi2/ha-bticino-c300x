"""Synthetic ring, caller and stored-image evidence for an individual entrance."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant
from test_stream_snapshot_store import jpeg
from test_visitor_journal import event, fixture

from custom_components.bticino_c300x import unit_platforms
from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x.const import DOMAIN
from custom_components.bticino_c300x.snapshot_identity import describe_snapshot
from custom_components.bticino_c300x.unit_platforms import async_last_visitor_image
from custom_components.bticino_c300x.visitor_journal import (
    EVENT_JOURNAL_CHANGED,
    VisitorJournal,
)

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


def test_unit_read_verifies_bytes_and_rechecks_visit_after_io(tmp_path, monkeypatch):
    async def run():
        manager, journal = replay(tmp_path, monkeypatch)
        journal.event(wire("doorbell_pressed", 1))
        journal.event(
            wire("call_caller_identified", 2, "20", "caller_frame", where="20#2")
        )
        key, pixels = journal.active, jpeg()
        item = await manager.save(pixels, "ring")
        await journal.attach_snapshot(key, item.name, pixels)

        async def read(unit):
            return await async_last_visitor_image(manager.hass, manager.entry, unit)

        assert await read("20") is None  # The gallery snapshot has no source proof.
        identity = describe_snapshot(
            manager.hass, manager.entry.entry_id, item.name, pixels, 14
        )
        row = {
            "kind": "image",
            "unit_id": "20",
            "identity": identity,
            "at": item.captured_at,
        }
        monkeypatch.setattr(unit_platforms, "scoped_media_items", lambda *_: [row])
        assert await read("20") is None  # Scoped on-demand is not this visit.
        row["visit_id"] = "f" * 32
        assert await read("20") is None
        row["visit_id"] = key
        row["source_id"] = "tvcc_20"
        assert await read("20") is None
        del row["source_id"]
        assert await read("20") == pixels
        for wrong in ("21", "20_2", "20#2"):
            assert await read(wrong) is None
        original = manager.disk_job

        async def change(*args):
            image = await original(*args)
            journal.records[key]["unit"] = None
            return image

        manager.disk_job = change
        assert await read("20") is None
        journal.records[key]["unit"] = "20"
        manager.disk_job = original
        (manager.store.root / item.name).write_bytes(jpeg((49, 17)))
        assert await read("20") is None

    asyncio.run(run())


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


def test_loaded_image_entities_follow_verified_ring_artifacts_independently(
    tmp_path, monkeypatch
):
    async def run():
        manager, journal = replay(tmp_path, monkeypatch)
        entry = manager.entry
        entry.data.update(station_id="test-station")
        entry.title = "Station"
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = manager.hass.config.media_dirs
        hass.data.update(manager.hass.data)
        units = normalize_outdoor_units(
            {
                "units": [
                    {"id": "20", "where": "20#2", "default": True},
                    {"id": "21", "where": "21"},
                ]
            }
        ).units
        rows = []
        monkeypatch.setattr(
            unit_platforms,
            "scoped_media_items",
            lambda h, eid: rows if eid == entry.entry_id else [],
        )
        front, side = [
            unit_platforms.C300XUnitLastVisitorImage(hass, entry, u) for u in units
        ]
        for entity in (front, side):
            entity.hass = hass
            entity.async_write_ha_state = Mock()
            await entity.async_added_to_hass()
            assert entity.image_last_updated is None

        async def notify():
            hass.bus.async_fire(EVENT_JOURNAL_CHANGED, {"entry_id": entry.entry_id})
            await hass.async_block_till_done()

        async def scoped(unit, pixels, key):
            item = await manager.save(pixels, f"ring-{unit}")
            rows.insert(
                0,
                {
                    "kind": "image",
                    "at": item.captured_at,
                    "unit_id": unit,
                    "visit_id": key,
                    "identity": describe_snapshot(
                        hass, entry.entry_id, item.name, pixels, 14
                    ),
                },
            )
            return datetime.fromtimestamp(item.captured_at, UTC)

        first, second = jpeg(), jpeg((23, 41))
        journal.event(wire("doorbell_pressed", 1))
        mark = await scoped("20", first, journal.active)
        await notify()
        assert await front.async_image() is None
        journal.event(
            wire("call_caller_identified", 2, "20", "caller_frame", where="20#2")
        )
        await notify()
        assert front.image_last_updated == mark and await front.async_image() == first
        assert side.image_last_updated is None and await side.async_image() is None
        journal.event(wire("doorbell_pressed", 3, press=2))
        journal.event(wire("call_caller_identified", 4, "21", "caller_frame", press=2))
        side_mark = await scoped("21", second, journal.active)
        await notify()
        assert (
            side.image_last_updated == side_mark and await side.async_image() == second
        )
        assert front.image_last_updated == mark and await front.async_image() == first
        front.async_write_ha_state.assert_called_once()
        # Retiring only the first unit's indexed image leaves the second alone.
        rows.pop(1)
        await notify()
        assert front.image_last_updated is None and await front.async_image() is None
        assert (
            side.image_last_updated == side_mark and await side.async_image() == second
        )
        side.async_write_ha_state.assert_called_once()
        # Even a replacement for the same visit at the same time must invalidate the HA image.
        replacement = jpeg((18, 32))
        item = await manager.save(replacement, "scoped-replacement")
        rows[0]["identity"] = describe_snapshot(hass, entry.entry_id, item.name, replacement, 14)
        await notify()
        assert side.image_last_updated != side_mark and await side.async_image() == replacement

    asyncio.run(run())

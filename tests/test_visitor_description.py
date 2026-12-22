"""The description of the latest described visit, as a sensor on the station device."""

from __future__ import annotations

# ruff: noqa: E402
import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

pytestmark = pytest.mark.usefixtures("entity_ha_boundary")

from test_stream_snapshot_store import jpeg
from test_visitor_journal import event, fixture

from custom_components.bticino_c300x import sensor as sensor_platform
from custom_components.bticino_c300x import session_sensors as sensors
from custom_components.bticino_c300x.camera_media.snapshot_preview import (
    snapshot_attributes,
)
from custom_components.bticino_c300x.const import (
    CONF_STATION_ID,
    DATA_STREAM_SNAPSHOTS,
    DOMAIN,
)
from custom_components.bticino_c300x.visitor_description import (
    C300XVisitorDescriptionSensor,
)
from custom_components.bticino_c300x.visitor_journal import (
    SIGNAL_JOURNAL_CHANGED,
    VisitorJournal,
    visit_id,
)

NOTHING = {"visit_id": None, "call_id": None, "unit": None, "described_at": None, "media_content_id": None}


def _lab(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, C300XVisitorDescriptionSensor, list[Any]]:
    manager, journal = fixture(tmp_path, monkeypatch)
    entry = manager.entry
    entry.title, entry.data[CONF_STATION_ID] = "Door", "c300x-0123456789ab"
    entry.options["ai_task_entity"] = "ai_task.local_vision"
    entry.runtime_data = SimpleNamespace(capabilities={}, connection_state=SimpleNamespace(available=True))
    manager.hass.data = {DOMAIN: {DATA_STREAM_SNAPSHOTS: {entry.entry_id: manager}}}
    listeners: list[Any] = []
    monkeypatch.setattr(
        sensors, "async_dispatcher_connect",
        lambda hass, name, listener: listeners.append((name, listener)) or Mock(),
    )
    # The journal tells its readers through a dispatcher signal.
    manager.hass.signals = lambda name, *args: [listener(*args) for kind, listener in listeners if kind == name]
    sensor = C300XVisitorDescriptionSensor(entry)
    sensor.hass = manager.hass
    return manager, journal, sensor, listeners


async def _ring(manager: Any, journal: Any, sequence: int, **fields: Any) -> tuple[str, str]:
    ring = event(sequence=sequence)
    ring.data.update(fields)
    journal.event(ring)
    key = visit_id(ring.data)
    image = await manager.save(jpeg((32 + sequence, 32)), f"ring-{sequence}")
    await journal.attach_snapshot(key, image.name, jpeg((32 + sequence, 32)))
    return key, image.name


def test_the_sensor_is_a_station_entity_with_a_translated_name(tmp_path, monkeypatch) -> None:
    _, _, sensor, _ = _lab(tmp_path, monkeypatch)
    assert sensor.unique_id == "c300x-0123456789ab_visitor_description"
    assert sensor.translation_key == "visitor_description" and sensor.has_entity_name
    assert sensor.should_poll is False and sensor.device_class is None
    assert (sensor.native_value, sensor.extra_state_attributes) == (None, NOTHING)


def test_the_sensor_follows_the_journal(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        manager, journal, sensor, listeners = _lab(tmp_path, monkeypatch)
        await sensor.async_added_to_hass()
        assert [name for name, _ in listeners] == [SIGNAL_JOURNAL_CHANGED]
        assert sensor.native_value is None

        sensor.wrote_state = False
        first, image = await _ring(manager, journal, 1, call_id="0a1b2c3d-7")
        # A visit without a description leaves the sensor as it is.
        assert sensor.wrote_state is False
        assert sensor.native_value is None
        sensor.wrote_state = False
        at = journal.records[first]["at"] + 4
        assert journal.set_description(first, "A courier with a parcel.", at)
        assert sensor.wrote_state is True
        assert sensor.native_value == "A courier with a parcel."
        attributes = sensor.extra_state_attributes
        assert attributes == {
            "visit_id": first, "call_id": "0a1b2c3d-7", "unit": None,
            "described_at": attributes["described_at"],
            "media_content_id": f"media-source://bticino_c300x/snapshot/one/{image}",
        }
        from homeassistant.util import dt as dt_util

        assert dt_util.parse_datetime(attributes["described_at"]).timestamp() == pytest.approx(at)

        # A newer ring keeps the sentence until it has one of its own.
        second, _ = await _ring(manager, journal, 2)
        assert sensor.extra_state_attributes["visit_id"] == first
        assert journal.set_description(second, "Two children.", journal.records[second]["at"] + 1)
        assert (sensor.native_value, sensor.extra_state_attributes["visit_id"]) == ("Two children.", second)

        # Another entry's journal is not this sensor's.
        sensor.wrote_state = False
        manager.hass.signals(SIGNAL_JOURNAL_CHANGED, "two")
        assert sensor.wrote_state is False

        # Retention takes the visits, and with them what was said about them.
        manager.entry.options["snapshot_retention_days"] = 1
        monkeypatch.setattr("custom_components.bticino_c300x.visitor_journal.time.time",
                            lambda: at + 3 * 86400)
        journal.prune()
        assert (sensor.native_value, sensor.extra_state_attributes) == (None, NOTHING)

    asyncio.run(run())


def test_the_sensor_keeps_its_sentence_while_the_station_is_unreachable(tmp_path, monkeypatch) -> None:
    _, _, sensor, _ = _lab(tmp_path, monkeypatch)
    sensor._entry.runtime_data.connection_state.available = False
    assert sensor.available is True


def test_after_a_restart_the_sensor_has_the_latest_described_visit_again(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        manager, journal, sensor, _ = _lab(tmp_path, monkeypatch)
        first, _ = await _ring(manager, journal, 1)
        second, image = await _ring(manager, journal, 2)
        third, _ = await _ring(manager, journal, 3)
        journal.set_description(second, "A neighbour.", journal.records[second]["at"] + 1)
        journal.set_description(first, "A courier.", journal.records[first]["at"] + 9)
        saved = journal._saved_payload()

        restored = manager.journal = VisitorJournal(manager.hass, manager.entry)
        restored.store = SimpleNamespace(async_load=AsyncMock(return_value=saved), async_delay_save=Mock())
        await restored.load()
        await sensor.async_added_to_hass()
        # The latest visit that has a description, not the one described last.
        assert sensor.native_value == "A neighbour."
        assert sensor.extra_state_attributes["visit_id"] == second
        assert sensor.extra_state_attributes["media_content_id"].endswith(f"/{image}")
        assert third in restored.records

    asyncio.run(run())


def test_without_a_journal_the_sensor_is_unknown(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        manager, _, sensor, _ = _lab(tmp_path, monkeypatch)
        manager.journal = None
        await sensor.async_added_to_hass()
        assert (sensor.native_value, sensor.extra_state_attributes) == (None, NOTHING)

    asyncio.run(run())


@pytest.mark.parametrize(("options", "created"), [
    ({}, False), ({"ai_instructions": "Who is it?"}, False), ({"ai_task_entity": "ai_task.local_vision"}, True),
])
def test_the_sensor_exists_only_while_an_entity_is_chosen(tmp_path, monkeypatch, options, created) -> None:
    async def run() -> None:
        manager, _, _, _ = _lab(tmp_path, monkeypatch)
        entry = manager.entry
        entry.options = options
        entry.runtime_data.api = SimpleNamespace()
        entities: list[Any] = []
        await sensor_platform.async_setup_entry(manager.hass, entry, entities.extend)
        assert any(isinstance(entity, C300XVisitorDescriptionSensor) for entity in entities) is created

    asyncio.run(run())


def test_turning_the_description_off_removes_the_sensor_from_the_registry(tmp_path, monkeypatch) -> None:
    import homeassistant.helpers.entity_registry as er

    from custom_components.bticino_c300x import runtime_manager

    manager, _, _, _ = _lab(tmp_path, monkeypatch)
    entry = manager.entry
    registered = {("sensor", DOMAIN, "c300x-0123456789ab_visitor_description"): "sensor.door_visitor_description",
                  ("sensor", DOMAIN, "c300x-0123456789ab_station_call_state"): "sensor.door_station_call_state"}
    removed: list[str] = []
    monkeypatch.setattr(er, "async_get", lambda _hass: SimpleNamespace(
        async_get_entity_id=lambda *key: registered.get(key), async_remove=removed.append,
        async_get=lambda _: SimpleNamespace(config_entry_id=entry.entry_id),
    ))
    manager.hass.states = SimpleNamespace(async_remove=lambda entity_id: None)

    runtime_manager._async_remove_unconfigured_ai_entities(manager.hass, entry)
    assert removed == []
    entry.options = {"ai_instructions": "Who is it?"}
    runtime_manager._async_remove_unconfigured_ai_entities(manager.hass, entry)
    assert removed == ["sensor.door_visitor_description"]
    # Without the station id no entity is built and none is looked up.
    del entry.data[CONF_STATION_ID]
    runtime_manager._async_remove_unconfigured_ai_entities(manager.hass, entry)
    assert removed == ["sensor.door_visitor_description"]
    source = __import__("inspect").getsource(runtime_manager.C300XRuntimeManager._async_prepare_runtime)
    assert "_async_remove_unconfigured_ai_entities(self.hass, self.entry)" in source


def test_the_station_camera_names_the_description_of_its_latest_image(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        manager, journal, _, _ = _lab(tmp_path, monkeypatch)
        visit, image = await _ring(manager, journal, 1)
        attributes = snapshot_attributes(manager.hass, manager.entry)
        assert (attributes["snapshot_latest"], attributes["snapshot_description"]) == (image, None)
        before = journal.media_descriptions()
        assert journal.media_descriptions() is before
        journal.set_description(visit, "A courier.", journal.records[visit]["at"] + 1)
        assert journal.media_descriptions() is not before
        assert snapshot_attributes(manager.hass, manager.entry)["snapshot_description"] == "A courier."
        # A later image that no visit owns has no description.
        await manager.save(jpeg((80, 32)), "view")
        attributes = snapshot_attributes(manager.hass, manager.entry)
        assert attributes["snapshot_latest"] != image and attributes["snapshot_description"] is None

    asyncio.run(run())

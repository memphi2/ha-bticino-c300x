"""A visitor image is described once per visit by the AI Task entity the user chose."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import homeassistant.components
import pytest
from homeassistant.exceptions import HomeAssistantError
from test_stream_snapshot_store import jpeg
from test_visitor_journal import event, fixture

from custom_components.bticino_c300x import visitor_ai
from custom_components.bticino_c300x import visitor_journal as journal_module
from custom_components.bticino_c300x.snapshot_identity import describe_snapshot
from custom_components.bticino_c300x.visitor_ai import (
    DEFAULT_INSTRUCTIONS,
    VisitorDescriber,
    description_text,
)
from custom_components.bticino_c300x.visitor_journal import (
    VisitorJournal,
    _validated_record,
    visit_id,
)

ENTITY = "ai_task.local_vision"


class Lab:
    """A journal with its describer and a stand-in for Home Assistant's AI Task."""

    def __init__(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, **options: Any) -> None:
        self.manager, self.journal = fixture(tmp_path, monkeypatch)
        self.entry = self.manager.entry
        self.entry.options.update(options)
        self.entry.async_create_background_task = (
            lambda _hass, work, _name: asyncio.get_running_loop().create_task(work)
        )
        self.manager.hass.config.language = "de"
        self.calls: list[dict[str, Any]] = []
        self.answer: Any = "A courier with a parcel."
        self.published = Mock()
        self.describer = VisitorDescriber(self.manager.hass, self.entry, self.journal, self.published)
        self.journal.on_snapshot = self.describer.snapshot_attached

        async def generate(_hass: Any, **kwargs: Any) -> Any:
            self.calls.append(kwargs)
            answer = self.answer
            if callable(answer):
                answer = await answer(kwargs)
            if isinstance(answer, BaseException):
                raise answer
            return SimpleNamespace(data=answer)

        stand_in = SimpleNamespace(async_generate_data=generate)
        monkeypatch.setitem(sys.modules, "homeassistant.components.ai_task", stand_in)
        monkeypatch.setattr(homeassistant.components, "ai_task", stand_in, raising=False)

    async def ring(self, sequence: int = 1) -> tuple[str, str]:
        """A ring whose image is stored and linked to its visit."""

        ring = event(sequence=sequence)
        self.journal.event(ring)
        item = await self.manager.save(jpeg((32 + sequence, 32)), f"ring-{sequence}")
        await self.journal.attach_snapshot(visit_id(ring.data), item.name, jpeg((32 + sequence, 32)))
        return visit_id(ring.data), item.name

    async def settle(self) -> None:
        await asyncio.gather(*self.describer.tasks, return_exceptions=True)


@pytest.mark.parametrize(("raw", "text"), [
    ("  A man\nwith a  parcel.\t", "A man with a parcel."),
    ("line\x00one\x1b[0m", "line one [0m"),
    ("", None), (" \n ", None), (None, None), (17, None), ({"text": "x"}, None),
    ("x" * 255, "x" * 255),
    ("word " * 100, ("word " * 100)[:254].rstrip() + "…"),
])
def test_a_description_is_one_bounded_line(raw: Any, text: str | None) -> None:
    assert description_text(raw) == text
    assert text is None or (len(text) <= 255 and description_text(text) == text)


def test_nothing_is_sent_while_no_entity_is_chosen(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_instructions="Describe the picture.")
        visit, _ = await lab.ring()
        assert not lab.describer.tasks and lab.calls == []
        assert "description" not in lab.journal.records[visit]
        lab.published.assert_not_called()

    asyncio.run(run())


def test_the_image_of_a_ring_is_described_and_kept_in_the_journal(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY)
        lab.answer = "  Ein Bote\nmit einem Paket.  "
        visit, image = await lab.ring()
        await lab.settle()

        assert lab.calls == [{
            "task_name": "Visitor description", "entity_id": ENTITY,
            "instructions": DEFAULT_INSTRUCTIONS.format(language="de"),
            "attachments": [{
                "media_content_id": f"media-source://bticino_c300x/snapshot/one/{image}",
                "media_content_type": "image/jpeg",
            }],
        }]
        assert 'language with the code "de"' in lab.calls[0]["instructions"]
        record = lab.journal.records[visit]
        assert record["description"] == "Ein Bote mit einem Paket."
        assert record["at"] <= record["described_at"]
        lab.published.assert_called_once_with()
        assert lab.journal.described() is record
        assert lab.journal.media_descriptions() == {image: "Ein Bote mit einem Paket."}
        assert lab.manager.description(image) == "Ein Bote mit einem Paket."
        assert lab.manager.description("other.jpg") is None

    asyncio.run(run())


def test_the_users_instructions_replace_the_built_in_ones(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY, ai_instructions="  Who is it?  ")
        await lab.ring()
        await lab.settle()
        assert lab.calls[0]["instructions"] == "Who is it?"

    asyncio.run(run())


def test_a_visit_is_described_once_even_when_its_image_is_linked_again(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY)
        lab.answer = HomeAssistantError("quota")
        visit, _ = await lab.ring()
        await lab.settle()
        lab.answer = "A neighbour."
        # A second image of the same visit, and the same one told again.
        item = await lab.manager.save(jpeg((48, 32)), "again")
        await lab.journal.attach_snapshot(visit, item.name, jpeg((48, 32)))
        lab.describer.snapshot_attached(visit)
        await lab.settle()
        assert len(lab.calls) == 1
        assert "description" not in lab.journal.records[visit]

        # The next ring is a visit of its own.
        second, _ = await lab.ring(2)
        await lab.settle()
        assert len(lab.calls) == 2 and lab.journal.records[second]["description"] == "A neighbour."

    asyncio.run(run())


@pytest.mark.parametrize(("answer", "cause"), [
    (HomeAssistantError("AI Task entity does not support attachments: secret prompt"), "refused:HomeAssistantError"),
    (RuntimeError("provider said: secret prompt"), "error:RuntimeError"),
    (KeyError("ai_task"), "ai_task_unavailable"),
    ("  \n ", "no_text"),
    ({"structured": True}, "no_text"),
])
def test_a_failure_stores_nothing_and_warns_once_per_cause(tmp_path, monkeypatch, caplog, answer, cause) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY, ai_instructions="secret prompt")
        lab.answer = answer
        with caplog.at_level(logging.DEBUG):
            first, _ = await lab.ring()
            await lab.settle()
            second, _ = await lab.ring(2)
            await lab.settle()
        assert len(lab.calls) == 2
        assert all("description" not in lab.journal.records[key] for key in (first, second))
        lab.published.assert_not_called()
        warnings = [record for record in caplog.records if record.name == visitor_ai.__name__]
        assert [record.getMessage() for record in warnings] == [
            f"C300X visitor image could not be described ({cause})",
        ]
        assert warnings[0].levelno == logging.WARNING and warnings[0].exc_info is None
        assert "secret prompt" not in caplog.text and ".jpg" not in caplog.text

        # After a description succeeded, the same cause is worth a warning again.
        lab.answer = "A cat."
        await lab.ring(3)
        await lab.settle()
        lab.answer = answer
        with caplog.at_level(logging.WARNING):
            await lab.ring(4)
            await lab.settle()
        assert len([record for record in caplog.records if record.name == visitor_ai.__name__]) == 2

    asyncio.run(run())


def test_a_slow_entity_is_given_up_after_the_time_limit(tmp_path, monkeypatch, caplog) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY)
        monkeypatch.setattr(visitor_ai, "DESCRIBE_TIMEOUT", 0.01)
        cancelled = []

        async def never(_call: Any) -> str:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
            return "late"

        lab.answer = never
        visit, _ = await lab.ring()
        await lab.settle()
        assert cancelled == [True] and "description" not in lab.journal.records[visit]
        assert "could not be described (timeout)" in caplog.text

    asyncio.run(run())


def test_the_ring_does_not_wait_and_a_newer_ring_keeps_the_older_result(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY)
        release = asyncio.Event()
        images: list[str] = []

        async def slow(call: dict[str, Any]) -> str:
            await release.wait()
            return f"Visitor {images.index(call['attachments'][0]['media_content_id'].rsplit('/', 1)[1]) + 1}."

        lab.answer = slow
        first, image = await lab.ring()
        images.append(image)
        # The image is linked and the capture went on; the entity is still asked.
        assert lab.journal.records[first]["snapshot"] is not None and len(lab.describer.tasks) == 1
        second, image = await lab.ring(2)
        images.append(image)
        assert lab.journal.active == second and len(lab.describer.tasks) == 2
        release.set()
        await lab.settle()
        assert lab.journal.records[first]["description"] == "Visitor 1."
        assert lab.journal.records[second]["description"] == "Visitor 2."
        # The sensor names the latest visit, whatever the order of the answers.
        assert lab.journal.described() is lab.journal.records[second]

    asyncio.run(run())


def test_an_unload_cancels_a_running_description_and_stores_nothing(tmp_path, monkeypatch, caplog) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY)
        lab.manager.describer = lab.describer
        started = asyncio.Event()

        async def hang(_call: Any) -> str:
            started.set()
            await asyncio.Event().wait()
            return "never"

        lab.answer = hang
        visit, _ = await lab.ring()
        await started.wait()
        task = next(iter(lab.describer.tasks))
        await lab.manager.async_shutdown()
        assert task.cancelled() and not lab.describer.tasks
        assert "description" not in lab.journal.records[visit]
        lab.published.assert_not_called()
        assert "could not be described" not in caplog.text
        # A closed describer starts nothing.
        lab.describer._visits.clear()
        lab.describer.snapshot_attached(visit)
        assert not lab.describer.tasks

    asyncio.run(run())


def test_an_answer_that_arrives_after_the_unload_is_dropped(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity=ENTITY)

        async def closing(_call: Any) -> str:
            lab.journal.close()
            return "Too late."

        lab.answer = closing
        visit, _ = await lab.ring()
        await lab.settle()
        assert "description" not in lab.journal.records[visit]
        lab.published.assert_not_called()

    asyncio.run(run())


def test_the_journal_keeps_only_a_valid_description(tmp_path, monkeypatch) -> None:
    _, journal = fixture(tmp_path, monkeypatch)
    ring = event()
    journal.event(ring)
    key = visit_id(ring.data)
    at = journal.records[key]["at"]
    journal.store.async_delay_save.reset_mock()
    for text, when in (("two\nlines", at + 1), ("x" * 256, at + 1), ("", at + 1), ("early", at - 1)):
        assert journal.set_description(key, text, when) is False
    assert journal.set_description("0" * 32, "unknown visit", at + 1) is False
    assert "description" not in journal.records[key]
    journal.store.async_delay_save.assert_not_called()
    # Nothing a text can be made of is no description either; it would
    # otherwise be stored as one and saved.
    for nothing in (None, 7):
        assert journal.set_description(key, nothing, at + 1) is False
    assert "description" not in journal.records[key]
    journal.store.async_delay_save.assert_not_called()
    assert journal.set_description(key, "A courier.", at + 1) is True
    journal.store.async_delay_save.assert_called_once()
    journal.close()
    assert journal.set_description(key, "After the unload.", at + 2) is False
    assert journal.records[key]["description"] == "A courier."


def test_a_description_survives_a_restart_and_a_damaged_one_is_dropped(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        manager, journal = fixture(tmp_path, monkeypatch)
        rings = [event(sequence=number) for number in range(1, 7)]
        for ring in rings:
            journal.event(ring)
        keys = [visit_id(ring.data) for ring in rings]
        for key in keys:
            assert journal.set_description(key, "A courier with a parcel.", journal.records[key]["at"] + 3)
        saved = json.loads(json.dumps(journal._saved_payload()))
        damaged = {
            keys[1]: {"description": "two\nlines"}, keys[2]: {"description": "x" * 256},
            keys[3]: {"described_at": "soon"}, keys[4]: {"described_at": 1.0},
            keys[5]: {"description": 7},
        }
        for record in saved["visits"]:
            record.update(damaged.get(record["id"], {}))

        restored = VisitorJournal(manager.hass, manager.entry)
        restored.store = SimpleNamespace(async_load=AsyncMock(return_value=saved), async_delay_save=Mock())
        await restored.load()
        assert set(restored.records) == set(keys)
        assert restored.records[keys[0]] == journal.records[keys[0]]
        assert restored.described() == journal.records[keys[0]]
        for key in keys[1:]:
            # The visit stays; only what was said about it is gone, both fields.
            assert "description" not in restored.records[key] and "described_at" not in restored.records[key]
        assert restored.active is None

    asyncio.run(run())


def test_a_restored_record_without_a_description_has_neither_field() -> None:
    ring = event()
    raw = {"id": visit_id(ring.data), "at": journal_module.time.time() - 5,
           "source": ring.data["source_event_id"], "described_at": journal_module.time.time()}
    assert {"description", "described_at"}.isdisjoint(_validated_record(raw) or {"description": 1})


def test_descriptions_count_toward_the_size_limit(tmp_path, monkeypatch) -> None:
    _, journal = fixture(tmp_path, monkeypatch)
    for number in range(1, 9):
        ring = event(sequence=number)
        journal.event(ring)
    plain = len(json.dumps(journal._saved_payload()))
    monkeypatch.setattr(journal_module, "MAX_JOURNAL_BYTES", plain + 300)
    newest = visit_id(event(sequence=8).data)
    for record in list(journal.records.values()):
        journal.set_description(record["id"], "d" * 255, record["at"] + 1)
    payload = journal._saved_payload()
    assert len(json.dumps(payload)) <= plain + 300
    # The oldest visits made room; the newest keeps its description.
    assert 0 < len(payload["visits"]) < 8
    assert journal.records[newest]["description"] == "d" * 255


def test_a_capture_that_stores_its_image_starts_the_description(tmp_path, monkeypatch) -> None:
    from test_stream_snapshot_capture import drain, setup

    async def run() -> None:
        manager = setup(tmp_path, monkeypatch)
        manager.hass.bus.async_fire = Mock()
        journal = manager.journal = VisitorJournal(manager.hass, manager.entry)
        journal.store = SimpleNamespace(async_delay_save=Mock())
        started: list[str] = []
        journal.on_snapshot = started.append
        ring = event()
        journal.event(ring)
        manager.capture._event(ring)
        await drain(manager)
        assert started == [visit_id(ring.data)]
        # A completion that is not the active visit's links nothing and tells nobody.
        journal.event(event(sequence=2))
        await journal.attach_snapshot(visit_id(ring.data), manager.latest.name, manager.image)
        assert started == [visit_id(ring.data)]
        assert describe_snapshot(manager.hass, "one", manager.latest.name, manager.image, 14)
        manager.close()

    asyncio.run(run())


def test_home_assistants_ai_task_gets_the_stored_image_of_the_visit(tmp_path, monkeypatch) -> None:
    """Home Assistant's own AI Task, attachment handling and media source; only the entity is a stand-in."""

    from homeassistant.components import ai_task
    from homeassistant.components.ai_task.const import (
        DATA_COMPONENT,
        DATA_PREFERENCES,
        AITaskEntityFeature,
    )
    from homeassistant.components.media_source.const import DATA_MEDIA_SOURCE_PLATFORMS
    from homeassistant.core import HomeAssistant

    from custom_components.bticino_c300x import snapshots
    from custom_components.bticino_c300x.const import DATA_STREAM_SNAPSHOTS, DOMAIN
    from custom_components.bticino_c300x.media_source import C300XStoredMediaSource

    monkeypatch.setitem(sys.modules, "homeassistant.components.ai_task", ai_task)
    monkeypatch.setattr(homeassistant.components, "ai_task", ai_task, raising=False)

    async def run() -> None:
        hass = HomeAssistant(str(tmp_path))
        hass.config.media_dirs = {"local": str(tmp_path / "media")}
        hass.config.language = "it"
        hass.config.top_level_components.add("media_source")
        seen: list[Any] = []

        class Entity:
            supported_features = AITaskEntityFeature.GENERATE_DATA | AITaskEntityFeature.SUPPORT_ATTACHMENTS

            async def internal_async_generate_data(self, session: Any, task: Any, _context: Any) -> Any:
                [attachment] = task.attachments
                content = await hass.async_add_executor_job(attachment.path.read_bytes)
                seen.append((task.name, task.instructions, attachment.mime_type, content))
                return ai_task.GenDataTaskResult(conversation_id=session.conversation_id, data="Un corriere.")

        entities = {ENTITY: Entity(), "ai_task.text_only": SimpleNamespace(
            supported_features=AITaskEntityFeature.GENERATE_DATA,
        )}
        hass.data[DATA_COMPONENT] = SimpleNamespace(get_entity=entities.get)
        # Home Assistant 2026.12 reads the preferred entity before it looks the entity up.
        hass.data[DATA_PREFERENCES] = SimpleNamespace(gen_data_entity_id=None)
        source = C300XStoredMediaSource(hass)
        hass.data[DATA_MEDIA_SOURCE_PLATFORMS] = SimpleNamespace(
            async_get_platform=AsyncMock(side_effect=lambda domain: source if domain == DOMAIN else None),
        )
        entry = SimpleNamespace(
            entry_id="one", data={}, options={"ai_task_entity": ENTITY},
            async_create_background_task=lambda _hass, work, _name: asyncio.get_running_loop().create_task(work),
        )
        try:
            manager = snapshots.StreamSnapshots(hass, entry)
            journal = manager.journal = VisitorJournal(hass, entry)
            hass.data[DOMAIN] = {DATA_STREAM_SNAPSHOTS: {"one": manager}}
            published = Mock()
            describer = manager.describer = VisitorDescriber(hass, entry, journal, published)
            journal.on_snapshot = describer.snapshot_attached

            async def ring(sequence: int) -> str:
                ring = event(sequence=sequence)
                journal.event(ring)
                picture = jpeg((32 + sequence, 32))
                item = await manager.save(picture, f"ring-{sequence}")
                await journal.attach_snapshot(visit_id(ring.data), item.name, picture)
                await asyncio.gather(*describer.tasks)
                return visit_id(ring.data)

            first = await ring(1)
            assert seen == [("Visitor description", DEFAULT_INSTRUCTIONS.format(language="it"),
                             "image/jpeg", jpeg((33, 32)))]
            assert journal.records[first]["description"] == "Un corriere."
            published.assert_called_once_with()

            # An entity that takes no pictures is refused by Home Assistant; nothing is stored.
            entry.options = {"ai_task_entity": "ai_task.text_only"}
            second = await ring(2)
            # Images switched off: the media source refuses, the entity never sees a picture.
            entry.options = {"ai_task_entity": ENTITY}
            original = manager.image_shown
            manager.image_shown = lambda _name: False  # type: ignore[method-assign]
            third = await ring(3)
            manager.image_shown = original  # type: ignore[method-assign]
            assert len(seen) == 1
            assert all("description" not in journal.records[key] for key in (second, third))
            await manager.async_shutdown()
            await hass.async_block_till_done()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())

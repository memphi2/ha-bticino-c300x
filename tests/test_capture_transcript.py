"""What a visitor says in a ring recording is transcribed once and kept with the visit."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import pytest
from test_stt_transcribe import write_wav
from test_visitor_journal import event, fixture

from custom_components.bticino_c300x import capture_transcript
from custom_components.bticino_c300x.capture_transcript import (
    RingTranscriber,
    async_with_transcript,
)
from custom_components.bticino_c300x.const import DATA_STREAM_SNAPSHOTS, DOMAIN
from custom_components.bticino_c300x.stt_transcribe import TranscriptionFailed
from custom_components.bticino_c300x.visitor_journal import (
    VisitorJournal,
    _validated_record,
    visit_id,
)

ENTITY = "stt.faster_whisper"


class Lab:
    """A journal with its transcriber and a stand-in for the speech-to-text entity."""

    def __init__(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch, **options: Any) -> None:
        self.tmp_path = tmp_path
        self.manager, self.journal = fixture(tmp_path, monkeypatch)
        self.hass, self.entry = self.manager.hass, self.manager.entry
        self.entry.options.update(options)
        self.entry.async_create_background_task = (
            lambda _hass, work, _name: asyncio.get_running_loop().create_task(work)
        )
        self.calls: list[tuple[str, bytes]] = []
        self.answer: Any = "Paket für Sie."
        self.transcriber = self.manager.transcriber = RingTranscriber(self.hass, self.entry, self.journal)
        self.hass.data.setdefault(DOMAIN, {}).setdefault(DATA_STREAM_SNAPSHOTS, {})[self.entry.entry_id] = self.manager

        async def transcribe(_hass: Any, entity: str, pcm: bytes) -> str | None:
            self.calls.append((entity, pcm))
            answer = self.answer
            if callable(answer):
                answer = await answer()
            if isinstance(answer, BaseException):
                raise answer
            return answer

        monkeypatch.setattr(capture_transcript, "async_transcribe_pcm", transcribe)

    async def capture(self, number: int = 1, *, visit: str | None = None, mode: str = "ring",
                      audio: bool = True) -> dict[str, Any]:
        """The result of a finished capture, linked to its visit as the capture does."""

        capture_id = f"{number:032x}"
        work = self.tmp_path / "c300x" / "captures" / capture_id
        work.mkdir(parents=True)
        clip = self.tmp_path / "media" / "c300x" / f"doorbell_20261116_120000_{capture_id}.mp4"
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"clip %d" % number)
        metadata: dict[str, Any] = {
            "capture_id": capture_id, "capture_mode": mode, "entry_id": self.entry.entry_id,
            "output_path": str(clip), "metadata_path": str(work / "latest.capture.json"),
            "captured_at": time.time(), "include_audio": audio,
        }
        if audio:
            metadata["raw_wav_path"] = str(work / "latest.raw.wav")
            write_wav(work / "latest.raw.wav", seconds=0.01 * number)
        (work / "latest.capture.json").write_text(json.dumps(metadata), encoding="utf-8")
        await self.journal.attach_clip(visit, metadata)
        return metadata

    def ring(self, sequence: int = 1) -> str:
        ring = event(sequence=sequence)
        self.journal.event(ring)
        return visit_id(ring.data)

    async def settle(self) -> None:
        await asyncio.gather(*self.transcriber.tasks, return_exceptions=True)


def stored(metadata: dict[str, Any]) -> dict[str, Any]:
    return json.loads(Path(metadata["metadata_path"]).read_text(encoding="utf-8"))


def remove(path: str | Path) -> None:
    Path(path).unlink()


def replace_metadata(metadata: dict[str, Any], content: dict[str, Any]) -> None:
    Path(metadata["metadata_path"]).write_text(json.dumps(content), encoding="utf-8")


def test_no_sound_is_sent_while_no_entity_is_chosen(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, ai_task_entity="ai_task.vision")
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)

        assert await async_with_transcript(lab.hass, lab.entry, metadata) is metadata
        assert not lab.transcriber.tasks and lab.calls == []
        assert "transcript" not in lab.journal.records[visit] and stored(metadata) == metadata

    asyncio.run(run())


def test_a_ring_recording_is_transcribed_for_the_caller_the_journal_and_the_metadata(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)
        before = time.time()

        result = await async_with_transcript(lab.hass, lab.entry, metadata)

        assert lab.calls == [(ENTITY, b"\x01\x02" * 160)]
        assert result == {**metadata, "transcript": "Paket für Sie.", "transcribed_at": result["transcribed_at"]}
        assert before <= result["transcribed_at"] <= time.time()
        # The metadata file of the recording says the same, and nothing else changed in it.
        assert stored(metadata) == result
        record = lab.journal.records[visit]
        assert (record["transcript"], record["transcribed_at"]) == ("Paket für Sie.", result["transcribed_at"])
        assert lab.journal.media_transcripts() == {Path(metadata["output_path"]).name: "Paket für Sie."}
        assert lab.journal.clip_visit(Path(metadata["output_path"]).name) == visit
        assert lab.journal.clip_visit("doorbell_20261116_120000_" + "f" * 32 + ".mp4") is None
        assert not lab.transcriber.tasks

    asyncio.run(run())


def test_a_recording_is_transcribed_once(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        metadata = await lab.capture(visit=lab.ring())

        result = await async_with_transcript(lab.hass, lab.entry, metadata)
        # A result that already says what was said is not sent again.
        assert await async_with_transcript(lab.hass, lab.entry, result) is result
        assert lab.transcriber.start(stored(metadata)) is None
        assert len(lab.calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize("change", [
    {"capture_mode": "on_demand"}, {"entry_id": "two"}, {"raw_wav_path": ""}, {"raw_wav_path": None},
    {"capture_id": None},
])
def test_only_a_ring_recording_of_this_entry_with_sound_is_transcribed(tmp_path, monkeypatch, change) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        metadata = {**await lab.capture(visit=lab.ring()), **change}
        assert await async_with_transcript(lab.hass, lab.entry, metadata) is metadata
        silent = await lab.capture(2, audio=False)
        assert await async_with_transcript(lab.hass, lab.entry, silent) is silent
        assert lab.calls == [] and not lab.transcriber.tasks

    asyncio.run(run())


def test_a_recording_without_a_visit_is_transcribed_for_its_caller_only(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        visit = lab.ring()
        metadata = await lab.capture(visit=None)

        result = await async_with_transcript(lab.hass, lab.entry, metadata)

        assert result["transcript"] == "Paket für Sie." and stored(metadata) == result
        assert "transcript" not in lab.journal.records[visit] and lab.journal.media_transcripts() == {}

        # Without a readable journal the caller still gets the text.
        lab.transcriber.journal = None
        other = await lab.capture(2, visit=visit)
        assert (await async_with_transcript(lab.hass, lab.entry, other))["transcript"] == "Paket für Sie."

    asyncio.run(run())


def test_nobody_spoke_keeps_nothing(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        lab.answer = None
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)

        assert await async_with_transcript(lab.hass, lab.entry, metadata) is metadata
        assert len(lab.calls) == 1 and stored(metadata) == metadata
        assert "transcript" not in lab.journal.records[visit]

    asyncio.run(run())


@pytest.mark.parametrize("cause", ["timeout", "entity_missing", "language_unsupported", "error:RuntimeError"])
def test_a_failure_stores_nothing_and_warns_once_per_cause(tmp_path, monkeypatch, caplog, cause) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        lab.answer = TranscriptionFailed(cause)
        with caplog.at_level(logging.DEBUG):
            first = lab.ring()
            one = await lab.capture(visit=first)
            assert await async_with_transcript(lab.hass, lab.entry, one) is one
            second = lab.ring(2)
            two = await lab.capture(2, visit=second)
            assert await async_with_transcript(lab.hass, lab.entry, two) is two
        assert len(lab.calls) == 2
        assert all("transcript" not in lab.journal.records[key] for key in (first, second))
        assert stored(one) == one and stored(two) == two
        warnings = [record for record in caplog.records if record.name == capture_transcript.__name__]
        assert [record.getMessage() for record in warnings] == [
            f"C300X ring recording could not be transcribed ({cause})",
        ]
        assert warnings[0].levelno == logging.WARNING and warnings[0].exc_info is None
        assert ".wav" not in caplog.text and str(tmp_path) not in caplog.text

        # After a transcription succeeded, the same cause is worth a warning again.
        lab.answer = "Hallo."
        await async_with_transcript(lab.hass, lab.entry, await lab.capture(3, visit=lab.ring(3)))
        lab.answer = TranscriptionFailed(cause)
        await async_with_transcript(lab.hass, lab.entry, await lab.capture(4, visit=lab.ring(4)))
        assert len([record for record in caplog.records if record.name == capture_transcript.__name__]) == 2

    asyncio.run(run())


def test_sound_that_cannot_be_read_is_a_failure_and_asks_nobody(tmp_path, monkeypatch, caplog) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        metadata = await lab.capture(visit=lab.ring())
        remove(metadata["raw_wav_path"])
        assert await async_with_transcript(lab.hass, lab.entry, metadata) is metadata
        assert lab.calls == [] and "could not be transcribed (audio_unreadable)" in caplog.text

    asyncio.run(run())


def test_a_caller_that_stops_waiting_does_not_stop_the_transcription(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        release = asyncio.Event()

        async def slow() -> str:
            await release.wait()
            return "Ich bin es."

        lab.answer = slow
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)
        caller = asyncio.create_task(async_with_transcript(lab.hass, lab.entry, metadata))
        await asyncio.sleep(0.01)
        assert len(lab.transcriber.tasks) == 1 and not caller.done()
        # A newer ring comes in and the caller gives up; the older visit keeps its text.
        newer = lab.ring(2)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert len(lab.transcriber.tasks) == 1
        release.set()
        await lab.settle()
        assert lab.journal.records[visit]["transcript"] == "Ich bin es."
        assert "transcript" not in lab.journal.records[newer]
        assert stored(metadata)["transcript"] == "Ich bin es."

    asyncio.run(run())


def test_an_unload_cancels_a_running_transcription_and_stores_nothing(tmp_path, monkeypatch, caplog) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        started = asyncio.Event()

        async def hang() -> str:
            started.set()
            await asyncio.Event().wait()
            return "late"

        lab.answer = hang
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)
        caller = asyncio.create_task(async_with_transcript(lab.hass, lab.entry, metadata))
        await started.wait()
        lab.manager.close()
        # The capture itself succeeded: its caller gets the result without a transcript.
        assert await caller is metadata
        assert lab.transcriber.closed and not lab.transcriber.tasks
        assert "transcript" not in lab.journal.records[visit] and stored(metadata) == metadata
        assert lab.transcriber.start(metadata) is None
        assert "could not be transcribed" not in caplog.text

    asyncio.run(run())


def test_the_text_of_a_replaced_recording_does_not_stay_with_the_new_one(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        release = asyncio.Event()

        async def slow() -> str:
            await release.wait()
            return "Erste Aufnahme."

        visit = lab.ring()
        first = await lab.capture(visit=visit)
        assert (await async_with_transcript(lab.hass, lab.entry, first))["transcript"] == "Paket für Sie."
        # While the visit is the active call, a newer recording replaces the first.
        second = await lab.capture(2, visit=visit)
        record = lab.journal.records[visit]
        assert record["clip"]["name"] == Path(second["output_path"]).name
        assert "transcript" not in record and "transcribed_at" not in record

        # A late answer about a replaced recording reaches its caller, not the visit.
        lab.answer = slow
        late = asyncio.create_task(async_with_transcript(lab.hass, lab.entry, second))
        await asyncio.sleep(0.01)
        third = await lab.capture(3, visit=visit)
        release.set()
        assert (await late)["transcript"] == "Erste Aufnahme."
        assert "transcript" not in lab.journal.records[visit]
        lab.answer = "Dritte Aufnahme."
        await async_with_transcript(lab.hass, lab.entry, third)
        assert lab.journal.media_transcripts() == {Path(third["output_path"]).name: "Dritte Aufnahme."}

    asyncio.run(run())


def test_metadata_of_another_recording_is_left_alone(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)
        other = {**metadata, "capture_id": "9" * 32}
        replace_metadata(metadata, other)

        result = await async_with_transcript(lab.hass, lab.entry, metadata)

        assert result["transcript"] == "Paket für Sie." and stored(metadata) == other
        assert lab.journal.records[visit]["transcript"] == "Paket für Sie."
        remove(metadata["metadata_path"])
        again = await lab.capture(2, visit=lab.ring(2))
        remove(again["metadata_path"])
        assert (await async_with_transcript(lab.hass, lab.entry, again))["transcript"] == "Paket für Sie."

    asyncio.run(run())


def test_the_journal_accepts_only_a_bounded_line_for_a_visit_with_a_recording(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch)
        visit = lab.ring()
        record = lab.journal.records[visit]
        now = time.time()
        # No recording yet: there is nothing a transcript could belong to.
        assert not lab.journal.set_transcript(visit, "Hallo.", now)
        await lab.capture(visit=visit)
        for text in ("", "  padded ", "two\nlines", "x" * 501, None, 7):
            assert not lab.journal.set_transcript(visit, text, now)
        assert not lab.journal.set_transcript("0" * 32, "Hallo.", now)
        assert not lab.journal.set_transcript(visit, "Hallo.", record["at"] - 1)
        assert "transcript" not in record
        saves = lab.journal.store.async_delay_save.call_count
        assert lab.journal.set_transcript(visit, "x" * 500, now)
        assert lab.journal.store.async_delay_save.call_count == saves + 1
        lab.journal.close()
        assert not lab.journal.set_transcript(visit, "Later.", now)

    asyncio.run(run())


def test_a_transcript_survives_a_restart_and_is_validated_when_loaded(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        visit = lab.ring()
        metadata = await lab.capture(visit=visit)
        await async_with_transcript(lab.hass, lab.entry, metadata)
        saved = json.loads(json.dumps(lab.journal._payload()))
        record = saved["visits"][0]
        assert record["transcript"] == "Paket für Sie."

        restarted = VisitorJournal(lab.hass, lab.entry)
        restarted.store = type(lab.journal.store)(**{**vars(lab.journal.store)})
        restarted.store.async_load.return_value = saved
        await restarted.load()
        assert restarted.records[visit]["transcript"] == "Paket für Sie."
        assert restarted.media_transcripts() == lab.journal.media_transcripts()
        # Known after the restart: the recording is not sent again.
        lab.transcriber.journal = restarted
        assert lab.transcriber.start(stored(metadata)) is None and len(lab.calls) == 1

        for change in (
            {"transcript": "x" * 501}, {"transcript": "two\nlines"}, {"transcript": 7}, {"transcript": ""},
            {"transcribed_at": None}, {"transcribed_at": "now"}, {"transcribed_at": True},
            {"transcribed_at": record["at"] - 1}, {"transcribed_at": time.time() + 2 * 86400 + 60},
            {"clip": None}, {"clip": {"name": "other.mp4"}},
        ):
            loaded = _validated_record({**record, **change})
            assert loaded is not None and "transcript" not in loaded and "transcribed_at" not in loaded
        plain = _validated_record({key: value for key, value in record.items()
                                   if key not in {"transcript", "transcribed_at"}})
        assert plain is not None and "transcript" not in plain

    asyncio.run(run())


def test_transcripts_keep_the_journal_within_its_size(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        from custom_components.bticino_c300x import visitor_journal as journal_module

        lab = Lab(tmp_path, monkeypatch, stt_entity=ENTITY)
        lab.answer = "ä" * 500
        limit = 12000
        monkeypatch.setattr(journal_module, "MAX_JOURNAL_BYTES", limit)
        for number in range(1, 9):
            await async_with_transcript(lab.hass, lab.entry, await lab.capture(number, visit=lab.ring(number)))
        save = lab.journal.store.async_delay_save.call_args[0][0]
        payload = save()
        assert len(json.dumps(payload)) <= limit
        # The newest visits keep their text; the oldest went first.
        assert 0 < len(payload["visits"]) < 8
        assert payload["visits"][-1]["transcript"] == "ä" * 500

    asyncio.run(run())

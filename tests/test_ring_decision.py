"""The phrase decision reads the transcript the capture kept in its metadata file."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bticino_c300x import ring_decision as ring_decision_module
from custom_components.bticino_c300x.ring_decision import (
    _capture_guardrail_result,
    _capture_is_stale,
    _phrase_match,
    _ring_capture_metadata_path,
    _ring_decision_path,
    _used_captures_path,
    async_evaluate_ring_analysis,
    async_mark_ring_capture_used,
)


async def _to_thread_inline(func, /, *args, **kwargs):  # noqa: ANN001
    return func(*args, **kwargs)


class _FakeConfig:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, *parts: str) -> str:
        return str(self.root.joinpath(*parts))


class _FakeHass:
    def __init__(self, root: Path) -> None:
        self.config = _FakeConfig(root)
        self.executor_jobs: list[str] = []

    async def async_add_executor_job(self, func, *args):  # noqa: ANN001, ANN002, ANN202
        self.executor_jobs.append(getattr(func, "__name__", str(func)))
        return func(*args)


def _capture(root: Path, capture_id: str = "capture-1", *, latest: bool = True, **changes: Any) -> Path:
    """A capture's metadata file as the capture and its transcription leave it."""

    work = root / "media" / "c300x" / "captures" / capture_id
    work.mkdir(parents=True, exist_ok=True)
    path = work / "latest.capture.json"
    payload = {
        "capture_id": capture_id, "created_at": datetime.now(UTC).isoformat(),
        "raw_wav_path": str(work / "latest.raw.wav"), "entry_id": "entry-1", "capture_mode": "ring",
        "call_id": "00000001-1", "unit_id": "20", "press_seq": 1,
        "transcript": "Open the door", "transcribed_at": 1.0, **changes,
    }
    path.write_text(json.dumps({key: value for key, value in payload.items() if value is not None}),
                    encoding="utf-8")
    if latest:
        alias = root / "media" / "c300x" / "latest.capture.json"
        alias.unlink(missing_ok=True)
        alias.symlink_to(path)
    return path


def _decision(root: Path) -> dict[str, Any]:
    return json.loads((root / "media" / "c300x" / "analysis" / "decision.json").read_text(encoding="utf-8"))


def _evaluate(hass: Any, root: Path, **options: Any) -> Any:
    options.setdefault("expected_phrase", "open the door")
    options.setdefault("decision_path", str(root / "media" / "c300x" / "analysis" / "decision.json"))
    return asyncio.run(async_evaluate_ring_analysis(hass, **options))


@pytest.mark.parametrize(("transcript", "phrase", "matched"), [
    ("Open the door", "open the door", True),
    ("  open THE door ", " Open the door  ", True),
    ("Straße", "STRASSE", True),
    # A speech-to-text entity writes punctuation nobody said.
    ("Open the door.", "open the door", True),
    ("Open, the door!", "Open the door", True),
    ("«Sesam, öffne dich!»", "sesam öffne dich", True),
    ("¿Abre la puerta?", "abre la puerta", True),
    ("Open  the\tdoor …", "open the door", True),
    ("It’s me", "it's me", True),
    ("open-sesame", "Open sesame", True),
    ("open the door", "Open the door.", True),
    # Still the whole transcript: words are never searched or joined.
    ("Open the door. Please.", "open the door", False),
    ("Please, open the door.", "open the door", False),
    ("openthedoor", "open the door", False),
    ("open the doors.", "open the door", False),
    ("...", "...", False), ("?!", "", False), ("open", "!", False),
    ("open the door please", "open the door", False),
    ("open", "open the door", False),
    ("", "", False), ("open", "", False), ("open", None, False), ("", "open", False),
])
def test_the_whole_transcript_must_be_the_phrase(transcript: str, phrase: str | None, matched: bool) -> None:
    assert _phrase_match(transcript, phrase) is matched


def test_defaults_are_the_latest_capture_and_the_analysis_directory(tmp_path: Path) -> None:
    hass = SimpleNamespace(config=_FakeConfig(tmp_path))
    capture = _capture(tmp_path)

    media = tmp_path / "media" / "c300x"
    assert _ring_decision_path(hass, None) == media / "analysis" / "decision.json"
    assert _used_captures_path(hass) == media / "analysis" / "used_captures.json"
    # The latest pointer and the run's own file are the same recording.
    assert _ring_capture_metadata_path(hass, None) == capture
    assert _ring_capture_metadata_path(hass, str(capture)) == capture
    decision = tmp_path / "media" / "c300x" / "analysis" / "decision.json"
    assert _ring_decision_path(hass, str(decision)) == decision


def test_capture_and_decision_paths_reject_invalid_targets(tmp_path: Path) -> None:
    hass = SimpleNamespace(config=_FakeConfig(tmp_path))
    capture = _capture(tmp_path)
    (capture.parent / "notes.json").write_text("{}", encoding="utf-8")

    with pytest.raises(HomeAssistantError, match="must be a capture JSON file"):
        _ring_capture_metadata_path(hass, str(capture.parent / "notes.json"))
    with pytest.raises(HomeAssistantError, match="does not exist"):
        _ring_capture_metadata_path(hass, str(capture.parent / "other.capture.json"))
    with pytest.raises(HomeAssistantError, match="paths must be below"):
        _ring_capture_metadata_path(hass, str(tmp_path / "outside.capture.json"))
    with pytest.raises(HomeAssistantError, match="must be a JSON file"):
        _ring_decision_path(hass, str(tmp_path / "media" / "c300x" / "decision.txt"))
    with pytest.raises(HomeAssistantError, match="paths must be below"):
        _ring_decision_path(hass, str(tmp_path / "decision.json"))


def test_the_transcript_of_the_latest_capture_decides_and_the_decision_is_written(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    capture = _capture(tmp_path)

    evaluated = _evaluate(hass, tmp_path)

    assert (evaluated.matched, evaluated.phrase_match) == (True, True)
    assert evaluated.decision_path == tmp_path / "media" / "c300x" / "analysis" / "decision.json"
    assert (evaluated.capture_id, evaluated.capture_entry_id, evaluated.capture_mode) == (
        "capture-1", "entry-1", "ring",
    )
    assert (evaluated.capture_call_id, evaluated.capture_unit_id, evaluated.capture_press_seq) == (
        "00000001-1", "20", 1,
    )
    payload = _decision(tmp_path)
    assert payload.pop("created_at")
    assert payload == {
        "matched": True, "phrase_match": True, "capture_guardrails_ok": True,
        "capture_guardrail_reasons": [], "capture_id": "capture-1", "capture_path": str(capture),
        "capture_entry_id": "entry-1", "expected_phrase": "open the door", "transcript": "Open the door",
    }
    # Files are read and written in executor jobs.
    assert hass.executor_jobs == ["_check", "_write"]


def test_another_phrase_does_not_match_a_good_capture(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    _capture(tmp_path)

    evaluated = _evaluate(hass, tmp_path, expected_phrase="let me in")

    assert (evaluated.matched, evaluated.phrase_match) == (False, False)
    payload = _decision(tmp_path)
    assert payload["capture_guardrails_ok"] is True and payload["transcript"] == "Open the door"


def test_a_named_capture_is_used_instead_of_the_latest(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    older = _capture(tmp_path, "capture-1")
    _capture(tmp_path, "capture-2", transcript="Good morning")

    assert _evaluate(hass, tmp_path).matched is False
    evaluated = _evaluate(hass, tmp_path, capture_path=str(older))
    assert evaluated.matched is True and evaluated.capture_id == "capture-1"


@pytest.mark.parametrize("transcript", [None, "", "   ", 7, {"text": "open the door"}])
def test_a_capture_without_a_transcript_never_matches(tmp_path: Path, transcript: Any) -> None:
    """No speech-to-text entity is chosen, it failed, or nobody spoke."""

    hass = _FakeHass(tmp_path)
    _capture(tmp_path, transcript=transcript)

    evaluated = _evaluate(hass, tmp_path)

    assert (evaluated.matched, evaluated.phrase_match) == (False, False)
    payload = _decision(tmp_path)
    assert payload["capture_guardrail_reasons"] == ["capture_not_transcribed"]
    assert payload["transcript"] == ""


def test_a_fresh_capture_is_consumed_once(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    _capture(tmp_path)

    first = _evaluate(hass, tmp_path, consume_on_match=True)
    second = _evaluate(hass, tmp_path, consume_on_match=True)

    assert first.matched is True
    assert (second.matched, second.phrase_match) == (False, True)
    payload = _decision(tmp_path)
    assert payload["capture_guardrails_ok"] is False
    assert payload["capture_guardrail_reasons"] == ["capture_already_used"]
    used = tmp_path / "media" / "c300x" / "analysis" / "used_captures.json"
    assert "capture-1" in json.loads(used.read_text(encoding="utf-8"))["captures"]


def test_evaluating_without_consuming_leaves_the_capture_usable(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    _capture(tmp_path)

    assert _evaluate(hass, tmp_path).matched is True
    assert _evaluate(hass, tmp_path).matched is True
    assert not (tmp_path / "media" / "c300x" / "analysis" / "used_captures.json").exists()


def test_an_old_capture_never_matches(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    _capture(tmp_path, created_at=(datetime.now(UTC) - timedelta(minutes=5)).isoformat())

    evaluated = _evaluate(hass, tmp_path, consume_on_match=True)

    assert (evaluated.matched, evaluated.phrase_match) == (False, True)
    assert _decision(tmp_path)["capture_guardrail_reasons"] == ["capture_stale"]
    assert not (tmp_path / "media" / "c300x" / "analysis" / "used_captures.json").exists()


@pytest.mark.parametrize("case", ["missing", "outside", "invalid_json", "not_object", "no_capture_id", "wrong_name"])
def test_a_capture_that_cannot_be_read_never_matches(tmp_path: Path, case: str) -> None:
    hass = _FakeHass(tmp_path)
    root = tmp_path / "media" / "c300x"
    root.mkdir(parents=True)
    path = root / "latest.capture.json"
    if case == "outside":
        path = tmp_path / "latest.capture.json"
        path.write_text(json.dumps({"capture_id": "x", "transcript": "open the door"}), encoding="utf-8")
    elif case == "invalid_json":
        path.write_text("{", encoding="utf-8")
    elif case == "not_object":
        path.write_text("[]", encoding="utf-8")
    elif case == "no_capture_id":
        path.write_text(json.dumps({"transcript": "open the door",
                                    "created_at": datetime.now(UTC).isoformat()}), encoding="utf-8")
    elif case == "wrong_name":
        path = root / "result.json"
        path.write_text(json.dumps({"capture_id": "x", "transcript": "open the door",
                                    "created_at": datetime.now(UTC).isoformat()}), encoding="utf-8")

    evaluated = _evaluate(hass, tmp_path, capture_path=str(path), consume_on_match=True)

    assert (evaluated.matched, evaluated.phrase_match, evaluated.capture_id) == (False, False, None)
    payload = _decision(tmp_path)
    assert payload["capture_guardrail_reasons"] == ["capture_metadata_unavailable"]
    assert payload["transcript"] == "" and payload["capture_path"] == str(path)


def test_a_broken_ledger_blocks_the_match_and_is_left_alone(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)
    _capture(tmp_path)
    used = tmp_path / "media" / "c300x" / "analysis" / "used_captures.json"
    used.parent.mkdir(parents=True)
    used.write_text("{", encoding="utf-8")

    evaluated = _evaluate(hass, tmp_path, consume_on_match=True)

    assert evaluated.matched is False
    assert used.read_text(encoding="utf-8") == "{"
    assert _decision(tmp_path)["capture_guardrail_reasons"] == ["capture_ledger_unavailable"]


def test_the_decision_names_the_recorded_ring_only_as_far_as_it_is_valid(tmp_path: Path) -> None:
    hass = SimpleNamespace(config=_FakeConfig(tmp_path))
    path = _capture(tmp_path, call_id="not a call", unit_id="../x", press_seq="two",
                    unit_withheld="unit_unproven")

    result = _capture_guardrail_result(hass, str(path))

    assert result["ok"] is True
    assert (result["capture_call_id"], result["capture_unit_id"], result["capture_press_seq"]) == (None, None, None)
    assert result["capture_unit_withheld"] == "unit_unproven"
    assert _capture_guardrail_result(hass, str(_capture(tmp_path, "capture-2")))["capture_unit_withheld"] is None


def test_evaluation_works_without_home_assistants_executor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hass = SimpleNamespace(config=_FakeConfig(tmp_path))
    _capture(tmp_path)
    monkeypatch.setattr(ring_decision_module.asyncio, "to_thread", _to_thread_inline)
    monkeypatch.setattr("custom_components.bticino_c300x.json_io.asyncio.to_thread", _to_thread_inline)

    assert _evaluate(hass, tmp_path).matched is True


def test_capture_stale_handles_missing_and_naive_timestamps() -> None:
    assert _capture_is_stale({}) is True
    assert _capture_is_stale({"created_at": "yesterday"}) is True
    assert _capture_is_stale({"created_at": datetime.now(UTC).replace(tzinfo=None).isoformat()}) is False
    assert _capture_is_stale({"created_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat()}) is True


def test_mark_ring_capture_used_ignores_empty_capture_id(tmp_path: Path) -> None:
    hass = _FakeHass(tmp_path)

    assert asyncio.run(async_mark_ring_capture_used(hass, " ")) is False
    assert asyncio.run(async_mark_ring_capture_used(hass, None)) is False
    assert not (tmp_path / "media" / "c300x" / "analysis" / "used_captures.json").exists()


def test_used_capture_helpers_fall_back_without_hass_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hass = SimpleNamespace()
    used = tmp_path / "analysis" / "used_captures.json"
    used.parent.mkdir()
    monkeypatch.setattr(ring_decision_module, "capture_root", lambda _hass: tmp_path)
    monkeypatch.setattr(
        ring_decision_module,
        "_safe_c300x_path",
        lambda _hass, target, _path_kind: target,
    )

    used.write_text("[]", encoding="utf-8")

    assert _used_captures_path(hass) == used


def test_mark_capture_used_uses_thread_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hass = SimpleNamespace(config=_FakeConfig(tmp_path))
    monkeypatch.setattr(ring_decision_module.asyncio, "to_thread", _to_thread_inline)

    asyncio.run(async_mark_ring_capture_used(hass, "capture-thread"))

    used = tmp_path / "media" / "c300x" / "analysis" / "used_captures.json"
    assert "capture-thread" in json.loads(used.read_text(encoding="utf-8"))["captures"]

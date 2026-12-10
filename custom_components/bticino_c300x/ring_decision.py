"""Decide whether a visitor said the expected phrase in a ring recording.

The words come from the built-in transcription: the capture keeps them in its
metadata file. This module asks no speech-to-text entity itself.
"""

from __future__ import annotations

import asyncio
import json
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from homeassistant.exceptions import HomeAssistantError

from ._api_calls import valid_call_id, valid_press_seq, valid_unit_id
from .json_io import async_write_json_file
from .ring_capture import _safe_c300x_path
from .ring_capture_ledger import (
    MAX_RING_ANALYSIS_AGE_SECONDS,
    read_used_captures,
    reserve_capture,
)
from .stt_transcribe import transcript_text

DEFAULT_RING_CAPTURE_METADATA_PATH = "/config/c300x/latest.capture.json"
DEFAULT_RING_ANALYSIS_DECISION_PATH = "/config/c300x/analysis/decision.json"
DEFAULT_USED_RING_CAPTURES_PATH = "/config/c300x/analysis/used_captures.json"
_APOSTROPHES = frozenset("'\u2019\u02bc\u2018`\u00b4")


@dataclass(frozen=True)
class RingAnalysisDecision:
    """Strict decision derived from the transcript of one ring recording."""

    matched: bool
    phrase_match: bool
    decision_path: Path
    capture_id: str | None = None
    capture_entry_id: str | None = None
    # The ring the capture recorded and the unit that rang, when known.
    capture_call_id: str | None = None
    capture_unit_id: str | None = None
    capture_mode: str | None = None
    capture_press_seq: int | None = None
    # Why the capture names no unit although its ring had one: unit_unproven.
    capture_unit_withheld: str | None = None


async def async_evaluate_ring_analysis(
    hass: Any,
    *,
    expected_phrase: str,
    capture_path: str | None = None,
    decision_path: str | None = None,
    consume_on_match: bool = False,
) -> RingAnalysisDecision:
    """Compare the transcript of a fresh, unused ring recording with the phrase.

    Without ``capture_path`` the latest recording is taken. A recording that
    is missing, old, already used or has no transcript never matches.
    """

    decision = _ring_decision_path(hass, decision_path)
    guardrail = await _async_capture_guardrail_result(hass, capture_path)
    phrase_match = _phrase_match(guardrail["transcript"], expected_phrase)
    matched = phrase_match and guardrail["ok"]
    if matched and consume_on_match:
        matched = await async_mark_ring_capture_used(hass, guardrail["capture_id"])
        if not matched:
            guardrail["ok"] = False
            guardrail["reasons"].append("capture_already_used")
    decision_payload = {
        "created_at": datetime.now(UTC).isoformat(),
        "matched": matched,
        "phrase_match": phrase_match,
        "capture_guardrails_ok": guardrail["ok"],
        "capture_guardrail_reasons": guardrail["reasons"],
        "capture_id": guardrail["capture_id"],
        "capture_path": guardrail["capture_path"],
        "capture_entry_id": guardrail["capture_entry_id"],
        "expected_phrase": expected_phrase,
        "transcript": guardrail["transcript"],
    }
    await async_write_json_file(hass, decision, decision_payload)
    return RingAnalysisDecision(
        matched=matched,
        phrase_match=phrase_match,
        decision_path=decision,
        capture_id=guardrail["capture_id"] or None,
        capture_entry_id=guardrail["capture_entry_id"] or None,
        capture_call_id=guardrail["capture_call_id"] or None,
        capture_unit_id=guardrail["capture_unit_id"] or None,
        capture_mode=guardrail["capture_mode"] or None,
        capture_press_seq=guardrail["capture_press_seq"],
        capture_unit_withheld=guardrail["capture_unit_withheld"],
    )


async def async_mark_ring_capture_used(hass: Any, capture_id: str | None) -> bool:
    """Reserve a capture durably before attempting the guarded physical action."""

    capture_id = str(capture_id or "").strip()
    if not capture_id:
        return False

    def _reserve() -> bool:
        return reserve_capture(_used_captures_path(hass), capture_id)

    if hasattr(hass, "async_add_executor_job"):
        return bool(await hass.async_add_executor_job(_reserve))
    return await asyncio.to_thread(_reserve)


def _ring_decision_path(hass: Any, decision_path: str | None) -> Path:
    decision = _safe_c300x_path(
        hass,
        Path(decision_path or DEFAULT_RING_ANALYSIS_DECISION_PATH).expanduser(),
        "ring analysis decision",
    )
    if decision.suffix.lower() != ".json":
        raise HomeAssistantError("C300X ring analysis decision must be a JSON file")
    return decision


def _ring_capture_metadata_path(hass: Any, capture_path: str | None) -> Path:
    """The metadata file of the named recording, or of the latest one."""

    if capture_path:
        requested = Path(capture_path).expanduser()
    else:
        config = getattr(hass, "config", None)
        requested = (
            Path(config.path("c300x", "latest.capture.json"))
            if config is not None and hasattr(config, "path")
            else Path(DEFAULT_RING_CAPTURE_METADATA_PATH)
        )
    path = _safe_c300x_path(hass, requested, "ring capture metadata")
    if not path.name.endswith(".capture.json"):
        raise HomeAssistantError("C300X ring capture metadata must be a capture JSON file")
    if not path.is_file():
        raise HomeAssistantError("C300X ring capture metadata file does not exist")
    return path


def _read_capture_metadata(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as err:
        raise HomeAssistantError("C300X ring capture metadata is not readable JSON") from err
    if not isinstance(data, dict):
        raise HomeAssistantError("C300X ring capture metadata must be a JSON object")
    if not str(data.get("capture_id") or "").strip():
        raise HomeAssistantError("C300X ring capture metadata has no capture_id")
    return data


async def _async_capture_guardrail_result(hass: Any, capture_path: str | None) -> dict[str, Any]:
    def _check() -> dict[str, Any]:
        return _capture_guardrail_result(hass, capture_path)

    if hasattr(hass, "async_add_executor_job"):
        return cast(dict[str, Any], await hass.async_add_executor_job(_check))
    return await asyncio.to_thread(_check)


def _capture_guardrail_result(hass: Any, capture_path: str | None) -> dict[str, Any]:
    """Read the recording's metadata and say why it must not be used, if so."""

    reasons: list[str] = []
    capture_file: Path | None = None
    payload: dict[str, Any] = {}
    try:
        capture_file = _ring_capture_metadata_path(hass, capture_path)
        payload = _read_capture_metadata(capture_file)
    except HomeAssistantError:
        reasons.append("capture_metadata_unavailable")
    capture_id = str(payload.get("capture_id") or "").strip()
    transcript = transcript_text(payload.get("transcript")) or ""
    if payload:
        if _capture_is_stale(payload):
            reasons.append("capture_stale")
        if not transcript:
            # No speech-to-text entity is chosen, it failed, or nobody spoke.
            reasons.append("capture_not_transcribed")
        try:
            if capture_id in read_used_captures(_used_captures_path(hass), datetime.now(UTC)):
                reasons.append("capture_already_used")
        except HomeAssistantError:
            reasons.append("capture_ledger_unavailable")
    return {
        "ok": not reasons,
        "reasons": reasons,
        "capture_id": capture_id,
        "capture_path": str(capture_file or capture_path or ""),
        "transcript": transcript,
        "capture_entry_id": str(payload.get("entry_id") or ""),
        "capture_call_id": valid_call_id(payload.get("call_id")),
        "capture_unit_id": valid_unit_id(payload.get("unit_id")),
        "capture_mode": str(payload.get("capture_mode") or ""),
        "capture_press_seq": valid_press_seq(payload.get("press_seq")),
        "capture_unit_withheld": (
            "unit_unproven" if payload.get("unit_withheld") == "unit_unproven" else None
        ),
    }


def _capture_is_stale(payload: dict[str, Any]) -> bool:
    created_at = str(payload.get("created_at") or "").strip()
    if not created_at:
        return True
    try:
        created = datetime.fromisoformat(created_at)
    except ValueError:
        return True
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    age = datetime.now(UTC) - created
    return not timedelta(0) <= age <= timedelta(seconds=MAX_RING_ANALYSIS_AGE_SECONDS)


def _used_captures_path(hass: Any) -> Path:
    config = getattr(hass, "config", None)
    if config is not None and hasattr(config, "path"):
        return _safe_c300x_path(
            hass,
            Path(config.path("c300x", "analysis", "used_captures.json")),
            "used ring captures",
        )
    return _safe_c300x_path(
        hass,
        Path(DEFAULT_USED_RING_CAPTURES_PATH),
        "used ring captures",
    )


def _phrase_match(transcript: str, expected_phrase: str | None) -> bool:
    """Whether the whole transcript is the phrase.

    Both sides are compared as their words: a speech-to-text entity writes
    capitals and punctuation the visitor never said ("Open the door.").
    Nothing is searched in the transcript; more or fewer words never match.
    """

    phrase = _spoken_words(str(expected_phrase or ""))
    return bool(phrase) and _spoken_words(transcript) == phrase


def _spoken_words(text: str) -> str:
    """The words of a text: case folded, without punctuation and symbols, single blanks.

    An apostrophe goes without a blank (it's, l'amico); every other
    punctuation mark or symbol separates words like a blank does.
    """

    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", text).casefold())
    return " ".join("".join(
        "" if char in _APOSTROPHES else " " if unicodedata.category(char)[0] in "PSZC" else char
        for char in folded
    ).split())

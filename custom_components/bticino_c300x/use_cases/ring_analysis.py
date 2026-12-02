"""Ring audio analysis service use cases."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .._api_calls import valid_call_id, valid_press_seq, valid_unit_id
from ..exceptions import service_validation_error
from ..ring_ai import async_run_wyoming_ring_analysis
from ..ring_decision import async_evaluate_ring_analysis, async_mark_ring_capture_used
from .common import raise_agent_command_failed


class RingAnalysisUseCase:
    """Run ring transcription and decision commands."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def transcribe(
        self,
        *,
        wyoming_host: str,
        wyoming_port: int = 10300,
        capture_path: str | None = None,
        wav_path: str | None = None,
        result_path: str | None = None,
        language: str | None = None,
        expected_phrase: str | None = None,
    ) -> Path:
        """Transcribe the latest C300X ring raw WAV through Wyoming Whisper."""

        return await async_run_wyoming_ring_analysis(
            self._hass,
            wyoming_host=wyoming_host,
            wyoming_port=wyoming_port,
            capture_path=capture_path,
            wav_path=wav_path,
            result_path=result_path,
            language=language,
            expected_phrase=expected_phrase,
        )

    async def evaluate(
        self,
        *,
        result_path: str | None = None,
        decision_path: str | None = None,
        capture_path: str | None = None,
        expected_phrase: str | None = None,
        unlock_on_match: bool = False,
        unlock_entry: Any | None = None,
        unlock_target_provider: Callable[[], tuple[Any, str | None]] | None = None,
    ) -> None:
        """Evaluate a ring-analysis result and optionally unlock."""

        decision = await async_evaluate_ring_analysis(
            self._hass,
            result_path=result_path,
            decision_path=decision_path,
            capture_path=capture_path,
            expected_phrase=expected_phrase,
            require_capture=unlock_on_match,
        )
        if not (decision.matched and unlock_on_match):
            return
        entry, unit_id = unlock_entry, None
        if entry is None and unlock_target_provider is not None:
            entry, unit_id = unlock_target_provider()
        if entry is None:
            raise service_validation_error("entry_id_required")
        capture_entry_id = getattr(decision, "capture_entry_id", None)
        if capture_entry_id != entry.entry_id:
            raise HomeAssistantError("C300X ring capture belongs to another device")
        # The door of the unit that rang, never of a unit that rings later.
        call_id = valid_call_id(getattr(decision, "capture_call_id", None))
        rang = valid_unit_id(getattr(decision, "capture_unit_id", None))
        press = valid_press_seq(getattr(decision, "capture_press_seq", None))
        if getattr(decision, "capture_unit_withheld", None) == "unit_unproven":
            # The display showed another unit or a camera while it recorded,
            # or neither Home Assistant nor the agent can prove it did not.
            raise service_validation_error("ring_capture_unit_unproven", entry=entry)
        if (getattr(decision, "capture_mode", None) != "ring" or call_id is None or rang is None
                or press is None or press >= 2**31):
            raise service_validation_error("ring_capture_unit_unknown", entry=entry)
        if unit_id and rang != unit_id:
            raise service_validation_error("ring_capture_other_unit", entry=entry)
        if not await async_mark_ring_capture_used(
            self._hass,
            getattr(decision, "capture_id", None),
        ):
            return
        await raise_agent_command_failed(
            entry.runtime_data.api.async_unlock_recorded_ring(rang, call_id, press), entry=entry,
        )

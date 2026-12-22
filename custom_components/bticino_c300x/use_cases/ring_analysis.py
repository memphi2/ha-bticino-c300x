"""The phrase decision on a transcribed ring recording."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .._api_calls import valid_call_id, valid_press_seq, valid_unit_id
from ..exceptions import service_validation_error
from ..ring_decision import async_evaluate_ring_analysis, async_mark_ring_capture_used
from .common import ensure_current_runtime, raise_agent_command_failed


class RingAnalysisUseCase:
    """Decide on the transcript of a ring recording and optionally open the door."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def evaluate(
        self,
        *,
        expected_phrase: str,
        capture_path: str | None = None,
        decision_path: str | None = None,
        unlock_on_match: bool = False,
        unlock_entry: Any | None = None,
        unlock_target_provider: Callable[[], tuple[Any, str | None]] | None = None,
    ) -> None:
        """Compare a recording's transcript with the phrase and optionally unlock."""

        decision = await async_evaluate_ring_analysis(
            self._hass,
            expected_phrase=expected_phrase,
            capture_path=capture_path,
            decision_path=decision_path,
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
        runtime = entry.runtime_data
        ensure_current_runtime(entry, runtime)
        if not await async_mark_ring_capture_used(
            self._hass,
            getattr(decision, "capture_id", None),
        ):
            return
        ensure_current_runtime(entry, runtime)
        await raise_agent_command_failed(
            runtime.api.async_unlock_recorded_ring(rang, call_id, press), entry=entry,
        )

"""Correlate a physical press and a caller frame, regardless of callback delivery order."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ._api_calls import valid_call_id, valid_unit_id


def press_sequence(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


@dataclass(slots=True)
class _Press:
    visit: str | None = None
    caller_source: str | None = None
    unit: str | None = None
    ambiguous: bool = False


class PressCallers:
    """Only recent presses need a rendezvous. Confirmed evidence lives in the visit."""

    def __init__(self) -> None:
        self._recent: dict[tuple[str, int], _Press] = {}

    def clear(self) -> None:
        self._recent.clear()

    def observe(
        self,
        records: dict[str, dict[str, Any]],
        data: Mapping[str, Any],
        *,
        visit: str | None,
    ) -> bool:
        raw, source = data.get("data"), data.get("source_event_id")
        if (
            not isinstance(raw, Mapping)
            or not isinstance(source, str)
            or not 1 <= len(source) <= 128
        ):
            return False
        call_id, seq = (
            valid_call_id(raw.get("call_id")),
            press_sequence(raw.get("press_seq")),
        )
        if call_id is None or seq is None:
            return False
        unit = valid_unit_id(raw.get("unit"))
        if visit is None and (raw.get("attribution") != "caller_frame" or unit is None):
            return False
        key = (call_id, seq)
        proof = self._recent.setdefault(key, _Press())
        if len(self._recent) > 64:
            del self._recent[next(iter(self._recent))]
        if visit is not None:
            # Two distinct event identities claiming one press cannot own each other's image.
            if proof.visit is not None and proof.visit != visit:
                proof.ambiguous = True
            else:
                proof.visit = visit
        elif proof.unit is not None and proof.unit != unit:
            proof.ambiguous = True
        else:
            proof.unit, proof.caller_source = unit, source
        item = records.get(proof.visit or "")
        if not item or (item["call_id"], item["press_seq"]) != key:
            return False
        binding = (None, None) if proof.ambiguous else (proof.unit, proof.caller_source)
        if (item["unit"], item["caller_source"]) == binding:
            return False
        item["unit"], item["caller_source"] = binding
        return True

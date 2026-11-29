"""Bind a targeted capture to one confirmed press on the station."""

import asyncio
from dataclasses import dataclass
from typing import Any

from ..exceptions import service_validation_error


@dataclass(frozen=True, slots=True)
class RingCaptureBinding:
    call_id: str
    unit: str
    press_seq: int

    async def confirm(self, entry: Any, runtime: Any) -> None:
        found = await _bind(entry, runtime, self.unit, self.call_id, self.press_seq, wait=False)
        if found != self:
            raise service_validation_error("call_not_current", entry=entry)


async def bind_ring_capture(
    entry: Any, runtime: Any, unit: str | None, call_id: str | None,
) -> RingCaptureBinding:
    return await _bind(entry, runtime, unit, call_id, None, wait=True)


async def _bind(
    entry: Any, runtime: Any, unit: str | None, call_id: str | None, press: int | None, *, wait: bool,
) -> RingCaptureBinding:
    deadline = asyncio.get_running_loop().time() + 1.1
    while True:
        snapshot = await runtime.api.async_calls()
        call = next((c for c in snapshot.calls if c.call_id == snapshot.current_call_id), None)
        if (entry.runtime_data is not runtime or call is None or call.kind != "ring"
                or call.state not in ("ringing", "answered") or (call_id is not None and call.call_id != call_id)
                or call.press_seq is None or (press is not None and call.press_seq != press)):
            break
        if call.attribution == "caller_frame" and call.unit is not None and unit in (None, call.unit):
            return RingCaptureBinding(call.call_id, call.unit, call.press_seq)
        if not wait or call.attribution != "pending" or asyncio.get_running_loop().time() >= deadline:
            break
        call_id, press = call.call_id, call.press_seq
        await asyncio.sleep(0.1)
    raise service_validation_error("call_not_current", entry=entry)

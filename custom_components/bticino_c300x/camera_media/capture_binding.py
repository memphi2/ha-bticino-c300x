"""Bind a targeted capture to one confirmed press on the station."""

import asyncio
from dataclasses import dataclass
from typing import Any

from homeassistant.exceptions import ServiceValidationError

from ..agent_contracts import Call
from ..api_errors import C300XAgentApiConnectionError, C300XAgentApiError
from ..exceptions import service_validation_error


@dataclass(frozen=True, slots=True)
class RingCaptureBinding:
    call_id: str
    unit: str | None
    press_seq: int

    async def confirm(self, entry: Any, runtime: Any) -> Call:
        return await _bind(entry, runtime, self.unit, self.call_id, self.press_seq, wait=False)

    async def confirm_live(self, entry: Any, runtime: Any) -> Call:
        """Retry one transport failure, never an explicit refusal or changed call."""
        try:
            return await self.confirm(entry, runtime)
        except C300XAgentApiConnectionError as err:
            if type(err) is not C300XAgentApiConnectionError or err.http_status is not None:
                raise
        except OSError:
            pass
        await asyncio.sleep(0.1)
        if entry.runtime_data is not runtime:
            raise service_validation_error("call_not_current", entry=entry)
        return await self.confirm(entry, runtime)

    async def wait_for_ha_answer(self, entry: Any, runtime: Any) -> bool:
        """The answer command can finish before the call table leaves ringing."""
        try:
            async with asyncio.timeout(5):
                while entry.runtime_data is runtime:
                    call = await self.confirm_live(entry, runtime)
                    if call.state == "answered":
                        return call.answered_by == "ha"
                    await asyncio.sleep(0.1)
        except (ServiceValidationError, OSError, C300XAgentApiError):
            return False
        return False


async def bind_ring_capture(
    entry: Any, runtime: Any, unit: str | None, call_id: str | None, press_seq: int | None,
) -> RingCaptureBinding:
    call = await _bind(entry, runtime, unit, call_id, press_seq, wait=True)
    assert call.press_seq is not None
    return RingCaptureBinding(call.call_id, unit, call.press_seq)


async def _bind(
    entry: Any, runtime: Any, unit: str | None, call_id: str | None, press: int | None, *, wait: bool,
) -> Call:
    deadline = asyncio.get_running_loop().time() + 1.1
    while True:
        snapshot = await runtime.api.async_calls()
        call: Call | None = next((c for c in snapshot.calls if c.call_id == snapshot.current_call_id), None)
        if (entry.runtime_data is not runtime or call is None or call.kind != "ring"
                or call.state not in ("ringing", "answered") or (call_id is not None and call.call_id != call_id)
                or call.press_seq is None or (press is not None and call.press_seq != press)):
            break
        if unit is None or (call.attribution == "caller_frame" and unit == call.unit):
            return call
        if not wait or call.attribution != "pending" or asyncio.get_running_loop().time() >= deadline:
            break
        call_id, press = call.call_id, call.press_seq
        await asyncio.sleep(0.1)
    raise service_validation_error("call_not_current", entry=entry)

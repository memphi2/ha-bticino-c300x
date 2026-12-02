"""What the agent says the station's display showed during a call.

Home Assistant's own record of a call (call_evidence) holds the view frames
whose events reached it. An event the agent could not deliver (its callback
queue full, a post that failed or expired) is missing there without a trace.
The agent itself sees every bus frame: its call list says per call whether
any view frame since the call started showed something other than the
call's unit (``display_other``). A unit is kept only when both agree; a
read that fails, times out or lacks the field keeps none.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiohttp import ClientError

from .agent_contracts import Call
from .api_errors import C300XAgentApiError

_LOGGER = logging.getLogger(__name__)

# The read runs while a ring recording or a station image is decided.
AGENT_DISPLAY_TIMEOUT = 3.0


# Why the agent does not confirm a unit (unit_unproven_reason of a clip).
DISPLAY_SWITCHED = "display_switched"
AGENT_UNCONFIRMED = "agent_unconfirmed"


def display_doubt(call: Call | None, unit: str, press_seq: int | None) -> str | None:
    """None when the agent's call says its display showed nothing but ``unit`` (for ``press_seq``).

    Else why not: DISPLAY_SWITCHED when the agent saw another frame,
    AGENT_UNCONFIRMED when it does not list the call, lacks the field, or its
    call has moved on to another unit or press.
    """

    if call is not None and call.display_other is True:
        return DISPLAY_SWITCHED
    if (call is not None and call.display_other is False and call.unit == unit
            and call.attribution == "caller_frame" and (press_seq is None or call.press_seq == press_seq)):
        return None
    return AGENT_UNCONFIRMED


async def async_display_doubt(entry: Any, call_id: str, unit: str, press_seq: int | None) -> str | None:
    """Read the agent's calls now: display_doubt of the call, AGENT_UNCONFIRMED when the read fails."""

    try:
        async with asyncio.timeout(AGENT_DISPLAY_TIMEOUT):
            calls = await entry.runtime_data.api.async_calls()
    except (C300XAgentApiError, ClientError, OSError, TimeoutError, ValueError):
        _LOGGER.debug("C300X call list for the display check failed", exc_info=True)
        return AGENT_UNCONFIRMED
    call = next((call for call in calls.calls if call.call_id == call_id), None)
    return display_doubt(call, unit, press_seq)

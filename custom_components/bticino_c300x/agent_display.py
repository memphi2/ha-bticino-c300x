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


def display_shows_only(call: Call | None, unit: str, press_seq: int | None) -> bool:
    """Whether the agent's call says its display showed nothing but ``unit`` (for ``press_seq``)."""

    return (call is not None and call.display_other is False and call.unit == unit
            and call.attribution == "caller_frame" and (press_seq is None or call.press_seq == press_seq))


async def async_display_shows_only(entry: Any, call_id: str, unit: str, press_seq: int | None) -> bool:
    """Read the agent's calls now: whether the call's display showed nothing but ``unit``."""

    try:
        async with asyncio.timeout(AGENT_DISPLAY_TIMEOUT):
            calls = await entry.runtime_data.api.async_calls()
    except (C300XAgentApiError, ClientError, OSError, TimeoutError, ValueError):
        _LOGGER.debug("C300X call list for the display check failed", exc_info=True)
        return False
    call = next((call for call in calls.calls if call.call_id == call_id), None)
    return display_shows_only(call, unit, press_seq)

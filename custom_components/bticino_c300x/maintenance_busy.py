"""Waiting out a maintenance job the agent runs.

The agent runs one maintenance job at a time and refuses every other
maintenance request meanwhile with `409 maintenance_busy`, before it does
anything for it. A leaf module: the API client and every maintenance step
wait the same way without importing the agent update.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from time import monotonic
from typing import Any

from .api_errors import C300XAgentApiConnectionError, is_maintenance_busy

# The longest maintenance job: a QML write or the agent's start-up recovery,
# 30 s deadline plus 15 s for the rollback after SIGTERM, plus reap margin.
MAINTENANCE_BUSY_WAIT_SECONDS = 47.0
# A user action also holds its entity platform while it waits; this covers a
# status read that Home Assistant started itself, not a long device job.
MAINTENANCE_BUSY_ACTION_WAIT_SECONDS = 3.0
_BUSY_WAIT_ACTIVE: ContextVar[bool] = ContextVar("c300x_busy_wait_active", default=False)


async def async_retry_maintenance_busy(
    action: Callable[[], Awaitable[Any]],
    wait_seconds: float = MAINTENANCE_BUSY_WAIT_SECONDS,
) -> Any:
    """Retry only explicit pre-execution busy rejection, never transport loss.

    The agent runs one maintenance job at a time and rejects every other
    maintenance request while it runs. Home Assistant also asks for patch
    status on its own, so any step of an update can meet such a job.
    """

    if _BUSY_WAIT_ACTIVE.get():
        # A caller further out waits already; one wait, not one inside another.
        return await action()
    token = _BUSY_WAIT_ACTIVE.set(True)
    try:
        return await _async_wait_out_busy(action, wait_seconds)
    finally:
        # Closed from another context: that one keeps its own flag.
        with contextlib.suppress(ValueError):
            _BUSY_WAIT_ACTIVE.reset(token)


async def _async_wait_out_busy(
    action: Callable[[], Awaitable[Any]], wait_seconds: float
) -> Any:
    deadline: float | None = None
    while True:
        try:
            # Each admitted request retains its own timeout, even past the deadline.
            return await action()
        except C300XAgentApiConnectionError as err:
            if not is_maintenance_busy(err):
                raise
            if deadline is None:
                deadline = monotonic() + wait_seconds
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise
            # The last try comes at the end of the wait, not a pause before it.
            await asyncio.sleep(min(1.0, remaining))

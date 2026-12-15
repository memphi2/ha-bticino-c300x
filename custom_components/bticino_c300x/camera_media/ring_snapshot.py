"""Acquire a High still from an active ring without starting video."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, cast

from homeassistant.util import dt as dt_util

from ..api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiResponseError,
    C300XAgentApiUnsupportedError,
)
from ..snapshot_capture import CAPTURE_TIMEOUT, MAX_ATTEMPTS, RETRY_DELAY
from .scoped_snapshot import scoped_jpeg

if TYPE_CHECKING:
    from ..config_snapshots import SnapshotOptions
    from ..snapshots import StreamSnapshots


class RingSnapshotChanged(Exception):
    """The verified ring stream changed before the delayed still was read."""


async def async_ring_snapshot(
    manager: StreamSnapshots, options: SnapshotOptions, current: Callable[[], bool],
    settle: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> bytes | None:
    """Begin the configured delay after a decodable frame from this dialog."""
    read = manager.entry.runtime_data.api.async_ring_high_snapshot
    try:
        async with asyncio.timeout(CAPTURE_TIMEOUT) as readiness:
            # The agent has the High frame about 2 s after the ring: while this
            # ring is current it is awaited for the whole readiness budget.
            # Only frames that do not decode count against MAX_ATTEMPTS.
            undecodable = 0
            while True:
                if not current():
                    return None
                try:
                    frame, generation = await read()
                    if not current():
                        return None
                    if not options.delay_seconds:
                        return cast(bytes, await manager.disk_job(scoped_jpeg, frame, options.size, _stamp(options)))
                    await manager.disk_job(scoped_jpeg, frame, (64, 64), None)
                    if readiness.expired():
                        return None
                    break
                except C300XAgentApiConnectionError as err:
                    if (err.http_status, err.agent_state) != (409, "ring_high_snapshot_unavailable"):
                        raise
                except ValueError:
                    undecodable += 1
                    if undecodable == MAX_ATTEMPTS:
                        return None
                await asyncio.sleep(RETRY_DELAY)
        await settle(options.delay_seconds)
        if not current():
            return None
        async with asyncio.timeout(CAPTURE_TIMEOUT):
            try:
                frame, after = await read()
            except C300XAgentApiConnectionError as err:
                if (err.http_status, err.agent_state) == (409, "ring_high_snapshot_unavailable"):
                    raise RingSnapshotChanged from err
                raise
            if after != generation:
                raise RingSnapshotChanged
            if not current():
                return None
            return cast(bytes, await manager.disk_job(scoped_jpeg, frame, options.size, _stamp(options)))
    except C300XAgentApiConnectionError as err:
        if (err.http_status, err.agent_state) == (409, "ring_high_snapshot_unattributed"):
            raise RingSnapshotChanged from err
        if (err.http_status, err.agent_state) == (409, "ring_high_snapshot_unavailable"):
            return None
        raise
    except (C300XAgentApiResponseError, C300XAgentApiUnsupportedError, ImportError, ValueError, TimeoutError):
        return None


def _stamp(options: SnapshotOptions) -> str | None:
    return dt_util.now().strftime("%Y-%m-%d %H:%M:%S") if options.timestamp else None

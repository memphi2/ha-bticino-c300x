"""Station answers that several entities start from while the entry sets up."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

# The answers that are shared, by their key.
DOORBELL_VIDEO_STATUS = "doorbell_video_status"
RINGER_STATUS = "ringer_status"


class SetupReads:
    """One request per station answer while the platforms set up.

    Entities of one setup start from the same answer of the station. Until
    ``close`` they share the first request for it, also one still on its way;
    after ``close`` every read asks the station, so an entity Home Assistant
    adds later never starts from an answer of the setup.
    """

    def __init__(self) -> None:
        self._reads: dict[str, asyncio.Future[Any]] = {}
        self._closed = False

    async def async_read[T](self, key: str, read: Callable[[], Awaitable[T]]) -> T:
        """Return the shared answer for ``key``; a failed request fails for all."""

        if self._closed:
            return await read()
        shared = self._reads.get(key)
        if shared is None:
            shared = self._reads[key] = asyncio.ensure_future(read())
            # A reader that was cancelled leaves the result unread.
            shared.add_done_callback(lambda done: done.cancelled() or done.exception())
        # One cancelled entity must not cancel the request of the others.
        result: T = await asyncio.shield(shared)
        return result

    def video_status(self) -> Mapping[str, Any] | None:
        """Return a successful platform read for the initial audio comparison."""
        read = self._reads.get(DOORBELL_VIDEO_STATUS)
        if read is None or not read.done() or read.cancelled() or read.exception() is not None:
            return None
        result = read.result()
        return result if isinstance(result, Mapping) else None

    def close(self) -> None:
        """End the sharing: the platforms are set up."""

        self._closed = True
        self._reads.clear()


async def async_setup_read[T](entry: Any, key: str, read: Callable[[], Awaitable[T]]) -> T:
    """Read through the entry's setup reads."""

    reads = getattr(getattr(entry, "runtime_data", None), "setup_reads", None)
    if not isinstance(reads, SetupReads):
        return await read()
    return await reads.async_read(key, read)

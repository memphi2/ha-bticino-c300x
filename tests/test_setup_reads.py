"""The station answers that the entities of one setup share."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x.setup_reads import (
    DOORBELL_VIDEO_STATUS,
    SetupReads,
    async_setup_read,
)


def test_readers_of_one_setup_share_a_request_also_one_on_its_way() -> None:
    async def run() -> None:
        reads = SetupReads()
        requests: list[str] = []
        release = asyncio.Event()

        async def read() -> dict[str, int]:
            requests.append("ringer")
            await release.wait()
            return {"volume": len(requests)}

        first = asyncio.create_task(reads.async_read("ringer", read))
        second = asyncio.create_task(reads.async_read("ringer", read))
        await asyncio.sleep(0)
        release.set()
        assert await first == await second == {"volume": 1}
        assert await reads.async_read("ringer", read) == {"volume": 1}
        # Another answer is another request.
        assert await reads.async_read("auth", read) == {"volume": 2}
        assert requests == ["ringer", "ringer"]

    asyncio.run(run())


def test_failed_video_read_leaves_startup_audio_free_to_retry() -> None:
    async def run() -> None:
        reads = SetupReads()

        async def offline() -> dict[str, int]:
            raise TimeoutError

        with pytest.raises(TimeoutError):
            await reads.async_read(DOORBELL_VIDEO_STATUS, offline)
        assert reads.video_status() is None

    asyncio.run(run())


def test_after_setup_every_read_asks_the_station() -> None:
    async def run() -> None:
        reads = SetupReads()
        entry = SimpleNamespace(runtime_data=SimpleNamespace(setup_reads=reads))
        requests: list[int] = []

        async def read() -> int:
            requests.append(1)
            return len(requests)

        assert await async_setup_read(entry, "ringer", read) == 1
        assert await async_setup_read(entry, "ringer", read) == 1
        reads.close()
        assert await async_setup_read(entry, "ringer", read) == 2
        assert await async_setup_read(entry, "ringer", read) == 3
        # An entry without setup reads asks the station.
        assert await async_setup_read(SimpleNamespace(), "ringer", read) == 4

    asyncio.run(run())


def test_a_failed_request_fails_for_every_reader_and_a_cancelled_one_cancels_nobody() -> None:
    async def run() -> None:
        reads = SetupReads()
        release = asyncio.Event()

        async def failing() -> None:
            await release.wait()
            raise OSError("offline")

        first = asyncio.create_task(reads.async_read("ringer", failing))
        second = asyncio.create_task(reads.async_read("ringer", failing))
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(OSError):
            await second
        assert first.cancelled()
        with pytest.raises(OSError):
            await reads.async_read("ringer", failing)

    asyncio.run(run())

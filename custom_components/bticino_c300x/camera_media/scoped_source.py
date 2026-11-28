"""HA stream lifecycle for cameras bound to one exact station source."""

from __future__ import annotations

from abc import abstractmethod
from typing import TYPE_CHECKING

from homeassistant.components.camera import Camera
from homeassistant.components.stream import Stream
from homeassistant.config_entries import ConfigEntryState

if TYPE_CHECKING:
    from ..data import BticinoC300XRuntimeData
    from ..entry_types import BticinoC300XConfigEntry


def source_runtime_online(entry: BticinoC300XConfigEntry, runtime: BticinoC300XRuntimeData) -> bool:
    """Reject a disconnected, unloading or replaced owner of a fixed source."""
    return (
        getattr(entry, "runtime_data", None) is runtime
        and getattr(entry, "state", None) in (None, ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.LOADED)
        and runtime.connection_state.available
    )


class ScopedSourceCamera(Camera):
    """A provider lookup is side-effect free. Recheck access even for cached streams."""

    _source_removed = False
    _source_epoch = 0

    @abstractmethod
    def _source(self) -> str | None:
        """Return the currently permitted station URL without contacting the station."""

    def _live_source(self) -> str | None:
        return None if self._source_removed else self._source()

    async def stream_source(self) -> str | None:
        return self._live_source()

    async def _stop_stream(self) -> None:
        if self.stream is not None:
            stream, self.stream = self.stream, None
            await stream.stop()

    async def async_create_stream(self) -> Stream | None:
        # HA returns its cached Stream without asking for a source again.
        if not (source := self._live_source()):
            await self._stop_stream()
            return None
        epoch = self._source_epoch
        stream = await super().async_create_stream()
        if stream is not None and (epoch != self._source_epoch or self._live_source() != source):
            if self.stream is stream:
                await self._stop_stream()
            return None
        return stream

    async def async_internal_added_to_hass(self) -> None:
        # HA reuses this object on a rename and probes its source in the base hook.
        self._source_removed = False
        await super().async_internal_added_to_hass()

    async def async_will_remove_from_hass(self) -> None:
        self._source_removed = True
        self._source_epoch += 1
        await self._stop_stream()
        await super().async_will_remove_from_hass()

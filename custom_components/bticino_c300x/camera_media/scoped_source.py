"""HA stream lifecycle for cameras bound to one exact station source."""

from __future__ import annotations

from abc import abstractmethod
from typing import TYPE_CHECKING

from homeassistant.components.stream import Stream
from homeassistant.config_entries import ConfigEntryState

from .ha_stream import ManagedStreamCamera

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


class ScopedSourceCamera(ManagedStreamCamera):
    """A provider lookup is side-effect free. Recheck access even for cached streams."""

    @abstractmethod
    def _source(self) -> str | None:
        """Return the currently permitted station URL without contacting the station."""

    def _live_source(self) -> str | None:
        return None if self._source_removed else self._source()

    async def stream_source(self) -> str | None:
        return self._live_source()

    async def async_create_stream(self) -> Stream | None:
        # HA returns its cached Stream without asking for a source again.
        if not (source := self._live_source()):
            await self._stop_stream()
            return None
        stream = await super().async_create_stream()
        if stream is not None and self._live_source() != source:
            if self.stream is stream:
                await self._stop_stream()
            return None
        if stream is not None and (entry := getattr(self.platform, "config_entry", None)) is not None:
            from ..snapshots import get_snapshots

            owner = get_snapshots(self.hass, entry.entry_id)
            if owner is not None and owner.entry is entry:
                owner.scoped_capture.watch(
                    stream, source, lambda: self.stream is stream and self._live_source() == source,
                )
        return stream

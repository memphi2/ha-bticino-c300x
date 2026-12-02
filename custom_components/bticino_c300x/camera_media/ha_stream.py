"""Own and release HA's optional HLS/PyAV worker independently of WebRTC."""

from __future__ import annotations

from dataclasses import replace

from homeassistant.components.camera import Camera
from homeassistant.components.stream import Stream


async def async_stop_retired_stream(stream: Stream) -> None:
    # Stream.stop leaves the thread running when preload is set. Detach this
    # worker's settings, never change HA's shared preference for the next one.
    if (settings := getattr(stream, "dynamic_stream_settings", None)) and settings.preload_stream is True:
        stream.dynamic_stream_settings = replace(settings, preload_stream=False)
    await stream.stop()


class ManagedStreamCamera(Camera):
    """Do not let an async stream request outlive its camera registration."""

    _source_removed = False
    _source_epoch = 0

    async def _stop_stream(self) -> None:
        if self.stream is not None:
            stream, self.stream = self.stream, None
            await async_stop_retired_stream(stream)

    async def async_create_stream(self) -> Stream | None:
        if self._source_removed:
            return None
        epoch = self._source_epoch
        stream = await super().async_create_stream()
        if stream is not None and (self._source_removed or epoch != self._source_epoch):
            if self.stream is stream:
                await self._stop_stream()
            return None
        return stream

    async def async_internal_added_to_hass(self) -> None:
        # HA reuses the camera object on a rename and probes it in this hook.
        self._source_removed = False
        await super().async_internal_added_to_hass()

    async def async_will_remove_from_hass(self) -> None:
        self._source_removed = True
        self._source_epoch += 1
        await self._stop_stream()
        await super().async_will_remove_from_hass()

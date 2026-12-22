"""Own and release HA's optional HLS/PyAV worker independently of WebRTC."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from homeassistant.components.camera import Camera
from homeassistant.components.camera.const import CAMERA_STREAM_SOURCE_TIMEOUT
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
        # HA retains every created stream. Reuse it after an explicit stop,
        # but detach it when the camera itself is removed.
        if (stream := self.stream) is None:
            return
        if self._source_removed:
            self.stream = None
            await async_stop_retired_stream(stream)
            return
        settings = stream.dynamic_stream_settings
        try:
            await async_stop_retired_stream(stream)
        finally:
            stream.dynamic_stream_settings = settings

    async def async_create_stream(self) -> Stream | None:
        if self._source_removed:
            return None
        epoch = self._source_epoch
        if (cached := self.stream) is not None:
            # HA resolves the source only on creation. Ring preview and live
            # viewing use different paths on the same camera.
            async with asyncio.timeout(CAMERA_STREAM_SOURCE_TIMEOUT):
                source = await self.stream_source()
            if not source or cached is not self.stream or epoch != self._source_epoch:
                return None
            if source != cached.source:
                worker = getattr(cached, "_thread", None)
                if worker is not None and worker.is_alive():
                    cached.update_source(source)
                else:
                    # A stopped worker reads the source when it starts. Up to
                    # HA 2026.11 update_source also leaves a restart request
                    # that turns the next stop into a restart.
                    cached.source = source
            return cached
        stream = await super().async_create_stream()
        if stream is not None and (self._source_removed or epoch != self._source_epoch):
            if self.stream is stream:
                self.stream = None
                await async_stop_retired_stream(stream)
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

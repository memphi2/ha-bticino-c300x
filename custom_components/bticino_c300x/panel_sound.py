"""Panel playback: bounded speaker queue independent of the picture writer."""

import asyncio
import re
from array import array

import av
from homeassistant.helpers.storage import Store

from .api_errors import C300XAgentApiError
from .const import DOMAIN

DEFAULT_LEVEL = 50


def store(hass, entry_id: str):
    return Store(hass, 1, f"{DOMAIN}.panel_sound.{entry_id}", atomic_writes=True)


async def async_remove_volume(hass, entry_id: str) -> None:
    """Forget a removed monitor's camera volume."""
    await store(hass, entry_id).async_remove()


class Samples(bytes):
    """Mono s16le at 16 kHz, distinct from compressed pictures."""


def audio_packets(packet, converter):
    """Decode only the selected sound track, on the demux worker."""
    for frame in packet.decode():
        for mono in converter.resample(frame):
            if mono.samples:
                yield mono, Samples(memoryview(mono.planes[0])[: mono.samples * 2])


def converter():
    return av.AudioResampler(format="s16", layout="mono", rate=16000, frame_size=640)


class Speaker:
    def __init__(self, api, index, view):
        self.api = api
        self.index = index
        self.view = view
        self.enabled = not view.muted
        self.paused = False
        self.wanted = asyncio.Event()
        if self.enabled:
            self.wanted.set()
        self.resampler = None
        self.level = view.level
        self.ready = False
        self.queue = asyncio.Queue(maxsize=5)
        self.task = None
        self.jobs = set()

    def status(self, playing):
        self.view.writer.write(f"SOUND {self.index} {int(playing)} {self.view.level}\n".encode())

    def found(self):
        if not self.ready:
            self.ready = True
            self.status(False)

    def hear(self, frame):
        """A decoded frame from a shared entrance view."""
        if self.paused or not self.enabled:
            return
        if self.resampler is None:
            self.resampler = converter()
        for mono in self.resampler.resample(frame):
            self.offer(Samples(memoryview(mono.planes[0])[: mono.samples * 2]))

    def offer(self, samples):
        self.found()
        if self.paused or not self.enabled:
            return
        if self.task is None:
            self.task = asyncio.create_task(self.play())
            self.jobs.add(self.task)
            self.task.add_done_callback(self.jobs.discard)
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(samples)

    def control(self, message):
        match = re.fullmatch(r"S ([0-9]{1,3}) ([0-9]{1,3})(?: ([01]))?", message)
        if not self.ready or not match or int(match[1]) != self.index:
            return
        value = int(match[2])
        if value > (1 if match[3] is None else 100):
            return
        if match[3] is None or (not value and match[3] == "1"):
            # The speaker button and a release at zero keep the last positive level.
            self.view.muted = not value
            self.level = self.view.level
            self.mute(self.view.muted)
            return
        self.level = value
        if match[3] == "1":
            self.view.remember(value)
        if value and not self.enabled:
            self.view.muted = False
            self.mute(False)
        elif match[3] == "1":
            self.status(self.task is not None)

    def mute(self, muted):
        self.enabled = not muted
        if muted:
            self.wanted.clear()
            self.resampler = None
            self.stop()
        else:
            self.wanted.set()
        self.status(self.task is not None)

    async def play(self):
        writer = None
        idle = False
        try:
            async with asyncio.timeout(3):
                reader, writer = await self.api.async_open_panel_audio()
            self.status(True)
            while not reader.at_eof():
                try:
                    async with asyncio.timeout(1):
                        data = await self.queue.get()
                except TimeoutError:
                    # A pause in the camera's sound ends this connection; the next
                    # samples open a new one, so the speaker stays on.
                    idle = True
                    break
                async with asyncio.timeout(1):
                    level = self.level
                    if level < 100:
                        data = array("h", (s * level // 100 for s in memoryview(data).cast("h"))).tobytes()
                    writer.write(data)
                    await writer.drain()
        except (OSError, C300XAgentApiError):
            pass
        finally:
            if writer is not None:
                writer.close()
            if self.task is asyncio.current_task():
                if idle:
                    self.task = None
                    self.status(False)
                else:
                    self.mute(True)

    def stop(self):
        if self.task is not None and self.task is not asyncio.current_task():
            self.task.cancel()
        self.task = None
        while not self.queue.empty():
            self.queue.get_nowait()

    async def close(self):
        self.stop()
        await asyncio.gather(*self.jobs, return_exceptions=True)

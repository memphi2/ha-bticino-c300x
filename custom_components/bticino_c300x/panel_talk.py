"""One explicitly requested microphone capture for a live entrance view."""

import asyncio
import logging
from contextlib import aclosing
from time import monotonic

import av

from ._api_mic import MIC_MAX_SECONDS
from .api_errors import C300XAgentApiConnectionError, C300XAgentApiError

_LOGGER = logging.getLogger(__name__)


async def _open(api, releasing):
    # The agent may still be releasing the panel's own loudspeaker.
    deadline = monotonic() + 5
    while True:
        try:
            return await api.async_open_mic()
        except C300XAgentApiConnectionError as err:
            if not releasing or err.agent_state != "mic_announcement_busy" or monotonic() >= deadline:
                raise
            await asyncio.sleep(0.3)


async def _speak(capture, push):
    convert = av.AudioResampler(format="s16", layout="stereo", rate=48000, frame_size=960)
    async with asyncio.timeout(MIC_MAX_SECONDS), aclosing(capture.audio()) as audio:
        async for part in audio:
            if not part:
                continue
            frame = av.AudioFrame(format="s16", layout="mono", samples=len(part) // 2)
            frame.sample_rate = 16000
            frame.planes[0].update(part)
            for speech in convert.resample(frame):
                if not push(speech):
                    return


class PanelTalk:
    """The camera offers and withdraws a voice target for this view only."""

    def __init__(self, view, index):
        self.view = view
        self.index = index
        self.speaker = view.speaker
        self.owner = asyncio.current_task()
        self.source = None
        self.task = None

    def _tell(self, state):
        if self.view.task is self.owner:
            self.view.writer.write(f"TALK {self.index} {state}\n".encode())

    def offer(self, source):
        self.source = source
        self._tell(1)

    def withdraw(self):
        self.source = None
        self.stop()
        self._tell(0)

    def stop(self):
        if self.task and not self.task.cancelling():
            self.task.cancel()

    def control(self, message):
        if message == f"T {self.index} 0":
            self.stop()
        elif (
            message == f"T {self.index} 1"
            and self.source is not None
            and self.view.task is self.owner
            and self.task is None
        ):
            self.task = asyncio.create_task(self._run(self.source))
            self.task.add_done_callback(self._done)

    def _done(self, task):
        self.task = None
        if self.source is not None:
            self._tell(1)
        if not task.cancelled() and (err := task.exception()):
            _LOGGER.warning("Panel microphone failed (%s)", type(err).__name__)

    async def close(self):
        if self.source is not None:
            self.withdraw()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self, source):
        try:
            await self._capture(source)
        finally:
            self.speaker.paused = False

    async def _capture(self, source):
        api = self.speaker.api
        capture = None
        try:
            async with asyncio.timeout(10):
                push = await source.start()
                if push is None or self.source is not source:
                    return
                releasing = self.speaker.task is not None
                self.speaker.paused = True
                await self.speaker.close()
                self.speaker.status(False)
                capture = await _open(api, releasing)
            if self.source is source and self.view.task is self.owner:
                self._tell(2)
                await _speak(capture, push)
        except (C300XAgentApiError, OSError, ValueError) as err:
            _LOGGER.debug("Panel microphone ended (%s)", type(err).__name__)
        finally:
            if capture:
                capture.close()
            source.stop()
            if capture and self.source is source and self.view.task is self.owner:
                self._tell(1)
                # Wait for the agent to restore its sound path, never stop Assist.
                try:
                    async with asyncio.timeout(8):
                        while True:
                            if not (await api.async_mic_status())["busy"]:
                                break
                            await asyncio.sleep(0.2)
                except (C300XAgentApiError, TimeoutError):
                    self.speaker.mute(True)

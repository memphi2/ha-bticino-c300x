"""One push-to-talk session owned by the open panel, never by a tile."""

import asyncio
import time

from homeassistant.exceptions import HomeAssistantError

from .assist_display import display_satellite
from .smart_home import ASSIST, _text


def panel_satellite(entry):
    return display_satellite(entry) if entry.options.get(ASSIST, True) else None


class PanelVoice:
    def __init__(self, entry, stream):
        self.entry = entry
        self.stream = stream
        self.task = None
        self.error = None
        self.next_level = 0.0
        self.last = b""

    @property
    def enabled(self):
        return panel_satellite(self.entry) is not None

    def show(self, state, value=0, words=None):
        if self.stream is None:
            return
        data = f"ASSIST {state} {value}\n"
        if words and isinstance(words, str) and words.strip():
            data += f"SAID {int(state == 3)} {_text(words)}\n"
        line = data.encode()
        if self.last != line:
            self.last = line
            try:
                self.stream.write(line)
            except (OSError, RuntimeError):
                self.stream = None

    def audio(self, pcm):
        now = time.monotonic()
        if now < self.next_level or len(pcm) < 2:
            return
        self.next_level = now + 0.125
        samples = memoryview(pcm)[:len(pcm) & ~1].cast("h")
        peak = max(max(samples), -min(samples))
        self.show(1, min(100, peak // 160))

    def event(self, kind, data):
        if kind == "stt-start":
            self.show(1)
        elif kind == "stt-end":
            self.show(2, words=(data.get("stt_output") or {}).get("text"))
        elif kind == "intent-end":
            response = (data.get("intent_output") or {}).get("response") or {}
            plain = (response.get("speech") or {}).get("plain") or {}
            self.show(3, words=plain.get("speech"))
        elif kind == "error":
            self.error = 1 if data.get("code") == "stt-no-text-recognized" else 3

    def start(self):
        if not self.enabled or self.task and not self.task.done():
            return
        self.task = asyncio.create_task(self._run())

    async def _run(self):
        self.error = None
        try:
            satellite = panel_satellite(self.entry)
            if satellite is None:
                return
            self.show(1)
            await satellite.async_panel_conversation(self)
            if self.error:
                self.show(4, self.error)
                await asyncio.sleep(3)
        except HomeAssistantError:
            self.show(4, 2)
            await asyncio.sleep(3)
        finally:
            self.show(0)

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def close(self):
        self.stream = None
        await self.stop()

"""One microphone for an admitted live camera, never on a preview."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from test_panel_camera import view

from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.panel_sound import Samples, Speaker
from custom_components.bticino_c300x.panel_talk import PanelTalk


@pytest.mark.parametrize("end", ["button", "navigation", "withdraw", "ring"])
def test_wall_mic_only_during_current_view(end):
    async def run():
        handler = view({})
        handler.task = asyncio.current_task()
        heard = asyncio.Event()
        frames = []

        async def audio():
            yield b"\x00\x20" * 800
            await asyncio.Event().wait()

        def push(frame):
            frames.append(frame)
            heard.set()
            return end != "ring"

        capture = NS(audio=audio, close=Mock())
        api = NS(
            async_open_mic=AsyncMock(return_value=capture),
            async_mic_status=AsyncMock(return_value={"busy": False}),
        )
        handler.speaker = speaker = Speaker(api, 81, handler)
        handler.talk = talk = PanelTalk(handler, 81)
        handler.control("T 81 1")
        source = NS(start=AsyncMock(return_value=push), stop=Mock())
        talk.offer(source)
        handler.control("T 80 1")
        assert talk.task is None
        api.async_open_mic.assert_not_called()
        handler.control("T 81 1")
        handler.control("T 81 1")
        task = talk.task
        await asyncio.wait_for(heard.wait(), 1)
        if end != "ring":
            assert speaker.paused
            speaker.offer(Samples(b"unused"))
            assert speaker.task is None and speaker.queue.empty()
        if end == "navigation":
            handler.task = None
            await talk.close()
        elif end == "withdraw":
            talk.withdraw()
        elif end == "button":
            handler.control("T 81 0")
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 1)
        assert not speaker.paused and speaker.enabled
        api.async_open_mic.assert_awaited_once_with()
        assert frames[0].sample_rate == 48000 and frames[0].samples == 960
        assert frames[0].layout.name == "stereo" and any(bytes(frames[0].planes[0]))
        capture.close.assert_called_once()
        source.stop.assert_called_once()
        handler.writer.write.assert_any_call(b"TALK 81 2\n")
        await talk.close()

    asyncio.run(run())


def test_busy_mic_does_not_take_over_or_retry():
    async def run():
        handler = view({})
        handler.task = asyncio.current_task()
        api = NS(async_open_mic=AsyncMock(side_effect=C300XAgentApiConnectionError(
            "busy", agent_state="mic_busy"
        )))
        handler.muted = True
        handler.speaker = Speaker(api, 81, handler)
        talk = PanelTalk(handler, 81)
        talk.offer(NS(start=AsyncMock(return_value=Mock()), stop=Mock()))
        talk.control("T 81 1")
        await talk.task
        assert not handler.speaker.enabled and not handler.speaker.paused
        api.async_open_mic.assert_awaited_once()
        assert all(c.args[0] != b"TALK 81 2\n" for c in handler.writer.write.call_args_list)

    asyncio.run(run())

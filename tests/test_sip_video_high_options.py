"""High video routing is independent of the encoder settings and of SIP audio."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from custom_components.bticino_c300x.api import C300XAgentApiError
from custom_components.bticino_c300x.const import CONF_VIDEO_ENABLED
from tests.test_config_flow_helpers import _options_flow
from tests.test_options_display_menu import _entry


def test_only_supported_stations_offer_the_next_session_switches() -> None:
    async def exercise() -> None:
        entry = _entry()
        entry.data[CONF_VIDEO_ENABLED] = True
        saved = {"ok": True, "ring_high": True, "outdoor_high": False}
        wanted = {"ring_high": False, "outdoor_high": True}
        api = SimpleNamespace(async_sip_video_high=AsyncMock(side_effect=[saved, saved, {"ok": True, **wanted}]))
        entry.runtime_data = SimpleNamespace(api=api, capabilities={"maintenance": {"supported": True}})
        flow = _options_flow(entry)
        assert "sip_video_high" not in (await flow.async_step_video_audio())["menu_options"]
        entry.runtime_data.capabilities["maintenance"]["sip_video_high"] = True
        assert "sip_video_high" in (await flow.async_step_video_audio())["menu_options"]
        form = await flow.async_step_sip_video_high()
        assert form["data_schema"]({}) == {"ring_high": True, "outdoor_high": False}
        result = await flow.async_step_sip_video_high(wanted)
        assert result["step_id"] == "video_audio"
        api.async_sip_video_high.assert_awaited_with(wanted)
        assert not entry.options

    asyncio.run(exercise())


def test_save_failure_does_not_confirm_or_discard_the_selection() -> None:
    async def exercise() -> None:
        entry = _entry()
        entry.data[CONF_VIDEO_ENABLED] = True
        api = SimpleNamespace(async_sip_video_high=AsyncMock(side_effect=[
            {"ok": True, "ring_high": False, "outdoor_high": False},
            C300XAgentApiError("write failed"),
        ]))
        entry.runtime_data = SimpleNamespace(
            api=api, capabilities={"maintenance": {"supported": True, "sip_video_high": True}},
        )
        result = await _options_flow(entry).async_step_sip_video_high({"ring_high": True, "outdoor_high": False})
        assert result["errors"] == {"base": "camera_quality_failed"}
        assert result["data_schema"]({}) == {"ring_high": True, "outdoor_high": False}

    asyncio.run(exercise())

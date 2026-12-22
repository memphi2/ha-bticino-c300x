"""Panel Assist is independent of the station's other voice entry points."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

from custom_components.bticino_c300x import panel_voice
from tests.test_ha_dashboard_page import _step
from tests.test_panel_tile_options import _flow


def test_assist_switch_survives_other_panel_saves(monkeypatch):
    entry, flow = _flow(monkeypatch)
    for enabled in (False, True):
        schema = _step(flow, "panel_pages")["data_schema"]
        values = schema({})
        assert values["display"]["smart_home_assist"] is not enabled
        values["display"]["smart_home_assist"] = enabled
        assert _step(flow, "panel_pages", schema(values))["step_id"] == "display"
        assert entry.options.get("smart_home_assist", True) is enabled
        values = _step(flow, "panel_pages")["data_schema"]({})
        values["pages"][0]["tile_edits"] = {"light.desk": {"name": "Desk" if enabled else "Lamp"}}
        assert _step(flow, "panel_pages", values)["step_id"] == "display"
        assert entry.options.get("smart_home_assist", True) is enabled


def test_disabled_panel_cannot_start_assist_from_an_old_gesture(monkeypatch):
    entry = SimpleNamespace(options={})
    satellite = SimpleNamespace(async_panel_conversation=AsyncMock())
    monkeypatch.setattr(panel_voice, "display_satellite", lambda _: satellite)

    async def run():
        voice = panel_voice.PanelVoice(entry, BytesIO())
        assert voice.enabled
        voice.start()
        entry.options = {"smart_home_assist": False}
        await voice.task
        satellite.async_panel_conversation.assert_not_awaited()
        for panel in (voice, panel_voice.PanelVoice(entry, BytesIO())):
            assert not panel.enabled
            previous = panel.task
            panel.start()
            assert panel.task is previous

    asyncio.run(run())

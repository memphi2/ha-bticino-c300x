"""The station camera follows views it did not start: a fixed path's, and their ends."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from custom_components.bticino_c300x.camera import C300XDoorbellCamera
from custom_components.bticino_c300x.capabilities import (
    events_for_capabilities,
    ha_event_types_for_capabilities,
)
from custom_components.bticino_c300x.const import CONF_EVENT_WEBHOOK_TOKEN
from custom_components.bticino_c300x.data import C300XEventState
from custom_components.bticino_c300x.event_types import HA_EVENT_TYPES
from custom_components.bticino_c300x.webhook import _async_handle_agent_event
from tests.test_camera import _FakeApi, _FakeEntry, _FakeRuntimeData
from tests.test_identity_migration_registries import _hass
from tests.test_webhook import _FakeRequest

ROOT = Path(__file__).resolve().parents[1]
IDLE = {"available": True, "window_available": False, "media_owner": "idle",
        "bridge": {"media_owner": "idle", "clients": 0, "view": None}}


def _fixed_view(source: str, joins: bool) -> dict[str, Any]:
    """A fixed path's view: the agent owns the media, no doorbell event told HA."""
    return {
        "available": True, "window_available": True, "media_owner": "agent",
        "bridge": {"media_owner": "agent", "media_active": True, "call_active": True, "clients": 1,
                   "unit_view_clients": 1, "view": {"source": source, "fixed": True, "station_joins": joins}},
    }


class _ViewApi(_FakeApi):
    def __init__(self) -> None:
        super().__init__()
        self.status: dict[str, Any] = IDLE

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        return self.status


def test_the_agent_names_the_view_event_home_assistant_subscribes() -> None:
    header = (ROOT / "native_agent/src/video_rtsp.h").read_text(encoding="utf-8")
    agent = re.search(r'#define C300X_VIEW_CHANGED_EVENT "([a-z_.]+)"', header)
    assert agent is not None
    assert agent.group(1) in events_for_capabilities({"doorbell_video": True})
    # A state push for the cameras, not a doorbell event a user automates.
    assert HA_EVENT_TYPES[agent.group(1)] not in ha_event_types_for_capabilities({"doorbell_video": True})


def test_the_station_camera_follows_a_fixed_view_through_the_agent_event(tmp_path) -> None:
    """The view's start and both of its ends (its owner leaves; the station
    ends it after 30 s, its bus end frame following) reach view_unit,
    view_station_joins and the media state the cards decide by."""

    async def run() -> None:
        hass = await _hass(tmp_path)
        try:
            api = _ViewApi()
            event_state = C300XEventState()
            entry = _FakeEntry(data={CONF_EVENT_WEBHOOK_TOKEN: "event-token"},
                               runtime_data=_FakeRuntimeData(api=api, event_state=event_state))
            camera = C300XDoorbellCamera(entry)  # type: ignore[arg-type]
            camera.hass = hass
            removers: list[Any] = []
            camera.async_on_remove = removers.append  # type: ignore[method-assign]
            camera.async_write_ha_state = lambda: None  # type: ignore[method-assign]
            await camera.async_added_to_hass()

            async def push(kind: str, data: dict[str, Any]) -> None:
                request = _FakeRequest("event-token", {"type": kind, "data": data})
                response = await _async_handle_agent_event(hass, entry, event_state, request)  # type: ignore[arg-type]
                assert response.status == 200
                await hass.async_block_till_done()

            def facts() -> tuple[Any, ...]:
                attributes = camera.extra_state_attributes
                return attributes["view_unit"], attributes["view_station_joins"], attributes["media_state"]

            assert facts() == (None, False, "idle")
            for source, unit, joins, end in (
                ("/outdoor-units/20/video", "20", True, "owner_leaves"),
                ("/cameras/tvcc_21_2/video", None, False, "station_ends"),
            ):
                api.status = _fixed_view(source, joins)
                await push("video.view_changed", {"view": api.status["bridge"]["view"]})
                assert facts() == (unit, joins, "on_demand_active"), source
                assert camera.extra_state_attributes["video_owner"] == "agent"
                api.status = IDLE
                await push("video.view_changed", {"view": None})
                if end == "station_ends":
                    await push("doorbell.media.closed", {"raw": "*8*3#5#4*20##", "kind": "view"})
                assert facts() == (None, False, "idle"), end
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())

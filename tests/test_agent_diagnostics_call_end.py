"""The diagnostics sensor follows the end of a call without a renewal.

A renewal reads a full snapshot every 300 s. One read during a unit view the
card plays marks the agent's call active, while the camera's media facts --
blind to such views -- stay idle. When the view ended, the camera republished
the same idle facts without a re-render, so the sensor showed
"doorbell_call_active" until the next renewal, up to 300 s later.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.bticino_c300x import agent_diagnostics, call_sync, repair_issues
from custom_components.bticino_c300x._api_calls import normalize_calls
from custom_components.bticino_c300x.agent_diagnostics import (
    async_refresh_agent_diagnostics,
    publish_agent_media_facts,
)
from custom_components.bticino_c300x.const import SIGNAL_AGENT_DIAGNOSTICS_CHANGED
from custom_components.bticino_c300x.data import (
    BticinoC300XRuntimeData,
    C300XConnectionState,
    C300XEventState,
)
from custom_components.bticino_c300x.sensor import C300XAgentDiagnosticsSensor

_BASE = {
    "agent_init_script_present": True,
    "agent_init_link_ok": True,
    "subscription_count": 1,
    "home_assistant_connected_this_run": True,
    "video_running": True,
    "video_bridge_running": True,
    "video_clients": 0,
    "video_bridge_media_active": False,
}
# What the agent reports while the card plays a unit: the scoped play marks
# the call active, the main camera gets no event for it.
_UNIT_VIEW = {**_BASE, "video_call_active": True, "video_bridge_media_active": True}
_IDLE = {**_BASE, "video_call_active": False}
_IDLE_BRIDGE = {"media_owner": "idle", "clients": 0}


class _Api:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.reads = 0

    async def async_diagnostics(self) -> dict[str, Any]:
        self.reads += 1
        return dict(self.payload)


class _Harness:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.api = _Api(_UNIT_VIEW)
        runtime = BticinoC300XRuntimeData(
            api=self.api,  # type: ignore[arg-type]
            event_state=C300XEventState(),
            connection_state=C300XConnectionState(),
            capabilities={"diagnostics": {"supported": True}},
            agent_info={},
            loaded_platforms=(),
        )
        runtime.connection_state.mark_connected()
        self.entry = SimpleNamespace(
            entry_id="entry-1", title="Door", data={"station_id": "c300x-0123456789ab"},
            options={}, runtime_data=runtime,
            async_create_background_task=lambda hass, work, name, **kw: hass.async_create_background_task(
                work, name, **kw
            ),
        )
        self.sensor = C300XAgentDiagnosticsSensor(self.entry)  # type: ignore[arg-type]
        self.sensor.hass = hass
        self.written: list[str] = []
        self.sensor.async_write_ha_state = lambda: self.written.append(self.sensor.native_value)  # type: ignore[method-assign]
        async_dispatcher_connect(
            hass, SIGNAL_AGENT_DIAGNOSTICS_CHANGED, self.sensor._handle_diagnostics_changed
        )

    @property
    def diagnostics(self) -> Any:
        return self.entry.runtime_data.diagnostics

    def station(self, code: int, state: str) -> None:
        call_sync.async_apply_call_event(
            self.hass, self.entry, "station_call_state", {"code": code, "state": state}
        )

    async def settle(self) -> None:
        await self.hass.async_block_till_done(wait_background_tasks=True)

    async def unit_view_snapshot_after_idle_facts(self) -> None:
        """The failing renewal: idle facts, then a snapshot read during a unit view."""

        publish_agent_media_facts(self.hass, self.entry, _IDLE_BRIDGE)
        self.diagnostics.agent_media_facts_updated_at = datetime.now(UTC) - timedelta(seconds=30)
        await async_refresh_agent_diagnostics(self.hass, self.entry)
        await self.settle()
        assert self.sensor.native_value == "doorbell_call_active"
        self.written.clear()


@pytest.fixture(autouse=True)
def _no_repair_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", lambda *_: None)
    monkeypatch.setattr(agent_diagnostics, "_CALL_END_REFRESH_DELAY_SECONDS", 0)


def _run(tmp_path: Path, test: Any) -> None:
    async def run() -> None:
        hass = HomeAssistant(str(tmp_path))
        try:
            await test(_Harness(hass))
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_unchanged_idle_facts_that_take_over_re_render_the_sensor(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        harness.entry.runtime_data.calls.set_calls(
            normalize_calls({"calls": [], "station_state": {"code": 0, "state": "idle"}})
        )
        await harness.unit_view_snapshot_after_idle_facts()

        publish_agent_media_facts(harness.hass, harness.entry, _IDLE_BRIDGE)
        await harness.settle()

        assert harness.written == ["idle"]
        assert harness.api.reads == 1
        # Once the facts lead, a further identical observation is no news.
        publish_agent_media_facts(harness.hass, harness.entry, _IDLE_BRIDGE)
        await harness.settle()
        assert harness.written == ["idle"]

    _run(tmp_path, test)


def test_the_end_of_the_call_reads_the_diagnostics_once(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        harness.station(3, "viewing")
        harness.station(6, "conversation")
        await harness.unit_view_snapshot_after_idle_facts()
        harness.api.payload = _IDLE

        harness.station(0, "idle")
        call_sync.async_apply_call_event(
            harness.hass, harness.entry, "call_ended",
            {"call_id": "0123abcd-1", "unit": "20", "kind": "view", "reason": "hangup"},
        )
        await harness.settle()

        assert harness.api.reads == 2
        assert harness.written == ["idle"]
        assert harness.sensor.native_value == "idle"

    _run(tmp_path, test)


def test_a_running_unit_view_is_not_shown_as_idle(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        harness.station(3, "viewing")
        harness.station(6, "conversation")
        await harness.unit_view_snapshot_after_idle_facts()

        # The camera confirms its idle view while the unit view still runs.
        publish_agent_media_facts(harness.hass, harness.entry, _IDLE_BRIDGE)
        await harness.settle()

        assert harness.sensor.native_value == "doorbell_call_active"
        assert harness.written == []
        assert harness.api.reads == 1

    _run(tmp_path, test)


def test_a_snapshot_from_before_the_call_does_not_speak_for_it(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        await harness.unit_view_snapshot_after_idle_facts()
        harness.diagnostics.agent_diagnostics_updated_at = datetime.now(UTC) - timedelta(seconds=10)
        harness.station(2, "ringing")

        publish_agent_media_facts(harness.hass, harness.entry, _IDLE_BRIDGE)
        await harness.settle()

        assert harness.written == ["idle"]

    _run(tmp_path, test)

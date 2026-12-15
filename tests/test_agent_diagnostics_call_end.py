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
from custom_components.bticino_c300x.api_errors import C300XAgentApiError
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


# The agent a moment after a call: the call is over, its RTSP client is still
# being closed.
_TEARDOWN = {**_IDLE, "video_clients": 1}
_STOPPING = {**_IDLE, "video_bridge_stop_in_progress": True}


class _Api:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.reads = 0
        # Answers for the next reads, before payload takes over again.
        self.queued: list[dict[str, Any]] = []

    async def async_diagnostics(self) -> dict[str, Any]:
        self.reads += 1
        if self.queued:
            return dict(self.queued.pop(0))
        return dict(self.payload)

    # The calls resync: what the agent reports as the station's call state.
    station: dict[str, Any] = {"code": 0, "state": "idle"}

    async def async_calls(self) -> Any:
        return normalize_calls({"calls": [], "station_state": self.station})

    async def async_outdoor_units(self) -> Any:
        raise C300XAgentApiError("not part of this test")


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
    monkeypatch.setattr(agent_diagnostics, "_CALL_END_SETTLE_DELAYS_SECONDS", (0, 0), raising=False)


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


async def _end_call(
    harness: _Harness, payload: dict[str, Any], queued: list[dict[str, Any]]
) -> None:
    harness.station(3, "viewing")
    harness.station(6, "conversation")
    await harness.unit_view_snapshot_after_idle_facts()
    harness.api.payload = payload
    harness.api.queued = queued
    harness.station(0, "idle")
    call_sync.async_apply_call_event(
        harness.hass, harness.entry, "call_ended",
        {"call_id": "0123abcd-1", "unit": "20", "kind": "view", "reason": "hangup"},
    )
    await harness.settle()


def test_a_read_that_still_sees_the_teardown_is_read_again_until_idle(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        await _end_call(harness, _IDLE, [_TEARDOWN, _STOPPING])

        assert harness.api.reads == 4
        assert harness.sensor.native_value == "idle"
        assert harness.written[-1] == "idle"

    _run(tmp_path, test)


def test_a_teardown_that_does_not_settle_is_read_a_bounded_number_of_times(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        await _end_call(harness, _TEARDOWN, [])

        # One read for the unit view, then at most three after the call.
        assert harness.api.reads == 4
        assert harness.sensor.native_value == "rtsp_busy"

    _run(tmp_path, test)


def test_a_new_call_stops_the_teardown_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def test(harness: _Harness) -> None:
        await harness.unit_view_snapshot_after_idle_facts()
        harness.api.payload = _TEARDOWN
        original = agent_diagnostics.async_refresh_agent_diagnostics

        async def read_then_ring(hass: HomeAssistant, entry: Any) -> Any:
            result = await original(hass, entry)
            harness.station(2, "ringing")
            return result

        monkeypatch.setattr(agent_diagnostics, "async_refresh_agent_diagnostics", read_then_ring)
        harness.station(0, "idle")
        await harness.settle()

        # The read after the end, none for the teardown of a ringing station.
        assert harness.api.reads == 2

    _run(tmp_path, test)


async def _snapshot_between_calls_then_ring(harness: _Harness) -> None:
    """A unit-view snapshot from before the next call, then that call rings."""

    await harness.unit_view_snapshot_after_idle_facts()
    harness.diagnostics.agent_diagnostics_updated_at = datetime.now(UTC) - timedelta(seconds=10)
    harness.station(2, "ringing")
    publish_agent_media_facts(harness.hass, harness.entry, _IDLE_BRIDGE)
    await harness.settle()


def test_a_call_end_seen_by_the_resync_starts_the_next_call_afresh(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        harness.station(3, "viewing")
        harness.diagnostics.station_call_since = datetime.now(UTC) - timedelta(seconds=60)
        # The idle callback was lost; the resync finds the station idle.
        await call_sync.async_refresh_calls(harness.hass, harness.entry)
        await harness.settle()

        assert harness.diagnostics.station_call_since is None
        assert harness.api.reads == 1

        await _snapshot_between_calls_then_ring(harness)
        assert harness.written == ["idle"]

    _run(tmp_path, test)


def test_an_agent_restart_forgets_the_start_of_the_call(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        harness.station(6, "conversation")
        harness.diagnostics.station_call_since = datetime.now(UTC) - timedelta(seconds=60)
        harness.api.station = {"code": 2, "state": "ringing"}
        call_sync.async_apply_call_event(harness.hass, harness.entry, "agent_restarted", {})

        assert harness.diagnostics.station_call_since is None

        await harness.settle()
        harness.api.station = {"code": 0, "state": "idle"}
        await _snapshot_between_calls_then_ring(harness)
        assert harness.written == ["idle"]

    _run(tmp_path, test)


def test_the_resync_marks_a_call_it_finds_and_reads_nothing_while_idle(tmp_path: Path) -> None:
    async def test(harness: _Harness) -> None:
        await call_sync.async_refresh_calls(harness.hass, harness.entry)
        await harness.settle()
        # Every renewal resyncs: an idle station that was idle reads nothing.
        assert harness.api.reads == 0

        harness.api.station = {"code": 6, "state": "conversation"}
        await call_sync.async_refresh_calls(harness.hass, harness.entry)

        assert harness.diagnostics.station_call_since is not None

    _run(tmp_path, test)



def test_a_call_end_the_agent_cannot_be_read_for_still_re_renders_the_sensor(tmp_path: Path) -> None:
    """No new snapshot after the call: the end of the call alone changes what is shown.

    During the call, the snapshot read in it outranks the camera's newer idle
    facts. Once the station is idle the facts lead again; when the agent
    cannot be read then, only the re-render shows that.
    """

    async def test(harness: _Harness) -> None:
        harness.station(3, "viewing")
        harness.station(6, "conversation")
        await async_refresh_agent_diagnostics(harness.hass, harness.entry)
        publish_agent_media_facts(harness.hass, harness.entry, _IDLE_BRIDGE)
        await harness.settle()
        assert harness.sensor.native_value == "doorbell_call_active"
        harness.written.clear()

        async def unreachable() -> dict[str, Any]:
            harness.api.reads += 1
            raise C300XAgentApiError("agent unreachable")

        harness.api.async_diagnostics = unreachable  # type: ignore[method-assign]
        harness.station(0, "idle")
        call_sync.async_apply_call_event(
            harness.hass, harness.entry, "call_ended",
            {"call_id": "0123abcd-1", "unit": "20", "kind": "view", "reason": "hangup"},
        )
        await harness.settle()

        # One failed read after the call, no teardown reads for a read that failed.
        assert harness.api.reads == 2
        assert harness.written == ["idle"]
        assert harness.sensor.native_value == "idle"

    _run(tmp_path, test)

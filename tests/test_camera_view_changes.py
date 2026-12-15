"""The station camera follows views it did not start: a fixed path's, and their ends."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera import C300XDoorbellCamera
from custom_components.bticino_c300x.capabilities import events_for_capabilities
from custom_components.bticino_c300x.const import (
    CONF_EVENT_WEBHOOK_TOKEN,
    EVENT_AGENT_EVENT_RECEIVED,
)
from custom_components.bticino_c300x.data import C300XEventState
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
        self.activation: dict[str, Any] = {"ok": True, "audio": False}
        self.failures = 0
        # The next read answers only when released, with the status it started with.
        self.hold: asyncio.Event | None = None

    async def async_activate_doorbell_video(self, audio: bool = True) -> dict[str, Any]:
        return self.activation

    async def async_doorbell_video_status(self) -> dict[str, Any]:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("agent unreachable")
        status, hold, self.hold = self.status, self.hold, None
        if hold is not None:
            await hold.wait()
        return status


def test_the_agent_names_the_view_event_home_assistant_subscribes() -> None:
    header = (ROOT / "native_agent/src/video_rtsp.h").read_text(encoding="utf-8")
    agent = re.search(r'#define C300X_VIEW_CHANGED_EVENT "([a-z_.]+)"', header)
    assert agent is not None
    assert agent.group(1) in events_for_capabilities({"doorbell_video": True})


async def _station_camera(tmp_path: Path) -> tuple[Any, Any, _ViewApi, Any, list[Any]]:
    hass = await _hass(tmp_path)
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

    return hass, camera, api, push, removers


def _facts(camera: Any) -> tuple[Any, ...]:
    attributes = camera.extra_state_attributes
    return attributes["view_unit"], attributes["view_station_joins"], attributes["media_state"]


async def _heartbeat(hass: Any, camera: Any) -> None:
    """The agent's metrics heartbeat, the cadence the camera reconciles on."""

    camera._handle_system_metrics_changed(camera._entry.entry_id)
    await hass.async_block_till_done()


def test_media_proof_push_changes_only_the_matching_live_call(tmp_path) -> None:
    async def run() -> None:
        hass, camera, api, push, removers = await _station_camera(tmp_path)
        try:
            calls = camera._entry.runtime_data.calls = C300XCallRegistry()
            call = {"call_id": "abcdf012-1", "unit": "21_2", "press_seq": 1, "attribution": "caller_frame"}
            calls.apply_event("doorbell_pressed", {**call, "attribution": "pending", "unit": None})
            calls.apply_event("call_caller_identified", call)
            api.failures = 1  # No status request is needed for this push.
            events = []
            hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, events.append)
            for delta in ({"press_seq": 2}, {"press_seq": True}, {"unit": "21_3"}, {"call_id": "abcdf012-2"}):
                await push("video.view_changed", {**call, **delta, "media_unit_confirmed": True})
                assert camera.extra_state_attributes["call_media_unit_confirmed"] is False
            for proof in (True, False):
                await push("video.view_changed", {**call, "media_unit_confirmed": proof})
                a = camera.extra_state_attributes
                assert (a["call_media_unit_confirmed"], a["call_unit"], a["call_attribution"]) == (proof, "21_2", "caller_frame")
            assert not events and api.failures == 1
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_a_lost_view_event_heals_on_the_heartbeat(tmp_path) -> None:
    """The end event never arrives, or the read after an event fails: the
    next heartbeat reads the status, while a view shows or a read failed."""

    async def run() -> None:
        hass, camera, api, push, removers = await _station_camera(tmp_path)
        try:
            api.status = _fixed_view("/outdoor-units/21/video", False)
            await push("video.view_changed", {"view": api.status["bridge"]["view"]})
            assert _facts(camera) == ("21", False, "on_demand_active")
            api.status = IDLE  # Its end event is lost.
            await _heartbeat(hass, camera)
            assert _facts(camera) == (None, False, "idle")
            # Nothing to settle: the heartbeat reads nothing.
            api.failures = 1
            await _heartbeat(hass, camera)
            assert api.failures == 1
            # The read after a start fails; the heartbeat after it reads again.
            api.status = _fixed_view("/outdoor-units/20/video", True)
            await push("video.view_changed", {"view": api.status["bridge"]["view"]})
            assert api.failures == 0 and _facts(camera) == (None, False, "idle")
            await _heartbeat(hass, camera)
            assert _facts(camera) == ("20", True, "on_demand_active")
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_an_older_status_read_does_not_overwrite_a_newer_one(tmp_path) -> None:
    async def run() -> None:
        hass, camera, api, _push, removers = await _station_camera(tmp_path)
        try:
            api.status = _fixed_view("/outdoor-units/21/video", False)
            api.hold = asyncio.Event()
            release = api.hold
            older = asyncio.ensure_future(camera._async_refresh_video_status())
            await asyncio.sleep(0)
            api.status = IDLE
            await camera._async_refresh_video_status()
            assert _facts(camera) == (None, False, "idle")
            release.set()
            assert (await older)["bridge"]["view"] is not None
            assert _facts(camera) == (None, False, "idle")
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_a_read_that_started_before_newer_facts_does_not_overwrite_them(tmp_path) -> None:
    """Every writer shares the read order: an event's facts and a later read
    win over a read (async_update's included) that started before them."""

    async def run() -> None:
        hass, camera, api, push, removers = await _station_camera(tmp_path)
        try:
            api.status = _fixed_view("/outdoor-units/21/video", False)
            await push("video.view_changed", {"view": api.status["bridge"]["view"]})
            assert _facts(camera) == ("21", False, "on_demand_active")
            # A heartbeat read is in flight with the running view; the view's end event comes first.
            api.hold = asyncio.Event()
            release = api.hold
            older = asyncio.ensure_future(camera._async_refresh_video_status())
            await asyncio.sleep(0)
            api.status = IDLE
            await push("doorbell.media.closed", {"raw": "*8*3#5#4*21##", "kind": "view"})
            assert _facts(camera) == (None, False, "idle")
            release.set()
            await older
            assert _facts(camera) == (None, False, "idle")
            # HA's own update request reads in the same order.
            api.status = _fixed_view("/outdoor-units/21/video", False)
            api.hold = asyncio.Event()
            release = api.hold
            update = asyncio.ensure_future(camera.async_update())
            await asyncio.sleep(0)
            api.status = IDLE
            await camera._async_refresh_video_status()
            release.set()
            await update
            assert _facts(camera) == (None, False, "idle")
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_the_view_event_stays_out_of_the_logbook_and_recorder(tmp_path) -> None:
    """A state push for the cameras: it reaches them, but fires no bus event
    the logbook describes or the recorder stores."""

    async def run() -> None:
        hass, camera, api, push, removers = await _station_camera(tmp_path)
        try:
            fired: list[Any] = []
            removers.append(hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, fired.append))
            api.status = _fixed_view("/outdoor-units/21/video", False)
            await push("video.view_changed", {"view": api.status["bridge"]["view"]})
            assert _facts(camera) == ("21", False, "on_demand_active")
            assert fired == []
            await push("doorbell.media.closed", {"raw": "*8*3#5#4*21##", "kind": "view"})
            assert [event.data.get("event_type") for event in fired] == ["doorbell_media_closed"]
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_a_station_start_passes_its_own_outcome_to_the_card(tmp_path) -> None:
    """The activation answer says whether the start joined a fixed view: the
    camera shows it while that view runs, whatever station_joins said before."""

    async def run() -> None:
        hass, camera, api, push, removers = await _station_camera(tmp_path)
        try:
            # A stale fact: the status read before the start said it would take over.
            api.status = _fixed_view("/outdoor-units/20/video", False)
            api.activation = {"ok": True, "audio": True, "view_joined": True}
            await camera._rtsp_orchestrator.async_warmup_video(audio=False)
            assert camera.extra_state_attributes["view_joined"] is True
            # The joined view ends: a later start says anew.
            api.status = IDLE
            await push("video.view_changed", {"view": None})
            assert camera.extra_state_attributes["view_joined"] is False
            api.status = _fixed_view("/outdoor-units/21/video", False)
            api.activation = {"ok": True, "audio": True, "view_taken_over": True}
            await camera._rtsp_orchestrator.async_warmup_video(audio=False)
            assert camera.extra_state_attributes["view_joined"] is False
            # Joined again; that view ends and another fixed view starts with
            # no read in between that showed none: the new one was not joined.
            api.status = _fixed_view("/outdoor-units/20/video", True)
            api.activation = {"ok": True, "audio": True, "view_joined": True}
            await camera._rtsp_orchestrator.async_warmup_video(audio=False)
            assert camera.extra_state_attributes["view_joined"] is True
            api.status = _fixed_view("/cameras/tvcc_21_2/video", False)
            await push("video.view_changed", {"view": api.status["bridge"]["view"]})
            assert camera.extra_state_attributes["view_joined"] is False
            await _heartbeat(hass, camera)
            assert camera.extra_state_attributes["view_joined"] is False
            for remove in removers:
                remove()
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_the_station_camera_follows_a_fixed_view_through_the_agent_event(tmp_path) -> None:
    """The view's start and both of its ends (its owner leaves; the station
    ends it after 30 s, its bus end frame following) reach view_unit,
    view_station_joins and the media state the cards decide by."""

    async def run() -> None:
        hass, camera, api, push, removers = await _station_camera(tmp_path)
        try:

            def facts() -> tuple[Any, ...]:
                return _facts(camera)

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

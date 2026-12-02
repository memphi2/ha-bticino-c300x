"""The station shows one view: joining it, and a user's start of another unit taking it over."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS, WebRTCAnswer
from homeassistant.config_entries import ConfigEntryState

from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera_media.closed_window import (
    closed_window_bridge_status,
)
from custom_components.bticino_c300x.camera_media.rtsp_policy import (
    RtspAdmissionKind,
    RtspConsumer,
    decide_rtsp_admission,
    rtsp_resource_snapshot_from_status,
)
from custom_components.bticino_c300x.camera_media.view_takeover import (
    VIEW_TAKEN_OVER,
    note_activation,
    running_view_attributes,
)
from custom_components.bticino_c300x.camera_units import StationCallCamera
from custom_components.bticino_c300x.data import C300XRuntimeResources
from custom_components.bticino_c300x.unit_platforms import C300XUnitCamera
from tests.test_identity_migration_registries import _entry, _hass
from tests.test_unit_camera_provider_lifecycle import _units


def test_a_unit_view_is_no_station_consumer() -> None:
    """The station path joins a running unit view: only other clients make the station busy."""

    def decide(bridge):
        status = {"media_owner": "agent", "bridge": {"media_owner": "agent", "max_clients": 1, **bridge}}
        return decide_rtsp_admission(RtspConsumer.DOORBELL_CARD, rtsp_resource_snapshot_from_status(status))

    assert decide({"clients": 1, "unit_view_clients": 1}).allowed is True
    assert decide({"clients": 2, "unit_view_clients": 1}).kind is RtspAdmissionKind.DENY_BUSY
    assert decide({"clients": 1}).kind is RtspAdmissionKind.DENY_BUSY
    # Counts that do not fit are no proof of an idle station.
    assert decide({"clients": 1, "unit_view_clients": 2}).kind is RtspAdmissionKind.DENY_BUSY
    assert decide({"clients": 1, "unit_view_clients": -1}).kind is RtspAdmissionKind.DENY_BUSY
    assert rtsp_resource_snapshot_from_status({"bridge": {"clients": -1}}).rtsp_clients == -1


def test_an_activation_that_ended_a_unit_view_closes_the_fixed_viewers() -> None:
    resources = C300XRuntimeResources()
    closed = Mock()
    resources.fixed_view_closers[object()] = closed
    note_activation(SimpleNamespace(resources=resources), {"ok": True})
    note_activation(SimpleNamespace(api=None), {"ok": True, "view_taken_over": True})
    closed.assert_not_called()
    note_activation(SimpleNamespace(resources=resources), {"ok": True, "view_taken_over": True})
    closed.assert_called_once_with(VIEW_TAKEN_OVER)


# "ambiguous": a view the agent cannot name, e.g. two units dial one address.
@pytest.mark.parametrize("running", ["/outdoor-units/20/video", "/outdoor-units/21/video", "ambiguous", None])
def test_a_unit_start_takes_over_another_units_view_and_joins_its_own(tmp_path, monkeypatch, running):
    """The agent's status names the running view: a start of another source
    takes it over, one of the same source joins it. No probe connection is
    opened: it would count as an RTSP client of the agent."""

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front", "agent_host": "front", "video_enabled": True}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            registry = C300XCallRegistry()
            registry.set_units(_units(True))
            resources = C300XRuntimeResources()
            resources.prepare_doorbell_video_stop = AsyncMock()
            statuses: list[dict] = []
            api = SimpleNamespace(
                async_doorbell_video_status=AsyncMock(side_effect=lambda: statuses.pop(0) if len(statuses) > 1
                                                      else statuses[0]),
                async_stop_doorbell_video=AsyncMock(),
            )
            entry.runtime_data = SimpleNamespace(
                calls=registry, capabilities={"unit_stream": True}, api=api, resources=resources,
                connection_state=SimpleNamespace(available=True),
            )
            probed = []

            async def no_connection(*args, **kwargs):
                probed.append(args)
                raise OSError("no probe")

            monkeypatch.setattr(asyncio, "open_connection", no_connection)
            front = C300XUnitCamera(entry, registry.units["20"])
            side = C300XUnitCamera(entry, registry.units["21"])
            front.hass = side.hass = hass

            async def accept(_camera, _sdp, _session, deliver):
                deliver(WebRTCAnswer("answer"))

            provider = SimpleNamespace(
                async_is_supported=lambda _url: True, async_handle_async_webrtc_offer=AsyncMock(side_effect=accept),
                async_close_session=Mock(),
            )
            hass.data[DATA_WEBRTC_PROVIDERS] = [provider]
            resources.fixed_view_closers[front] = front._close_taken_over
            resources.fixed_view_closers[side] = side._close_taken_over
            shown, joined = [], []
            statuses[:] = [{"bridge": {"clients": 0}}]  # Idle: front starts its own view.
            await front.async_handle_async_webrtc_offer("sdp", "running", shown.append)
            assert shown == [WebRTCAnswer("answer")]
            view = {"source": None if running == "ambiguous" else running, "fixed": True} if running else None
            statuses[:] = [{"bridge": {"media_active": True, "clients": 1, "view": view}}, {"bridge": {"clients": 0}}]
            await side.async_handle_async_webrtc_offer("sdp", "new", joined.append)

            assert probed == []
            assert joined == [WebRTCAnswer("answer")]
            if running in ("/outdoor-units/21/video", None):
                assert "running" in front._fixed_offers
                resources.prepare_doorbell_video_stop.assert_not_awaited()
                api.async_stop_doorbell_video.assert_not_awaited()
                return
            assert "running" not in front._fixed_offers and "new" in side._fixed_offers
            assert shown[-1].as_dict() == {"type": "closed", "reason": VIEW_TAKEN_OVER}
            provider.async_close_session.assert_called_once_with("running")
            resources.prepare_doorbell_video_stop.assert_awaited_once_with(VIEW_TAKEN_OVER)
            api.async_stop_doorbell_video.assert_awaited_once()
        finally:
            await hass.async_stop()

    asyncio.run(run())


@pytest.mark.parametrize(("view", "unit"), [
    ({"source": "/outdoor-units/21/video", "fixed": True, "station_joins": False}, "21"),
    ({"source": "/outdoor-units/20/video", "fixed": True, "station_joins": True}, "20"),
    ({"source": "/outdoor-units/20_1/video", "fixed": False, "station_joins": False}, "20_1"),
    ({"source": "/cameras/tvcc_21_2/video", "fixed": True, "station_joins": False}, None),
    ({"source": None, "fixed": False, "station_joins": False}, None),
    ({"source": "/outdoor-units/21/video/x", "fixed": True, "station_joins": "yes"}, None),
    (None, None),
    ("/outdoor-units/21/video", None),
])
def test_the_station_camera_names_the_unit_the_running_view_shows(view, unit) -> None:
    """Cards join only a view the agent names: a unit card its unit's, a station card one it says it joins.
    A closed window forgets it."""

    bridge = {"media_active": True, "view": view}
    joins = isinstance(view, dict) and view["station_joins"] is True
    assert running_view_attributes(bridge) == {"view_unit": unit, "view_station_joins": joins, "view_joined": False}
    # A start's own outcome counts only while the fixed view it joined runs.
    fixed = isinstance(view, dict) and view["fixed"] is True
    joined = view if isinstance(view, dict) else {"source": "/outdoor-units/21/video"}
    assert running_view_attributes(bridge, joined)["view_joined"] is fixed
    assert running_view_attributes(bridge, {"source": "/outdoor-units/22/video"})["view_joined"] is False
    entry = SimpleNamespace(runtime_data=SimpleNamespace(calls=None), data={}, options={})
    station = SimpleNamespace(hass=None, _entry=entry, _bridge_status=bridge)
    assert StationCallCamera._call_attributes(station)["view_unit"] == unit
    assert StationCallCamera._call_attributes(station)["view_station_joins"] is joins
    assert running_view_attributes(closed_window_bridge_status(bridge), joined) == {
        "view_unit": None, "view_station_joins": False, "view_joined": False}

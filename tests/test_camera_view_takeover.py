"""The station shows one view: joining it, and a user's start of another unit taking it over."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS, WebRTCAnswer
from homeassistant.config_entries import ConfigEntryState

from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera_media import view_takeover
from custom_components.bticino_c300x.camera_media.rtsp_policy import (
    RtspAdmissionKind,
    RtspConsumer,
    decide_rtsp_admission,
    rtsp_resource_snapshot_from_status,
)
from custom_components.bticino_c300x.camera_media.view_takeover import (
    VIEW_OTHER_UNIT,
    VIEW_TAKEN_OVER,
    async_rtsp_refusal,
    note_activation,
)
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


async def _agent(response: bytes):
    requests: list[bytes] = []

    async def handle(reader, writer):
        requests.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(response)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], requests


@pytest.mark.parametrize(("response", "expected"), [
    (b"RTSP/1.0 453 Not Enough Bandwidth\r\nCSeq: 1\r\nX-C300X-Refusal: view_other_unit\r\n\r\n", VIEW_OTHER_UNIT),
    (b"RTSP/1.0 453 Not Enough Bandwidth\r\nCSeq: 1\r\n\r\n", None),
    (b"RTSP/1.0 200 OK\r\nCSeq: 1\r\nX-C300X-Refusal: view_other_unit\r\n\r\n", None),
])
def test_the_refusal_comes_from_the_agents_describe_answer(response, expected) -> None:
    async def run():
        server, port, requests = await _agent(response)
        async with server:
            url = f"rtsp://user%40x:p%3Ass@127.0.0.1:{port}/outdoor-units/21/video"
            assert await async_rtsp_refusal(url) == expected
        request = requests[0].decode()
        assert request.startswith(f"DESCRIBE rtsp://127.0.0.1:{port}/outdoor-units/21/video RTSP/1.0\r\n")
        assert "Authorization: Basic dXNlckB4OnA6c3M=\r\n" in request
        assert "p:ss" not in request

    asyncio.run(run())


def test_an_unreachable_agent_is_no_refusal() -> None:
    async def run():
        server, port, _ = await _agent(b"")
        server.close()
        await server.wait_closed()
        assert await async_rtsp_refusal(f"rtsp://127.0.0.1:{port}/outdoor-units/21/video") is None

    asyncio.run(run())


def test_an_activation_that_ended_a_unit_view_closes_the_fixed_viewers() -> None:
    resources = C300XRuntimeResources()
    closed = Mock()
    resources.fixed_view_closers[object()] = closed
    note_activation(SimpleNamespace(resources=resources), {"ok": True})
    note_activation(SimpleNamespace(api=None), {"ok": True, "view_taken_over": True})
    closed.assert_not_called()
    note_activation(SimpleNamespace(resources=resources), {"ok": True, "view_taken_over": True})
    closed.assert_called_once_with(VIEW_TAKEN_OVER)


@pytest.mark.parametrize("refusal", [VIEW_OTHER_UNIT, None])
def test_a_unit_start_takes_over_another_units_view_and_joins_its_own(tmp_path, monkeypatch, refusal):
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

            async def refusal_of(url):
                probed.append(url)
                return refusal

            monkeypatch.setattr(view_takeover, "async_rtsp_refusal", refusal_of)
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
            assert probed == [] and shown == [WebRTCAnswer("answer")]
            statuses[:] = [{"bridge": {"media_active": True, "clients": 1}}, {"bridge": {"clients": 0}}]
            await side.async_handle_async_webrtc_offer("sdp", "new", joined.append)

            assert probed[-1].endswith("/outdoor-units/21/video")
            assert joined == [WebRTCAnswer("answer")]
            if refusal is None:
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

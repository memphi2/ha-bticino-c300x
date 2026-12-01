"""An outdoor unit's camera talks like the station camera: the browser's microphone goes to its backchannel."""

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS, WebRTCAnswer
from homeassistant.config_entries import ConfigEntryState

from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x.agent_contracts import Call
from custom_components.bticino_c300x.call_registry import C300XCallRegistry
from custom_components.bticino_c300x.camera_media import ha_compat
from custom_components.bticino_c300x.const import CONF_NATIVE_TWO_WAY_AUDIO
from custom_components.bticino_c300x.unit_platforms import C300XUnitCamera
from tests.test_identity_migration_registries import _entry, _hass

MIC = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendrecv\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n"
LISTEN = MIC.replace("a=sendrecv", "a=recvonly")


@dataclass(frozen=True, kw_only=True)
class _Capabilities:
    two_way_audio: bool = False


def _registry():
    registry = C300XCallRegistry()
    registry.set_units(normalize_outdoor_units({"default_unit": "20", "units": [
        {"id": "20", "where": "20", "default": True, "unit_stream_supported": True},
        {"id": "21", "where": "21", "unit_stream_supported": True},
    ]}))
    return registry


def _go2rtc_running_producer_url(source: str) -> str:
    """The URL go2rtc 1.9.14/1.9.15 reports for a connected RTSP producer.

    internal/rtsp/rtsp.go cuts the `#` options off before rtsp.NewClient, and
    Producer.MarshalJSON reports the connection's URL while it runs. HA's go2rtc
    provider re-adds the stream when no producer reports stream_source exactly.
    """
    return source.partition("#")[0]


@pytest.mark.parametrize(("talk", "unit", "expected"), [
    (True, "21", "/outdoor-units/21/video"),
    (True, "20", "/outdoor-units/20/video"),
    (False, "21", "/outdoor-units/21/video"),
    (None, "21", "/outdoor-units/21/video"),
])
def test_unit_view_has_one_source_for_every_consumer(tmp_path, talk, unit, expected):
    """go2rtc keeps one producer per URL: offers with and without a microphone,
    and HA's own stream source (preload), must name the same URL, and the
    running producer must still report it, else go2rtc opens a second
    connection to the agent's fixed path of this unit."""

    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front", "agent_host": "front", "video_enabled": True}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            registry = _registry()
            capabilities = {"unit_stream": True}
            if talk is not None:
                capabilities["unit_stream_talk"] = talk
            entry.runtime_data = SimpleNamespace(
                calls=registry, capabilities=capabilities, connection_state=SimpleNamespace(available=True),
            )
            camera = C300XUnitCamera(entry, registry.units[unit])
            camera.hass = hass
            sources = []

            async def accept(entity, _sdp, _session, deliver):
                sources.append(await entity.stream_source())
                deliver(WebRTCAnswer("answer"))

            hass.data[DATA_WEBRTC_PROVIDERS] = [SimpleNamespace(
                async_is_supported=lambda _url: True, async_handle_async_webrtc_offer=AsyncMock(side_effect=accept),
                async_close_session=Mock(),
            )]
            for session, offer in (("talks", MIC), ("listens", LISTEN)):
                send = Mock()
                await camera.async_handle_async_webrtc_offer(offer, session, send)
                send.assert_called_once_with(WebRTCAnswer("answer"))
            sources.append(await camera.stream_source())
            assert sources[0].startswith("rtsp://front:") and sources[0].endswith(expected)
            assert sources == [sources[0]] * 3
            assert _go2rtc_running_producer_url(sources[0]) == sources[0]
            # An answered live view tells cards that a start beside it only listens.
            assert camera.extra_state_attributes["live_view"] is True
            camera.close_webrtc_session("talks")
            assert camera.extra_state_attributes["live_view"] is True
            camera.close_webrtc_session("listens")
            assert "live_view" not in camera.extra_state_attributes
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_ring_preview_stays_video_only_with_a_microphone(tmp_path):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front", "agent_host": "front", "video_enabled": True}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            registry = _registry()
            call_id = "abcdef01-1"
            registry.calls[call_id] = Call(call_id, "ring", "ringing", "21", "caller_frame", None, None, press_seq=1)
            entry.runtime_data = SimpleNamespace(
                calls=registry, capabilities={"unit_stream": True, "unit_stream_talk": True, "ring_preview_scoped": True},
                connection_state=SimpleNamespace(available=True),
            )
            camera = C300XUnitCamera(entry, registry.units["21"])
            camera.hass = hass
            sources = []

            async def accept(entity, _sdp, _session, deliver):
                sources.append(await entity.stream_source())
                deliver(WebRTCAnswer("answer"))

            hass.data[DATA_WEBRTC_PROVIDERS] = [SimpleNamespace(
                async_is_supported=lambda _url: True, async_handle_async_webrtc_offer=AsyncMock(side_effect=accept),
                async_close_session=Mock(),
            )]
            await camera.async_ring_preview_offer(call_id, MIC, "preview", Mock())
            assert sources == [sources[0]] and sources[0].endswith(f"/ring-preview/{call_id}/21")
            assert "live_view" not in camera.extra_state_attributes
        finally:
            await hass.async_stop()

    asyncio.run(run())


@pytest.mark.parametrize(("enabled", "talk", "online", "expected"), [
    (True, True, True, True),
    (False, True, True, False),
    (True, False, True, False),
    (True, None, True, False),
    (True, True, False, False),
])
def test_unit_camera_offers_home_assistant_two_way_audio(monkeypatch, enabled, talk, online, expected):
    monkeypatch.setattr(ha_compat, "HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO", True)
    monkeypatch.setattr(ha_compat, "CameraEntityCapabilities", ha_compat.CameraEntityCapabilities or _Capabilities)
    registry = _registry()
    capabilities = {"unit_stream": True}
    if talk is not None:
        capabilities["unit_stream_talk"] = talk
    entry = SimpleNamespace(
        entry_id="entry", title="Front", options={CONF_NATIVE_TWO_WAY_AUDIO: enabled},
        data={"station_id": "front", "agent_host": "front", "video_enabled": True},
        runtime_data=SimpleNamespace(calls=registry, capabilities=capabilities,
                                     connection_state=SimpleNamespace(available=True)),
    )
    camera = C300XUnitCamera(entry, registry.units["21"])
    camera._last_source = camera._live_source()  # As when the entity was added.
    entry.runtime_data.connection_state.available = online
    camera._sync_source("entry")
    assert camera._attr_camera_entity_capabilities.two_way_audio is expected
    if hasattr(type(camera), "camera_entity_capabilities"):
        assert camera.camera_entity_capabilities.two_way_audio is expected
    entry.runtime_data.capabilities["unit_stream_talk"] = False
    camera._sync_source("entry")
    assert camera._attr_camera_entity_capabilities.two_way_audio is False
    if hasattr(type(camera), "camera_entity_capabilities"):
        assert camera.camera_entity_capabilities.two_way_audio is False

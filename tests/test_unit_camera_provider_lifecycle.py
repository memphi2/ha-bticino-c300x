"""Exercise source changes through HA's camera platform, without an RTSP listener."""

import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from homeassistant.components.camera import Camera
from homeassistant.components.camera.webrtc import DATA_WEBRTC_PROVIDERS, WebRTCAnswer
from homeassistant.components.stream.const import CONF_RTSP_TRANSPORT
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import EntityPlatform

from custom_components.bticino_c300x._api_calls import normalize_outdoor_units
from custom_components.bticino_c300x.agent_contracts import Call
from custom_components.bticino_c300x.call_registry import (
    SIGNAL_OUTDOOR_UNITS_CHANGED,
    C300XCallRegistry,
)
from custom_components.bticino_c300x.const import (
    DOMAIN,
    SIGNAL_AGENT_INFO_CHANGED,
    SIGNAL_CONNECTION_STATE_CHANGED,
)
from custom_components.bticino_c300x.named_camera_entities import _Catalog, _NamedCamera
from custom_components.bticino_c300x.unit_entity import async_register_unit_device
from custom_components.bticino_c300x.unit_platforms import C300XUnitCamera
from tests.test_identity_migration_registries import _entry, _hass


def _units(supported):
    return normalize_outdoor_units({"default_unit": "20", "units": [
        {"id": "20", "where": "20#2", "default": True, "unit_stream_supported": supported},
        {"id": "21", "where": "21", "unit_stream_supported": True},
    ]})


@pytest.mark.parametrize("press_seq", [None, 1, 2, True, "1"])
def test_ring_preview_advertises_only_admissible_press(press_seq):
    from custom_components.bticino_c300x._api_calls import normalize_call

    registry = C300XCallRegistry()
    registry.set_units(_units(False))
    call_id = "abcdef01-1"
    registry.calls[call_id] = normalize_call({
        "call_id": call_id, "kind": "ring", "state": "ringing", "unit": "20",
        "attribution": "caller_frame", "press_seq": press_seq,
    })
    entry = SimpleNamespace(
        entry_id="entry", title="Front",
        data={"station_id": "front", "agent_host": "front", "video_enabled": True}, options={},
        runtime_data=SimpleNamespace(calls=registry, capabilities={"unit_stream": True, "ring_preview_scoped": True},
                                     connection_state=SimpleNamespace(available=True)),
    )
    camera = C300XUnitCamera(entry, registry.units["20"])
    expected = type(press_seq) is int and press_seq == 1
    assert (camera.extra_state_attributes.get("ring_preview_call_id") == call_id) is expected
    assert bool(camera._ring_preview_source(call_id)) is expected
    assert bool(camera.supported_features) is expected


@pytest.mark.parametrize(("ring", "capability", "expected"), [
    ({}, True, "/ring-preview/abcdef01-1/20"),
    (None, True, "/outdoor-units/20/video"),
    ({"unit": "21"}, True, "/outdoor-units/20/video"),
    ({"press_seq": 2}, True, "/outdoor-units/20/video"),
    ({"state": "answered"}, True, "/outdoor-units/20/video"),
    ({}, None, "/outdoor-units/20/video"),
])
def test_plain_consumer_gets_the_ring_preview_while_the_unit_rings(ring, capability, expected):
    # HomeKit opens stream_source() itself, outside any offer; the agent
    # refuses the unit's live view (DESCRIBE 453) while this unit rings.
    registry = C300XCallRegistry()
    registry.set_units(_units(True))
    if ring is not None:
        fields = {"unit": "20", "state": "ringing", "press_seq": 1, **ring}
        registry.calls["abcdef01-1"] = Call(
            "abcdef01-1", "ring", fields["state"], fields["unit"], "caller_frame", None, None,
            press_seq=fields["press_seq"],
        )
    capabilities = {"unit_stream": True, "ring_preview_scoped": capability}
    entry = SimpleNamespace(
        entry_id="entry", title="Front",
        data={"station_id": "front", "agent_host": "front", "video_enabled": True}, options={},
        runtime_data=SimpleNamespace(calls=registry, capabilities=capabilities,
                                     connection_state=SimpleNamespace(available=True)),
    )
    camera = C300XUnitCamera(entry, registry.units["20"])
    assert asyncio.run(camera.stream_source()) == f"rtsp://front:6554{expected}"
    assert camera.supported_features


@pytest.mark.parametrize("replacement", ["other_unit", "same_unit_repress", "audio_only"])
def test_ring_preview_revokes_on_replacement(tmp_path, replacement):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front", "agent_host": "front", "video_enabled": True}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            registry = C300XCallRegistry()
            registry.set_units(_units(True))
            call_id = "abcdef01-1"
            registry.calls[call_id] = Call(call_id, "ring", "ringing", "20", "caller_frame", None, None, press_seq=1)
            entry.runtime_data = SimpleNamespace(
                calls=registry, capabilities={"unit_stream": True, "ring_preview_scoped": True},
                connection_state=SimpleNamespace(available=True),
            )
            front = C300XUnitCamera(entry, registry.units["20"])
            side = C300XUnitCamera(entry, registry.units["21"])
            front.hass = side.hass = hass
            send = Mock()
            messages = []

            async def accept(camera, _sdp, session, deliver):
                assert (await camera.stream_source()).endswith(f"/ring-preview/{call_id}/20")
                assert session == "preview"
                messages.append(deliver)
                deliver(WebRTCAnswer("answer"))

            provider = SimpleNamespace(
                async_is_supported=lambda _url: True, async_handle_async_webrtc_offer=AsyncMock(side_effect=accept),
                async_close_session=Mock(),
            )
            hass.data[DATA_WEBRTC_PROVIDERS] = [provider]
            with pytest.raises(HomeAssistantError, match="Fixed camera unavailable"):
                await side.async_ring_preview_offer(call_id, "sdp", "wrong", send)
            await front.async_ring_preview_offer(call_id, "sdp", "preview", send)
            send.assert_called_once_with(WebRTCAnswer("answer"))
            assert (await front.stream_source()).endswith(f"/ring-preview/{call_id}/20")
            front.async_write_ha_state = Mock()
            if replacement == "audio_only":
                front._last_source = front._live_source()
                registry.units["20"] = replace(registry.units["20"], video=False)
                front._inventory_changed(entry.entry_id)
                assert await front.stream_source() is None, "HomeKit cannot preview an audio-only ring"
                assert not front.supported_features
                assert "ring_preview_call_id" not in front.extra_state_attributes
            else:
                unit, seq = ("21", 1) if replacement == "other_unit" else ("20", 2)
                registry.calls[call_id] = replace(registry.calls[call_id], unit=unit, press_seq=seq)
                front._ring_state_changed()
            provider.async_close_session.assert_called_once_with("preview")
            messages[0](WebRTCAnswer("stale"))
            send.assert_called_once()
            with pytest.raises(HomeAssistantError, match="Fixed camera unavailable"):
                await front.async_ring_preview_offer(call_id, "sdp", "late", send)
            if replacement == "audio_only":
                # Do not suppress a different or unconfirmed caller, or the unit's normal audio path after answer.
                ringing = registry.calls[call_id]
                for overrides in ({"state": "answered"}, {"attribution": "default_fallback"}, {"unit": "21"}):
                    registry.calls[call_id] = replace(ringing, **overrides)
                    assert (await front.stream_source()).endswith("/outdoor-units/20/video")
                    assert front.supported_features
        finally:
            await hass.async_stop()

    asyncio.run(run())


@pytest.mark.parametrize("change", ["agent", "inventory", "disconnect", "transport", "rename_unit", "rename_named"])
def test_running_unit_camera_follows_its_live_permission(tmp_path, change, monkeypatch):
    async def run():
        hass = await _hass(tmp_path)
        try:
            entry = _entry(hass, {"station_id": "front", "agent_host": "front", "video_enabled": True}, 2)
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
            registry = C300XCallRegistry()
            registry.set_units(_units(True))
            entry.runtime_data = SimpleNamespace(
                calls=registry, capabilities={"unit_stream": True}, connection_state=SimpleNamespace(available=True),
            )
            callbacks = {}
            sources = {}

            async def accept(camera, _sdp, session, send_message):
                sources[session] = await camera.stream_source()
                callbacks[session] = send_message
                send_message(WebRTCAnswer("answer"))

            provider = SimpleNamespace(
                async_is_supported=lambda url: url.startswith("rtsp://front:"),
                async_handle_async_webrtc_offer=AsyncMock(side_effect=accept),
                async_close_session=Mock(),
            )
            unrelated = SimpleNamespace(
                async_is_supported=lambda _: False,
                async_handle_async_webrtc_offer=AsyncMock(),
                async_close_session=Mock(),
            )
            hass.data[DATA_WEBRTC_PROVIDERS] = [unrelated, provider]
            hls = AsyncMock()
            monkeypatch.setattr(Camera, "async_create_stream", hls)

            async def open_offer(camera, session, path):
                send = Mock()
                await camera.async_handle_async_webrtc_offer("offer", session, send)
                assert sources[session].endswith(path)
                send.assert_called_once_with(WebRTCAnswer("answer"))
                assert await camera.async_create_stream() is None
                assert camera.stream is None
                hls.assert_not_awaited()
                unrelated.async_handle_async_webrtc_offer.assert_not_awaited()
                return send

            def assert_retired(session, send):
                callbacks[session](WebRTCAnswer("late answer"))
                send.assert_called_once_with(WebRTCAnswer("answer"))
                unrelated.async_close_session.assert_not_called()

            def assert_side_live(send):
                callbacks["side"](WebRTCAnswer("side still live"))
                assert send.call_args_list == [call(WebRTCAnswer("answer")), call(WebRTCAnswer("side still live"))]

            platform = EntityPlatform(hass=hass, logger=logging.getLogger(__name__), domain="camera",
                                      platform_name=DOMAIN, platform=None, scan_interval=timedelta(seconds=30),
                                      entity_namespace=None)
            platform.config_entry = entry
            cameras = []
            for unit in registry.units.values():
                async_register_unit_device(hass, entry, unit)
                cameras.append(C300XUnitCamera(entry, unit))
            await platform.async_add_entities(cameras)
            front, side = cameras
            front_path = "/outdoor-units/20/video"
            side_send = await open_offer(side, "side", "/outdoor-units/21/video")
            if change.startswith("rename_"):
                target, path = front, front_path
                if change == "rename_named":
                    target = _NamedCamera(_Catalog(hass, entry, lambda _: None), {
                        "type": "tvcc", "where": "21#2", "id": "tvcc_21_2", "name": "Yard"})
                    await platform.async_add_entities([target])
                    path = "/cameras/tvcc_21_2/video"
                before_rename = await open_offer(target, "before_rename", path)
                target.stream = old_stream = SimpleNamespace(stop=AsyncMock())
                er.async_get(hass).async_update_entity(target.entity_id, new_entity_id="camera.renamed")
                await hass.async_block_till_done()
                provider.async_close_session.assert_called_once_with("before_rename")
                assert_retired("before_rename", before_rename)
                old_stream.stop.assert_awaited_once()
                assert target.entity_id == "camera.renamed"
                await open_offer(target, "after_rename", path)
                assert_side_live(side_send)
                return
            front_send = await open_offer(front, "front", front_path)
            if change == "transport":
                assert front.stream_options.get(CONF_RTSP_TRANSPORT) == "tcp"
                assert side.stream_options.get(CONF_RTSP_TRANSPORT) == "tcp"
                provider.async_close_session.assert_not_called()
                return
            # A previously attached stream must be retired too, but never
            # created by either scoped offer or async_create_stream above.
            front.stream = stream = SimpleNamespace(stop=AsyncMock())
            if change == "agent":
                entry.runtime_data.capabilities["unit_stream"] = False
                signal = SIGNAL_AGENT_INFO_CHANGED
            elif change == "inventory":
                registry.set_units(_units(False))
                signal = SIGNAL_OUTDOOR_UNITS_CHANGED
            else:
                entry.runtime_data.connection_state.available = False
                signal = SIGNAL_CONNECTION_STATE_CHANGED
            async_dispatcher_send(hass, signal, entry.entry_id)
            await hass.async_block_till_done()
            assert sorted(req.args for req in provider.async_close_session.call_args_list) == (
                [("front",)] if change == "inventory" else [("front",), ("side",)]
            )
            assert_retired("front", front_send)
            stream.stop.assert_awaited_once()
            assert front.stream is None
            assert await front.stream_source() is None
            with pytest.raises(HomeAssistantError, match="Fixed camera unavailable"):
                await front.async_handle_async_webrtc_offer("offer", "revoked", Mock())
            assert "revoked" not in sources
            if change == "inventory":
                assert_side_live(side_send)
            else:
                assert_retired("side", side_send)
            registry.set_units(_units(True))
            entry.runtime_data.capabilities["unit_stream"] = True
            entry.runtime_data.connection_state.available = True
            async_dispatcher_send(hass, signal, entry.entry_id)
            await hass.async_block_till_done()
            await open_offer(front, "restored", front_path)
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())

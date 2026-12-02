"""Ring WebRTC admits an authenticated, video-only request for an exact entity."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x.camera_media import ring_preview_ws


@pytest.mark.parametrize(("allowed", "sdp", "error"), [
    (True, "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n", None),
    (False, "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n", "unauthorized"),
    (True, "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 96\r\n", "invalid_format"),
])
def test_preview_websocket_checks_scope_before_creating_subscription(monkeypatch, allowed, sdp, error):
    class Camera:
        async_ring_preview_offer = AsyncMock()
        close_webrtc_session = Mock()

    registered = []
    camera = Camera()
    monkeypatch.setattr(ring_preview_ws, "C300XUnitCamera", Camera)
    monkeypatch.setattr(ring_preview_ws, "get_camera_from_entity_id", lambda *_: camera)
    monkeypatch.setattr(ring_preview_ws, "websocket_api", SimpleNamespace(
        websocket_command=lambda _schema: lambda handler: handler,
        async_response=lambda handler: handler,
        async_register_command=lambda _hass, handler: registered.append(handler),
        event_message=Mock(),
    ))
    connection = SimpleNamespace(
        user=SimpleNamespace(permissions=SimpleNamespace(check_entity=Mock(return_value=allowed))),
        subscriptions={}, send_error=Mock(), send_result=Mock(), send_message=Mock(),
    )
    ring_preview_ws.async_register_ring_preview_ws(None)
    asyncio.run(registered[0](None, connection, {
        "id": 1, "entity_id": "camera.front", "call_id": "abcdef01-9", "offer": sdp,
    }))
    if error:
        assert connection.send_error.call_args.args[1] == error
        camera.async_ring_preview_offer.assert_not_awaited()
        assert not connection.subscriptions
    else:
        connection.user.permissions.check_entity.assert_called_once_with("camera.front", "control")
        camera.async_ring_preview_offer.assert_awaited_once()
        call_id, offer, session_id, _send = camera.async_ring_preview_offer.call_args.args
        assert (call_id, offer) == ("abcdef01-9", sdp)
        connection.subscriptions[1]()
        camera.close_webrtc_session.assert_called_once_with(session_id)

"""Video-only WebRTC subscriptions bound to an exact outdoor ring."""

from __future__ import annotations

from typing import Any

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import websocket_api
from homeassistant.components.camera.helper import get_camera_from_entity_id
from homeassistant.components.camera.webrtc import WebRTCError, WebRTCSession
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util.ulid import ulid

from .._api_calls import valid_call_id
from ..schema_compat import vol
from ..unit_platforms import C300XUnitCamera


def async_register_ring_preview_ws(hass: HomeAssistant) -> None:
    """Register a read-only media offer, separate from on-demand camera offers."""
    ws: Any = websocket_api

    async def offer(_hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
        entity_id = msg["entity_id"]
        call_id = valid_call_id(msg["call_id"])
        sdp = msg["offer"]
        media = [line.split(" ", 1)[0] for line in sdp.splitlines() if line.startswith("m=")]
        if not call_id or len(sdp) > 32768 or media != ["m=video"]:
            connection.send_error(msg["id"], "invalid_format", "A video-only ring offer is required")
            return
        if not connection.user.permissions.check_entity(entity_id, POLICY_CONTROL):
            connection.send_error(msg["id"], "unauthorized", "Camera control permission required")
            return
        try:
            camera = get_camera_from_entity_id(hass, entity_id)
        except HomeAssistantError:
            camera = None
        if not isinstance(camera, C300XUnitCamera):
            connection.send_error(msg["id"], "not_found", "Outdoor camera not found")
            return

        session_id = ulid()
        closed = False

        def close() -> None:
            nonlocal closed
            closed = True
            camera.close_webrtc_session(session_id)

        def send(message: Any) -> None:
            if not closed:
                connection.send_message(ws.event_message(msg["id"], message.as_dict()))

        connection.subscriptions[msg["id"]] = close
        connection.send_result(msg["id"])
        send(WebRTCSession(session_id))
        try:
            await camera.async_ring_preview_offer(call_id, sdp, session_id, send)
        except HomeAssistantError:
            send(WebRTCError("ring_preview_unavailable", "The requested ring preview is unavailable"))

    command = ws.websocket_command({
        vol.Required("type"): "bticino_c300x/ring_preview/webrtc/offer",
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("call_id"): str,
        vol.Required("offer"): str,
    })(ws.async_response(offer))
    ws.async_register_command(hass, command)

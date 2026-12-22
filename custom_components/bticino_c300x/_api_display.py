"""Confirmed controls for settings owned by the original device GUI."""

from typing import Any

from ._api_core import _C300XApiCore
from .api_errors import C300XAgentApiResponseError


def _touch_tone_status(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise C300XAgentApiResponseError("Invalid touch-tone response")
    if not isinstance(data.get("available"), bool):
        raise C300XAgentApiResponseError("Missing touch-tone availability")
    if data["available"] and not isinstance(data.get("enabled"), bool):
        raise C300XAgentApiResponseError("Missing confirmed touch-tone state")
    return data


def _live_camera_status(data: Any) -> dict[str, Any]:
    cameras = data.get("cameras") if isinstance(data, dict) else None
    if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(cameras, list):
        raise C300XAgentApiResponseError("Invalid live camera response")
    if not all(isinstance(name, str) for name in cameras):
        raise C300XAgentApiResponseError("Invalid live camera names")
    return data


class _ApiDisplayMixin(_C300XApiCore):
    async def async_screen_on(self) -> bool:
        """Only accept a literal on/off reading from a live GUI listener."""
        data = await self._request_json("GET", "/api/v1/display/screen", request_timeout=5.0)
        if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(data.get("on"), bool):
            raise C300XAgentApiResponseError("Unconfirmed display state")
        return data["on"] is True

    async def async_open_smart_home(self) -> None:
        """Request immediate delivery, not a persistent navigation change."""
        data = await self._request_json("POST", "/api/v1/display/smart-home", request_timeout=5.0)
        if not isinstance(data, dict) or data.get("ok") is not True or data.get("accepted") is not True:
            raise C300XAgentApiResponseError("Display navigation was not accepted")

    async def async_send_display_alert(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send once; distinguish queue acceptance from explicit GUI protection."""
        data = await self._request_json(
            "POST", "/api/v1/display/alert", json_data=payload,
            request_timeout=8.0,
        )
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise C300XAgentApiResponseError("Display alert transport was not accepted")
        accepted = (data.get("accepted") is True
                    and data.get("suppressed", False) is False and data.get("reason") is None)
        protected = (data.get("accepted") is False and data.get("suppressed") is True
                     and data.get("reason") == "display_protected")
        if not accepted and not protected:
            raise C300XAgentApiResponseError("Unconfirmed display alert outcome")
        return data

    async def async_check_dashboard_touch(self, url: str, proof: str) -> None:
        """Have the monitor verify its own renderer without generating a touch."""
        data = await self._request_json("POST", "/api/v1/display/dashboard-touch/check", json_data={"url": url, "proof": proof})
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise C300XAgentApiResponseError("Dashboard touch check failed")

    async def async_touch_tone_status(self) -> dict[str, Any]:
        """Read the GUI-confirmed state, without querying firmware."""
        return _touch_tone_status(await self._request_json("GET", "/api/v1/display/touch-tone"))

    async def async_set_touch_tone(self, enabled: bool) -> dict[str, Any]:
        """Await the original GUI setting's acknowledgement."""
        data = _touch_tone_status(await self._request_json(
            "POST", "/api/v1/display/touch-tone", json_data={"enabled": enabled},
            request_timeout=8.0,
        ))
        if not data["available"] or data["enabled"] is not enabled:
            raise C300XAgentApiResponseError("Touch tone was not applied")
        return data

    async def async_live_cameras(self) -> dict[str, Any]:
        """Read the live camera view's state and the names of the known cameras."""
        return _live_camera_status(
            await self._request_json("GET", "/api/v1/display/live-cameras")
        )

    async def async_set_live_camera(self, camera_id: str, url: str, *, media_still: str = "") -> dict[str, Any]:
        """Name a camera or give it a new address; an empty address forgets it."""
        return _live_camera_status(await self._request_json(
            "POST", "/api/v1/display/live-cameras",
            json_data={"id": camera_id, "url": url, **({"media_still": media_still} if media_still else {})},
        ))

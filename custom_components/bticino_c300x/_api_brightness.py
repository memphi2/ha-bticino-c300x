"""Panel brightness in native backlight steps."""

from ._api_core import _C300XApiCore
from .api_errors import C300XAgentApiResponseError


class _ApiBrightnessMixin(_C300XApiCore):
    async def async_brightness(self, value: int | None = None) -> tuple[int, int | None]:
        """Read the hardware range and confirmed level, or set one positive level."""
        path = "/api/v1/display/brightness"
        if value is None:
            data = await self._request_json("GET", path, request_timeout=5.0)
        else:
            if type(value) is not int or not 1 <= value <= 2147483647:
                raise C300XAgentApiResponseError("Invalid panel brightness")
            data = await self._request_json("POST", path, json_data={"brightness": value}, request_timeout=5.0)
        if not isinstance(data, dict) or data.get("ok") is not True or "brightness" not in data:
            raise C300XAgentApiResponseError("Missing brightness response")
        maximum = data.get("maximum")
        level = data["brightness"]
        if type(maximum) is not int or not 2 <= maximum <= 2147483647:
            raise C300XAgentApiResponseError("Invalid brightness range")
        if level is not None and (type(level) is not int or not 1 <= level <= maximum):
            raise C300XAgentApiResponseError("Invalid brightness level")
        if value is not None and level != value:
            raise C300XAgentApiResponseError("Brightness not confirmed")
        return maximum, level

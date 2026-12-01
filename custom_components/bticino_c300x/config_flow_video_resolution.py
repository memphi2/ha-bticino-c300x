"""The video resolution area of the settings: High or Low per kind of view.

Both values live on the station, which uses them from the next stream on,
without a restart: the area reads them when it opens and saves a change in
one write. Only a station whose camera sends both streams on offers it (the
agent's ``video_resolution`` maintenance action).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import C300XAgentApiError
from .capabilities import entry_maintenance_action_is_advertised
from .entity import entry_video_enabled
from .schema_compat import vol

LIVE_VIEW = "live_view"
DOORBELL_CALLS = "doorbell_calls"
# The form's fields and the station's values behind them.
_STATION_KEYS = {LIVE_VIEW: "live_high", DOORBELL_CALLS: "ring_high"}
_CHOICES = ("high", "low")


def video_resolution_offered(entry: Any) -> bool:
    """The station sends both streams on, so each view can use High or Low."""

    return entry_video_enabled(entry) and entry_maintenance_action_is_advertised(entry, "video_resolution")


def _choices(answer: Mapping[str, Any]) -> dict[str, str]:
    if answer.get("ok") is not True or any(type(answer.get(key)) is not bool for key in _STATION_KEYS.values()):
        raise C300XAgentApiError("invalid video resolution")
    return {field: "high" if answer[key] else "low" for field, key in _STATION_KEYS.items()}


def _schema(values: Mapping[str, str]) -> vol.Schema:
    choice = SelectSelector(SelectSelectorConfig(
        options=list(_CHOICES), mode=SelectSelectorMode.LIST, translation_key="video_resolution",
    ))
    return vol.Schema({vol.Required(field, default=values[field]): choice for field in _STATION_KEYS})


class VideoResolutionOptionsStep:
    """The video resolution area of the Video and audio menu."""

    async def async_step_video_resolution(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the station's choice for live views and doorbell calls; save a change."""
        entry = self._config_entry
        if not video_resolution_offered(entry):
            return cast(ConfigFlowResult, await self.async_step_video_audio())
        api = getattr(getattr(entry, "runtime_data", None), "api", None)
        chosen = None
        if user_input is not None and all(user_input.get(field) in _CHOICES for field in _STATION_KEYS):
            chosen = {field: user_input[field] for field in _STATION_KEYS}
        try:
            if api is None:
                raise C300XAgentApiError("not connected")
            saved = _choices(await api.async_video_resolution())
        except C300XAgentApiError:
            if user_input is not None and chosen is None:
                # The form that only said why was sent: back to the menu.
                return cast(ConfigFlowResult, await self.async_step_video_audio())
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="video_resolution", data_schema=vol.Schema({}) if chosen is None else _schema(chosen),
                errors={"base": "cannot_connect"},
            ))
        if chosen is None:
            return cast(ConfigFlowResult, self.async_show_form(step_id="video_resolution", data_schema=_schema(saved)))
        if chosen != saved:
            try:
                answer = await api.async_video_resolution(
                    live_high=chosen[LIVE_VIEW] == "high", ring_high=chosen[DOORBELL_CALLS] == "high",
                )
                if _choices(answer) != chosen:
                    raise C300XAgentApiError("video resolution not saved")
            except C300XAgentApiError:
                return cast(ConfigFlowResult, self.async_show_form(
                    step_id="video_resolution", data_schema=_schema(chosen), errors={"base": "camera_quality_failed"},
                ))
        return cast(ConfigFlowResult, await self.async_step_video_audio())

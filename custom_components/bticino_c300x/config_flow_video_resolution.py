"""The video resolution area of the settings: High or Low per kind of view.

Both values live on the station, which uses them from the next stream on,
without a restart. Done rechecks them before saving both in one write. Each field is shown where the agent offers it: Live view on a
station whose camera resolution is not fixed, as the former Camera
resolution select (``video_resolution_live``); Doorbell calls on 1.7.19 and
2.0.2, by firmware version (``video_resolution_ring``).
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
from .api_errors import C300XAgentApiAuthError
from .capabilities import entry_maintenance_action_is_advertised
from .config_flow_key_errors import async_rejected_key_errors
from .entry_config import entry_video_enabled
from .schema_compat import vol

LIVE_VIEW = "live_view"
DOORBELL_CALLS = "doorbell_calls"
# The form's fields, the station's values behind them and the agent's flag
# that offers each.
_STATION_KEYS = {LIVE_VIEW: "live_high", DOORBELL_CALLS: "ring_high"}
_OFFERED_BY = {LIVE_VIEW: "video_resolution_live", DOORBELL_CALLS: "video_resolution_ring"}
_CHOICES = ("high", "low")


def video_resolution_fields(entry: Any) -> tuple[str, ...]:
    """The fields this station offers, in form order."""

    if not entry_video_enabled(entry):
        return ()
    return tuple(field for field, flag in _OFFERED_BY.items() if entry_maintenance_action_is_advertised(entry, flag))


def video_resolution_offered(entry: Any) -> bool:
    """At least one kind of view can use High or Low."""

    return bool(video_resolution_fields(entry))


def live_view_offered(entry: Any) -> bool:
    """The station camera can use High, as with the former Camera resolution select."""

    return LIVE_VIEW in video_resolution_fields(entry)


def _choices(answer: Mapping[str, Any], fields: tuple[str, ...]) -> dict[str, str]:
    if answer.get("ok") is not True or any(type(answer.get(_STATION_KEYS[field])) is not bool for field in fields):
        raise C300XAgentApiError("invalid video resolution")
    return {field: "high" if answer[_STATION_KEYS[field]] else "low" for field in fields}


def _schema(values: Mapping[str, str], fields: tuple[str, ...]) -> vol.Schema:
    choice = SelectSelector(SelectSelectorConfig(
        options=list(_CHOICES), mode=SelectSelectorMode.LIST, translation_key="video_resolution",
    ))
    return vol.Schema({vol.Required(field, default=values[field]): choice for field in fields})


class VideoResolutionOptionsStep:
    """The video resolution area of the Video menu."""

    async def async_step_video_resolution(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the station's choice for the views it offers; save a change."""
        entry = self._config_entry
        grouped = getattr(self, "_return_step", None) == "picture_quality"
        fields = video_resolution_fields(entry)
        if not fields:
            return cast(ConfigFlowResult, await self.async_step_video())
        api = getattr(getattr(entry, "runtime_data", None), "api", None)
        chosen = None
        if user_input is not None and all(user_input.get(field) in _CHOICES for field in fields):
            chosen = {field: user_input[field] for field in fields}
        try:
            if api is None:
                raise C300XAgentApiError("not connected")
            saved = _choices(await api.async_video_resolution(), fields)
        except C300XAgentApiError as err:
            if user_input is not None and chosen is None:
                return cast(ConfigFlowResult, await (self.async_step_picture_quality() if grouped else self.async_step_video()))
            errors = {"base": "cannot_connect"}
            if isinstance(err, C300XAgentApiAuthError):
                errors = await async_rejected_key_errors(self, api, err, "cannot_connect")
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="video_resolution", data_schema=vol.Schema({}) if chosen is None else _schema(chosen, fields),
                errors=errors,
            ))
        if chosen is None:
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="video_resolution", data_schema=_schema(self._media_drafts.get("video_resolution", saved), fields),
            ))
        if not self._applying_media:
            if chosen != saved:
                self._media_drafts["video_resolution"] = chosen
            else:
                self._media_drafts.pop("video_resolution", None)
        elif chosen != saved:
            try:
                answer = await api.async_video_resolution(
                    **{_STATION_KEYS[field]: chosen[field] == "high" for field in fields},
                )
                if _choices(answer, fields) != chosen:
                    raise C300XAgentApiError("video resolution not saved")
            except C300XAgentApiAuthError as err:
                return cast(ConfigFlowResult, self.async_show_form(
                    step_id="video_resolution", data_schema=_schema(chosen, fields),
                    errors=await async_rejected_key_errors(self, api, err, "camera_quality_failed"),
                ))
            except C300XAgentApiError:
                return cast(ConfigFlowResult, self.async_show_form(
                    step_id="video_resolution", data_schema=_schema(chosen, fields),
                    errors={"base": "camera_quality_failed"},
                ))
        return cast(ConfigFlowResult, await (self.async_step_picture_quality() if grouped else self.async_step_video()))

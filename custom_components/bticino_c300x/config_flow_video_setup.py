"""Offer device-supported camera quality during initial setup."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import aiohttp_client

from .api import C300XAgentApi, C300XAgentApiError, build_agent_base_url
from .camera_dimensions import camera_size_label
from .capabilities import maintenance_action_is_advertised
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_MAINTENANCE_TOKEN,
    CONF_VIDEO_ENABLED,
    DEFAULT_AGENT_PORT,
)
from .device_profile import setup_profile
from .schema_compat import vol


@dataclass(frozen=True, slots=True)
class StreamQuality:
    """Only recommend values that the device's current form accepts."""

    stream: str
    secondary: bool
    saved: tuple[str, int, int]
    recommended: tuple[str, int, int]

    @property
    def field(self) -> str:
        return f"use_recommended_{self.stream}"

    @staticmethod
    def label(values: tuple[str, int, int]) -> str:
        size, bitrate, fps = values
        return f"{camera_size_label(size)} · {bitrate} kbit/s · {fps} fps"


def _quality(
    status: Mapping[str, Any], *, secondary: bool, c100x: bool,
) -> StreamQuality | None:
    stream = status.get("stream")
    if (status.get("supported") is not True or stream not in ("high", "low")
            or secondary and stream != "low"):
        return None
    size, bitrate, fps = (status.get(key) for key in ("size", "bitrate_kbps", "fps"))
    if not isinstance(size, str) or type(bitrate) is not int or type(fps) is not int:
        return None
    sizes = status.get("sizes")
    if not isinstance(sizes, list):
        return None
    choices: tuple[str, ...]
    if stream == "high":
        choices, target_rate, target_fps = ("960x576", "800x480", "688x480"), 800, 15
    elif c100x:
        choices, target_rate, target_fps = ("640x480",), 800, 12
    else:
        choices, target_rate, target_fps = (("640x384", "400x288") if secondary else ("400x288",)), 800, 15
    recommended_size = next((candidate for candidate in choices if candidate in sizes), size)

    def within(name: str, target: int, saved: int) -> int:
        lower, upper = status.get(f"{name}_min"), status.get(f"{name}_max")
        return target if type(lower) is int and type(upper) is int and lower <= target <= upper else saved

    return StreamQuality(
        stream, secondary, (size, bitrate, fps),
        (recommended_size, within("bitrate", target_rate, bitrate), within("fps", target_fps, fps)),
    )


async def _read_quality(
    api: C300XAgentApi, setup: dict[str, Any],
) -> tuple[StreamQuality, ...]:
    caps = setup.get("capabilities", {})
    quality: dict[str, StreamQuality] = {}
    profile = setup_profile(setup)
    for secondary, action in ((False, "camera_quality"), (True, "camera_quality_low")):
        if not maintenance_action_is_advertised(caps, action):
            continue
        status = await api.async_camera_quality(low=secondary)
        if (candidate := _quality(status, secondary=secondary, c100x=profile.is_c100x)) is not None:
            quality.setdefault(candidate.stream, candidate)
    return tuple(quality.values())


class VideoQualityWizardStep:
    """Show recommendations before the visitor-snapshot page."""

    _setup_quality_review: tuple[StreamQuality, ...] = ()

    async def async_step_user_video_quality(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        if not self._setup_feature_data.get(CONF_VIDEO_ENABLED):
            return cast(ConfigFlowResult, await self.async_step_user_device_activations())

        setup, connection = self._setup_agent_info, self._setup_connection
        caps = setup.get("capabilities", {})
        if not setup_profile(setup).model_confirmed or not maintenance_action_is_advertised(caps, "camera_quality"):
            return cast(ConfigFlowResult, await self.async_step_user_visitor_snapshot())

        review = cast(tuple[StreamQuality, ...], self._setup_quality_review)
        chosen = () if user_input is None else tuple(
            stream for stream in review if user_input.get(stream.field) is True
        )
        if user_input is not None and not chosen:
            return cast(ConfigFlowResult, await self.async_step_user_visitor_snapshot())

        api = C300XAgentApi(
            aiohttp_client.async_get_clientsession(self.hass),
            build_agent_base_url(connection[CONF_AGENT_HOST], connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT)),
            connection.get(CONF_AGENT_TOKEN, ""),
            maintenance_token=connection.get(CONF_MAINTENANCE_TOKEN, ""),
        )
        problem: dict[str, str] = {}
        try:
            current = await _read_quality(api, setup)
            if not current and user_input is None:
                return cast(ConfigFlowResult, await self.async_step_user_visitor_snapshot())
            if user_input is not None:
                problem = await self._async_validate_setup_identity()
                targets = {stream.field: stream for stream in current}
                if not problem and any(
                    (latest := targets.get(stream.field)) is None
                    or latest.recommended != stream.recommended for stream in chosen
                ):
                    problem = {"base": "setup_video_quality_changed"}
                if not problem:
                    for stream in chosen:
                        latest = targets[stream.field]
                        if latest.saved == latest.recommended:
                            continue
                        size, bitrate, fps = latest.recommended
                        saved = await api.async_camera_quality(
                            low=latest.secondary, size=size, bitrate_kbps=bitrate, fps=fps, reboot=False,
                        )
                        if saved.get("ok") is not True:
                            raise C300XAgentApiError("camera quality not saved")
                    return cast(ConfigFlowResult, await self.async_step_user_visitor_snapshot())
            review = current or review
        except C300XAgentApiError:
            if not review:
                return cast(ConfigFlowResult, await self.async_step_user_visitor_snapshot())
            problem = {"base": "setup_video_quality_failed"}

        self._setup_quality_review = review
        placeholders = dict.fromkeys(("high_saved", "high_recommended", "low_saved", "low_recommended"), "-")
        for stream in review:
            placeholders[f"{stream.stream}_saved"] = stream.label(stream.saved)
            placeholders[f"{stream.stream}_recommended"] = stream.label(stream.recommended)
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="user_video_quality",
            description_placeholders=placeholders,
            data_schema=vol.Schema({
                vol.Optional(stream.field, default=False): bool
                for stream in review if stream.saved != stream.recommended
            }),
            errors=problem,
        ))

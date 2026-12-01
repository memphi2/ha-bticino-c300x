"""The camera quality area of the settings: size, bit rate and frame rate of the stream.

The values live on the device, not in the entry: the area reads them when it
opens and saves them in one write, after which the device restarts once.
It lives here as a mixin so the flow module stays within its size budget.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import C300XAgentApiError
from .api_errors import C300XAgentApiAuthError
from .camera_dimensions import camera_size_label
from .camera_quality_profiles import (
    camera_quality_label,
    factory_camera_quality,
    recommended_camera_quality,
)
from .capabilities import entry_maintenance_action_is_advertised
from .config_flow_audio_codec import audio_codec_offered
from .config_flow_key_errors import async_rejected_key_errors
from .config_snapshots import (
    CONF_SNAPSHOT_HEIGHT,
    CONF_SNAPSHOT_WIDTH,
    SNAPSHOT_DEFAULTS,
)
from .entity import entry_video_enabled
from .model_names import C100X, entry_model
from .schema_compat import vol

BITRATE = "bitrate_kbps"
FPS = "fps"
SIZE = "size"
USE_SNAPSHOT_SIZE = "use_recommended_snapshot_size"
SIP_HIGH_FIELDS = ("ring_high", "outdoor_high")


def camera_quality_offered(entry: Any, *, low: bool = False) -> bool:
    """Check the primary stream or the separately supported Low stream."""

    return entry_maintenance_action_is_advertised(entry, "camera_quality_low" if low else "camera_quality")


def _number(minimum: int, maximum: int, step: int, unit: str) -> NumberSelector:
    return NumberSelector(NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=NumberSelectorMode.BOX, unit_of_measurement=unit,
    ))


def _limit(status: Mapping[str, Any], key: str, fallback: int) -> int:
    value = status.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else fallback


_FALLBACK = {"bitrate": (300, 3000), "fps": (5, 24)}


def _within(status: Mapping[str, Any], key: str, value: int) -> bool:
    """A new value inside the agent's limits; only the saved one may be outside."""
    low, high = (_limit(status, f"{key}_{end}", _FALLBACK[key][i]) for i, end in enumerate(("min", "max")))
    return low <= value <= high


def _range(status: Mapping[str, Any], key: str, fallback: tuple[int, int]) -> tuple[int, int]:
    """The limits, widened to a value the file already has: the agent keeps it."""
    low, high = _limit(status, f"{key}_min", fallback[0]), _limit(status, f"{key}_max", fallback[1])
    saved = _limit(status, key if key == "fps" else f"{key}_kbps", low)
    return min(low, saved), max(high, saved)


def _sizes(status: Mapping[str, Any]) -> list[str]:
    offered = [size for size in status.get("sizes") or [] if isinstance(size, str) and size]
    # A size the file already has but that is not offered can stay as it is.
    current = status.get(SIZE)
    if isinstance(current, str) and current and current not in offered:
        offered.append(current)
    return offered


def _schema(status: Mapping[str, Any], values: Mapping[str, Any], *, low: bool) -> vol.Schema:
    fields = {
        vol.Required(SIZE, default=values[SIZE]): SelectSelector(SelectSelectorConfig(
            options=[{"value": size, "label": camera_size_label(size)} for size in _sizes(status)],
            mode=SelectSelectorMode.DROPDOWN)),
        vol.Required(BITRATE, default=values[BITRATE]): _number(*_range(status, "bitrate", _FALLBACK["bitrate"]), 10, "kbit/s"),
        vol.Required(FPS, default=values[FPS]): _number(*_range(status, "fps", _FALLBACK["fps"]), 1, "fps"),
    }
    if not low:
        fields[vol.Optional(USE_SNAPSHOT_SIZE, description={
            "suggested_value": values.get(USE_SNAPSHOT_SIZE, False),
        })] = bool
    return vol.Schema(fields)


def _placeholders(status: Mapping[str, Any], entry: Any, *, secondary: bool) -> dict[str, str]:
    running = (status.get("running_bitrate_kbps"), status.get("running_fps"))
    known = all(isinstance(value, int) and value > 0 for value in running) and status.get("running_size")
    sizes = status.get("sizes") or []
    if status.get("supported") is not True:
        factory = recommended = "-"
    else:
        stream = "low" if secondary or status.get("stream") == "low" else "high"
        c100x = entry_model(entry) == C100X
        factory = camera_quality_label(factory_camera_quality(stream, c100x=c100x))
        recommended = camera_quality_label(recommended_camera_quality(
            stream, c100x=c100x, secondary=secondary, sizes=sizes,
        ))
    active_size = camera_size_label(status["running_size"]) if known else "-"
    return {"running": f"{active_size}, {running[0]} kbit/s, {running[1]} fps" if known else "-",
            "recommended": recommended, "factory": factory}


class CameraQualityOptionsStep:
    """The camera quality area of the options menu."""

    async def async_step_video_audio(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Group the media settings and return here after saving an area."""
        self._return_step = "video_audio"
        entry = self._config_entry
        menu = ["features"]
        if audio_codec_offered(entry):
            menu.append("audio_codec")
        if entry_video_enabled(entry):
            if camera_quality_offered(entry):
                dual = camera_quality_offered(entry, low=True)
                high = dual or entry_maintenance_action_is_advertised(entry, "camera_resolution")
                menu.append("camera_quality_high" if high else "camera_quality")
                if dual:
                    menu.append("camera_quality_low")
            if entry_maintenance_action_is_advertised(entry, "sip_video_high"):
                menu.append("sip_video_high")
            menu.append("visitor_snapshot")
        return cast(ConfigFlowResult, self.async_show_menu(step_id="video_audio", menu_options=[*menu, "init"]))

    async def _async_quality_menu(self: Any) -> ConfigFlowResult:
        if getattr(self, "_return_step", "init") == "video_audio":
            return cast(ConfigFlowResult, await self.async_step_video_audio())
        return cast(ConfigFlowResult, await self.async_step_init())

    async def async_step_sip_video_high(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Choose the SIP views that use the station's High video branch."""
        entry = self._config_entry
        if not entry_video_enabled(entry) or not entry_maintenance_action_is_advertised(entry, "sip_video_high"):
            return cast(ConfigFlowResult, await self.async_step_video_audio())
        api = getattr(getattr(entry, "runtime_data", None), "api", None)
        values: dict[str, bool] = {}
        errors: dict[str, str] = {}
        try:
            if api is None:
                raise C300XAgentApiError("not connected")
            saved = await api.async_sip_video_high()
            if saved.get("ok") is not True or any(type(saved.get(key)) is not bool for key in SIP_HIGH_FIELDS):
                raise C300XAgentApiError("invalid SIP video settings")
            values = {key: saved[key] for key in SIP_HIGH_FIELDS}
        except C300XAgentApiAuthError as err:
            errors = await async_rejected_key_errors(self, api, err, "cannot_connect")
        except C300XAgentApiError:
            errors["base"] = "cannot_connect"
        if user_input is not None and not errors and all(type(user_input.get(key)) is bool for key in SIP_HIGH_FIELDS):
            wanted = {key: user_input[key] for key in SIP_HIGH_FIELDS}
            try:
                if wanted != values:
                    result = await api.async_sip_video_high(wanted)
                    if result.get("ok") is not True or any(result.get(key) is not value for key, value in wanted.items()):
                        raise C300XAgentApiError("SIP video settings not saved")
            except C300XAgentApiAuthError as err:
                errors = await async_rejected_key_errors(self, api, err, "camera_quality_failed")
                values = wanted
            except C300XAgentApiError:
                errors["base"] = "camera_quality_failed"
                values = wanted
            else:
                return cast(ConfigFlowResult, await self.async_step_video_audio())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="sip_video_high",
            data_schema=vol.Schema({vol.Required(key, default=value): bool for key, value in values.items()}),
            errors=errors,
        ))

    async def async_step_camera_quality(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the saved values and save changed ones, restarting the device once."""
        return cast(ConfigFlowResult, await self._async_camera_quality_step(user_input, "camera_quality"))

    async def async_step_camera_quality_high(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the High stream without changing which stream is selected for HA."""
        return cast(ConfigFlowResult, await self._async_camera_quality_step(user_input, "camera_quality_high"))

    async def async_step_camera_quality_low(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Show the separately configurable Low stream."""
        return cast(ConfigFlowResult, await self._async_camera_quality_step(user_input, "camera_quality_low"))

    async def _async_camera_quality_step(
        self: Any,
        user_input: dict[str, Any] | None,
        step: str,
    ) -> ConfigFlowResult:
        low = step == "camera_quality_low"
        stream_args = {"low": True} if low else {}

        runtime = getattr(self._config_entry, "runtime_data", None)
        api = getattr(runtime, "api", None)
        problem = ""
        try:
            if api is None:
                raise C300XAgentApiError("not connected")
            status = await api.async_camera_quality(**stream_args)
        except C300XAgentApiAuthError as err:
            problem, status = (await async_rejected_key_errors(self, api, err, "cannot_connect"))["base"], {}
        except C300XAgentApiError:
            problem, status = "cannot_connect", {}
        if not problem and (
            status.get("supported") is not True
            or (low and status.get("stream") != "low")
            or (step == "camera_quality_high" and status.get("stream") != "high")
        ):
            problem = "camera_quality_unsupported"
        if problem:
            # Nothing to change: the form only says why, and submitting it
            # goes back to the menu. Values sent meanwhile get the reason too.
            if user_input is not None and not user_input:
                return cast(ConfigFlowResult, await self._async_quality_menu())
            return cast(ConfigFlowResult, self.async_show_form(
                step_id=step, data_schema=vol.Schema({}), errors={"base": problem},
                description_placeholders=_placeholders(status, self._config_entry, secondary=low),
            ))
        saved = {BITRATE: status.get(BITRATE), FPS: status.get(FPS), SIZE: status.get(SIZE)}
        errors: dict[str, str] = {}
        if user_input is not None and not all(key in user_input for key in (SIZE, BITRATE, FPS)):
            # The explanation without fields was sent after the device came back.
            user_input = None
        if user_input is not None:
            wanted = {**{key: int(user_input[key]) for key in (BITRATE, FPS)}, SIZE: str(user_input[SIZE])}
            changes = {key: value for key, value in wanted.items() if value != saved[key]}
            errors = {key: "camera_quality_out_of_range" for key, name in ((BITRATE, "bitrate"), (FPS, "fps"))
                      if key in changes and not _within(status, name, changes[key])}
            if not errors and changes:
                try:
                    result = await api.async_camera_quality(**stream_args, **changes)
                except C300XAgentApiAuthError as err:
                    errors = await async_rejected_key_errors(self, api, err, "camera_quality_failed")
                except C300XAgentApiError:
                    errors["base"] = "camera_quality_failed"
                else:
                    # Saved, but no restart (turned off in the agent, or it failed).
                    if result.get("restart_required") is True and result.get("rebooting") is False:
                        errors["base"] = "camera_quality_restart_pending"
            if not errors:
                if not low and user_input.get(USE_SNAPSHOT_SIZE) is True:
                    defaults = self._load_saved()
                    self._feature_options.update({key: SNAPSHOT_DEFAULTS[key] for key in (
                        CONF_SNAPSHOT_WIDTH, CONF_SNAPSHOT_HEIGHT,
                    )})
                    return cast(ConfigFlowResult, await self._async_save_options(defaults))
                return cast(ConfigFlowResult, await self._async_quality_menu())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id=step,
            data_schema=_schema(status, saved if user_input is None else user_input, low=low),
            errors=errors,
            description_placeholders=_placeholders(status, self._config_entry, secondary=low),
        ))

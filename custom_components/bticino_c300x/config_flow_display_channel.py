"""Stage advanced station settings until the user finishes the options flow."""

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult

from .api import C300XAgentApiError
from .config_flow_maintenance import GROUPS, MaintenanceSteps
from .entity import supports_capability
from .maintenance_policy import maintenance_items
from .model_names import C100X, entry_model
from .qml_patch import async_apply_qml_core_patch_and_confirm
from .schema_compat import vol


class DisplayChannelSteps(MaintenanceSteps):
    _channel_original: bool | None = None
    _channel_draft: bool | None = None
    _channel_restart = False
    _codec_restart = False
    _wlan_profile: str | None = None
    _wlan_original: bool | None = None
    _wlan_draft: bool | None = None
    _star_original: bool | None = None
    _star_draft: bool | None = None

    async def async_step_system_maintenance(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._maintenance_target = None
        available = maintenance_items(self._config_entry)
        items: list[str] = [key for key in ("star_key", "advanced_system") if key in available]
        items.extend(group for group, keys in GROUPS.items() if any(key in available for key in keys))
        if "remove_agent" in available:
            items.append("remove_agent")
        return cast(ConfigFlowResult, self.async_show_menu(
            step_id="system_maintenance", menu_options=[*items, "init"],
        ))

    async def async_step_star_key(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._config_entry
        if not supports_capability(entry, "star_key"):
            return cast(ConfigFlowResult, self.async_abort(reason="star_unavailable"))
        if self._star_original is None:
            try:
                status = await entry.runtime_data.api.async_qml_patch_status()
            except C300XAgentApiError:
                return cast(ConfigFlowResult, self.async_abort(reason="star_unavailable"))
            if status.get("core_patched") is not True or not isinstance(status.get("star_suppressed"), bool):
                return cast(ConfigFlowResult, self.async_abort(reason="star_unavailable"))
            self._star_original = self._star_draft = status["star_suppressed"]
        if user_input is not None:
            self._star_draft = user_input["suppress"]
            return cast(ConfigFlowResult, await self.async_step_system_maintenance())
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="star_key",
            data_schema=vol.Schema({vol.Required("suppress", default=self._star_draft): bool}),
        ))

    async def _finish_star_key(self: Any) -> ConfigFlowResult | None:
        if self._star_draft == self._star_original:
            return None
        try:
            status = await async_apply_qml_core_patch_and_confirm(
                self._config_entry, suppress_star=self._star_draft,
            )
        except C300XAgentApiError:
            status = {}
        if status.get("core_patched") is not True or status.get("star_suppressed") is not self._star_draft:
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="done", data_schema=vol.Schema({}), errors={"base": "star_save_failed"},
            ))
        self._star_original = self._star_draft
        return None

    async def async_step_advanced_system(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._channel_original is None:
            try:
                status = await self._config_entry.runtime_data.api.async_display_channel()
            except C300XAgentApiError:
                return cast(ConfigFlowResult, self.async_abort(reason="channel_unavailable"))
            if status.get("supported") is not True or not isinstance(status.get("enabled"), bool):
                return cast(ConfigFlowResult, self.async_abort(reason="channel_unsupported"))
            self._channel_original = self._channel_draft = status["enabled"]
        if user_input is not None:
            self._channel_draft = user_input["enabled"]
            if self._wlan_profile is not None:
                self._wlan_draft = user_input.get("wlan_filter", self._wlan_draft)
            return cast(ConfigFlowResult, await self.async_step_system_maintenance())
        if self._wlan_profile is None:
            try:
                status = await self._config_entry.runtime_data.api.async_wlan_filter()
            except C300XAgentApiError:
                status = {}
            if status.get("supported") is True:
                self._wlan_profile = status["profile"]
                self._wlan_original = self._wlan_draft = status["enabled"]
        fields = {vol.Required("enabled", default=self._channel_draft): bool}
        if self._wlan_profile is not None:
            fields[vol.Required("wlan_filter", default=self._wlan_draft)] = bool
        model = entry_model(self._config_entry)
        versions = "1.5.8" if model == C100X else "1.7.19, 2.0.2, 3.0.6"
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="advanced_system",
            description_placeholders={"firmware": f"{model} {versions}"},
            data_schema=vol.Schema(fields),
        ))

    async def _finish_wlan_filter(self: Any) -> ConfigFlowResult | None:
        if self._wlan_profile is None or self._wlan_draft == self._wlan_original:
            return None
        try:
            await self._config_entry.runtime_data.api.async_wlan_filter(
                self._wlan_draft, profile=self._wlan_profile,
            )
        except C300XAgentApiError:
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="done", data_schema=vol.Schema({}), errors={"base": "wlan_filter_save_failed"},
            ))
        self._wlan_original = self._wlan_draft
        return None

    async def _finish_display_channel(self: Any) -> ConfigFlowResult | None:
        channel = self._channel_restart or self._channel_draft != self._channel_original
        if not channel and not self._media_restart:
            return None
        api = self._config_entry.runtime_data.api
        try:
            if channel:
                status = await api.async_display_channel()
                if status.get("supported") is not True:
                    return cast(ConfigFlowResult, self.async_abort(reason="channel_unsupported"))
                if status.get("enabled") is not self._channel_draft:
                    # If the write reply is lost, the next attempt reads it back.
                    self._channel_restart = True
                    status = await api.async_display_channel(self._channel_draft)
                    if status.get("ok") is not True or status.get("enabled") is not self._channel_draft:
                        return cast(ConfigFlowResult, self.async_abort(reason="channel_not_applied"))
                    self._channel_restart = status.get("changed") is True
            if self._channel_restart or self._media_restart:
                await api.async_reboot(only_if_idle=True)
        except C300XAgentApiError:
            failure = "channel_save_failed"
            if self._media_restart:
                failure = "audio_codec_restart_pending" if self._codec_restart else "camera_quality_restart_pending"
            return cast(ConfigFlowResult, self.async_show_form(
                step_id="done", data_schema=vol.Schema({}), errors={"base": failure},
            ))
        self._channel_original = self._channel_draft
        self._channel_restart = False
        self._media_restart = False
        return None

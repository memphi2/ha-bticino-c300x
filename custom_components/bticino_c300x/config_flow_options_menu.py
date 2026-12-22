"""Saving an area of the settings menu and closing the menu.

They live here as a mixin so the flow module stays within its size budget.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult

from . import dashboard_pairing
from .api_errors import C300XAgentApiError
from .camera_media.ha_compat import HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
from .config_flow_assignments import AssignmentSteps
from .config_flow_display_channel import DisplayChannelSteps
from .config_flow_display_mode import mode_options
from .config_flow_entry_update import async_ensure_entry_reload
from .config_flow_features import (
    keep_smartphone_ring_choice,
)
from .config_flow_input import _feature_input
from .config_schemas import event_filters_schema
from .const import (
    CONF_HA_DASHBOARD_PAGE,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_STATION_ID,
    CONF_VIDEO_ENABLED,
    RETIRED_AUDIO_OPTION_KEYS,
)
from .display_patch_sync import async_mark_display_setting
from .entry_config import entry_config_value
from .ha_dashboard_page import (
    TOUCH_URL_KEY,
    ha_dashboard_page_active,
    normalize_ha_dashboard_page,
)
from .reinstall_dashboard_touch import (
    clear_touch_repair,
)
from .schema_compat import vol


class OptionsMenuSteps(AssignmentSteps, DisplayChannelSteps):
    """Store what an area saved, show its menu again, and close it on Done."""

    _unchanged_options: dict[str, Any] | None = None

    async def async_step_devices(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only read the station inventory when opening the overview."""
        self._return_step = "devices"
        self._load_saved()
        self._devices_data = self._feature_options
        self._devices_step = "device_activations"
        calls = getattr(getattr(self._config_entry, "runtime_data", None), "calls", None)
        items = ["assign_entrance"] if getattr(calls, "units", None) else []
        items.extend(["stair_light_settings", "manual_functions", "event_filters", "device_activations", "init"])
        return cast(ConfigFlowResult, self.async_show_menu(step_id="devices", menu_options=items))

    async def async_step_event_filters(self: Any, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        defaults = self._load_saved()
        schema = event_filters_schema(self._feature_options)
        if user_input is None:
            return cast(ConfigFlowResult, self.async_show_form(step_id="event_filters", data_schema=schema))
        self._feature_options.update(schema(user_input))
        return cast(ConfigFlowResult, await self._async_save_options(defaults))

    def _note_saved_options(self) -> None:
        """Remember what saving an opened area without a change would store.

        The stored form can differ from the entry although the user changed
        nothing: an entry saved by an older release lacks newer settings.
        """

        flow: Any = self
        if self._unchanged_options is None:
            feature_data, errors = _feature_input(
                {**flow._feature_options, **flow._dashboard_options}
            )
            if not errors:
                self._unchanged_options = feature_data

    async def _async_store_options(
        self, options: dict[str, Any], *, mode: str | None = None,
    ) -> ConfigFlowResult:
        """Save the settings of an area and return to the menu.

        They are saved now, not when the dialog ends, so the next area can be
        opened without calling the dialog again. An area submitted as it is
        changes nothing and reloads nothing.
        """

        flow: Any = self
        entry = flow._config_entry
        had_listeners = bool(entry.update_listeners)
        changed = False
        if mode or options != self._unchanged_options:
            if mode:
                merged = mode_options(entry, mode, options)
            else:
                unchanged = self._unchanged_options or {}
                # An area can remain open while reauth or another flow saves. Only
                # its edits override current settings; never restore its old keys.
                merged = {
                    **entry.options,
                    **{
                        key: entry_config_value(entry, key, value)
                        if key in unchanged and value == unchanged[key] else value
                        for key, value in options.items()
                    },
                }
                for key in RETIRED_AUDIO_OPTION_KEYS:
                    merged.pop(key, None)
                # Preserved values must still satisfy the current media prerequisites.
                keep_smartphone_ring_choice(entry, merged)
                merged[CONF_NATIVE_TWO_WAY_AUDIO] = (
                    HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
                    and merged.get(CONF_VIDEO_ENABLED) is True
                    and merged.get(CONF_NATIVE_TWO_WAY_AUDIO) is True
                )
            if merged != dict(entry.options):
                old_page = normalize_ha_dashboard_page(entry_config_value(entry, CONF_HA_DASHBOARD_PAGE))
                new_page = normalize_ha_dashboard_page(merged.get(CONF_HA_DASHBOARD_PAGE, old_page))
                releasing = ha_dashboard_page_active(old_page) and old_page.get(TOUCH_URL_KEY) and not (
                    ha_dashboard_page_active(new_page) and new_page.get(TOUCH_URL_KEY)
                )
                if releasing:
                    snapshot = entry.options
                    try:
                        await dashboard_pairing.release_owned_renderer(flow.hass, entry_config_value(entry, CONF_STATION_ID, ""))
                    except Exception:
                        if mode:
                            return cast(ConfigFlowResult, {"errors": {"base": "dashboard_release_failed"}})
                        return cast(ConfigFlowResult, await flow._async_show_options_dashboard_form(
                            flow._dashboard_options, flow._load_saved(), {"base": "dashboard_release_failed"},
                        ))
                    if entry.options is not snapshot:
                        # Merge concurrent edits again; never commit the old snapshot.
                        return await self._async_store_options(options, mode=mode)
                if mode:
                    async_mark_display_setting(flow.hass, entry, pending=True)
                changed = flow.hass.config_entries.async_update_entry(entry, options=merged)
                if releasing and changed:
                    clear_touch_repair(flow.hass, entry)
        async_ensure_entry_reload(flow.hass, entry, changed=changed, had_listeners=had_listeners)
        # The next area starts from what is saved now.
        self._unchanged_options = None
        flow._feature_options = {}
        flow._dashboard_options = {}
        flow._tile_form = None
        # An area opened from a submenu returns to that submenu.
        back = getattr(flow, f"async_step_{getattr(flow, '_return_step', 'init')}")
        return cast(ConfigFlowResult, await back())

    async def _finish_media(self: Any) -> ConfigFlowResult | None:
        """Revalidate each draft against the station, keeping failed drafts for correction."""
        self._applying_media = True
        try:
            for step, values in list(self._media_drafts.items()):
                result: ConfigFlowResult = await getattr(self, f"async_step_{step}")(values)
                if result.get("type") != "menu":
                    return result
                del self._media_drafts[step]
        finally:
            self._applying_media = False
        return None

    def _pending_writes(self: Any) -> Iterator[Callable[[], Awaitable[ConfigFlowResult | None]]]:
        if self._star_draft != self._star_original:
            yield self._finish_star_key
        if self._wlan_draft != self._wlan_original:
            yield self._finish_wlan_filter
        if self._station_settings:
            yield self._finish_settings
        if self._media_drafts:
            yield self._finish_media
        # Media changes can request a restart. Check only after applying them.
        if self._channel_restart or self._media_restart or self._channel_draft != self._channel_original:
            yield self._finish_display_channel

    async def async_step_done(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Commit pending station settings before closing."""

        for finish in self._pending_writes():
            try:
                if getattr(getattr(self._config_entry, "runtime_data", None), "api", None) is None:
                    raise C300XAgentApiError("Station unavailable")
                error: ConfigFlowResult | None = await finish()
            except (C300XAgentApiError, OSError):
                return cast(ConfigFlowResult, self.async_show_form(
                    step_id="done", data_schema=vol.Schema({}), errors={"base": "maintenance_failed"},
                ))
            if error is not None:
                return error
        return cast(
            ConfigFlowResult,
            self.async_create_entry(title="", data=dict(self._config_entry.options)),
        )

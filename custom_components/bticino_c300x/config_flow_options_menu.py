"""Saving an area of the settings menu and closing the menu.

They live here as a mixin so the flow module stays within its size budget.
"""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult

from . import dashboard_pairing
from .camera_media.ha_compat import HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
from .config_flow_entry_update import async_ensure_entry_reload
from .config_flow_features import (
    current_connection_options,
    keep_smartphone_ring_choice,
)
from .config_flow_input import _feature_input
from .const import (
    CONF_HA_DASHBOARD_PAGE,
    CONF_MAINTENANCE_TOKEN,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_STATION_ID,
    CONF_VIDEO_ENABLED,
    RETIRED_AUDIO_OPTION_KEYS,
)
from .entry_config import entry_config_value
from .ha_dashboard_page import (
    TOUCH_URL_KEY,
    ha_dashboard_page_active,
    normalize_ha_dashboard_page,
)
from .reinstall_dashboard_touch import (
    async_restore_changed_touch_key,
    clear_touch_repair,
)


class OptionsMenuSteps:
    """Store what an area saved, show its menu again, and close it on Done."""

    _unchanged_options: dict[str, Any] | None = None
    _connection_validated = False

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
                self._unchanged_options = {**flow._connection_options, **feature_data}

    async def _async_store_options(self, options: dict[str, Any]) -> ConfigFlowResult:
        """Save the settings of an area and return to the menu.

        They are saved now, not when the dialog ends, so the next area can be
        opened without calling the dialog again. An area submitted as it is
        changes nothing and reloads nothing.
        """

        flow: Any = self
        entry = flow._config_entry
        previous = entry_config_value(entry, CONF_MAINTENANCE_TOKEN, "")
        had_listeners = bool(entry.update_listeners)
        changed = False
        if options != self._unchanged_options or (
            self._connection_validated
            and flow._connection_options != current_connection_options(entry)
        ):
            unchanged = self._unchanged_options or {}
            # An area can remain open while reauth or another flow saves. Only
            # its edits override current settings; never restore its old keys.
            merged = {
                **entry.options,
                **{
                    key: entry_config_value(entry, key, value)
                    if (
                        key in unchanged and value == unchanged[key]
                        and not (self._connection_validated and key in flow._connection_options)
                    ) else value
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
                        return cast(ConfigFlowResult, await flow._async_show_options_dashboard_form(
                            flow._dashboard_options, flow._load_saved(), {"base": "dashboard_release_failed"},
                        ))
                    if entry.options is not snapshot:
                        # Merge concurrent edits again; never commit the old snapshot.
                        return await self._async_store_options(options)
                changed = flow.hass.config_entries.async_update_entry(entry, options=merged)
                if releasing and changed:
                    clear_touch_repair(flow.hass, entry)
        state = getattr(getattr(entry, "runtime_data", None), "connection_state", None)
        recover = self._connection_validated and (
            not had_listeners or getattr(state, "authentication_failed", False)
        )
        async_ensure_entry_reload(flow.hass, entry, changed=changed, had_listeners=had_listeners, force=recover)
        if self._connection_validated and changed:
            await async_restore_changed_touch_key(flow.hass, entry, previous)
        # The next area starts from what is saved now.
        self._unchanged_options = None
        self._connection_validated = False
        flow._connection_options = {}
        flow._feature_options = {}
        flow._dashboard_options = {}
        flow._tile_form = None
        # An area opened from a submenu returns to that submenu.
        back = getattr(flow, f"async_step_{getattr(flow, '_return_step', 'init')}")
        return cast(ConfigFlowResult, await back())

    async def async_step_done(
        self: Any,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Close the settings; every area was saved when it was submitted."""

        return cast(
            ConfigFlowResult,
            self.async_create_entry(title="", data=dict(self._config_entry.options)),
        )

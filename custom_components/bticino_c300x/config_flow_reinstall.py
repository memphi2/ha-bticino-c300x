"""Reinstall the agent for an entry whose keys are lost.

The keys of an installed agent exist only in the entry that installed it. When
they are gone, the SSH installer writes the bundled agent again with newly
generated keys; the entry then stores them. What the station holds besides the
keys stays: the installer keeps the device-owned configuration sections and
changes no display page. Before it writes anything, the installer reads
which station the entry's address leads to: another station is left alone.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from typing import Any, cast

from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant

from .config_flow_entry_update import async_ensure_entry_reload
from .config_flow_features import current_connection_options
from .config_flow_input import _bootstrap_install_schema
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_MAINTENANCE_TOKEN,
    DEFAULT_AGENT_PORT,
    DEFAULT_STAIR_LIGHT_N,
    DEFAULT_STAIR_LIGHT_P,
    DEVICE_ACTIVATION_MODE_AUTO,
    DOMAIN,
)
from .device_installer import (
    C300XDeviceInstallError,
    C300XDeviceInstallRequest,
    async_ensure_installer_dependencies,
    async_install_device_agent,
)
from .entry_config import entry_config_value
from .factory_login import install_login, login_model
from .install_identity import (
    CONF_STATION_WLAN_ID,
    UNCERTAIN,
    InstallBinding,
    install_intent,
)
from .reinstall_dashboard_touch import async_restore_touch
from .station_identity import STATION_UNREADABLE, WRONG_STATION

_LOGGER = logging.getLogger(__name__)
_KEYS = (CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN)


def entry_reinstall_request(
    hass: HomeAssistant, entry: Any, user_input: dict[str, Any] | None, *, apply_firewall_patch: bool = True,
) -> C300XDeviceInstallRequest:
    """The install request for the station of an existing entry."""

    model = login_model(getattr(getattr(entry, "runtime_data", None), "agent_info", None))
    return C300XDeviceInstallRequest(
        host=str(entry_config_value(entry, CONF_AGENT_HOST, "")).strip(),
        **install_login(user_input, model),
        # The entry exists: its station was accepted at setup.
        c100x_confirmed=True,
        identity=install_intent(hass.config_entries.async_entries(DOMAIN, include_ignore=False), entry.entry_id),
        agent_port=int(entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT)),
        apply_firewall_patch=apply_firewall_patch,
        apply_gui_patch=False,
        device_activation_mode=str(entry_config_value(
            entry, CONF_DEVICE_ACTIVATION_MODE, DEVICE_ACTIVATION_MODE_AUTO,
        )),
        device_activation_stair_light_p=str(entry_config_value(
            entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, DEFAULT_STAIR_LIGHT_P,
        )),
        device_activation_stair_light_n=str(entry_config_value(
            entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, DEFAULT_STAIR_LIGHT_N,
        )),
        device_activations=tuple(entry_config_value(entry, CONF_DEVICE_ACTIVATIONS, []) or []),
    )


def written_binding_data(
    hass: HomeAssistant, entry: Any, request: C300XDeviceInstallRequest | None, binding: InstallBinding | None,
) -> dict[str, str] | None:
    """Entry data for the completed write, or None if the target is no longer the same."""

    if (
        request is None or binding is None or binding.reuse_existing
        or binding.entry_id != entry.entry_id or request.identity.expected_entry_id != entry.entry_id
        or str(entry_config_value(entry, CONF_AGENT_HOST, "")).strip() != request.host
        or int(entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT)) != request.agent_port
    ):
        return None
    current = hass.config_entries.async_get_entry(entry.entry_id)
    if current is None or current is not entry:
        return None
    original = tuple(owner for owner in request.identity.owners if owner.entry_id == entry.entry_id)
    if len(original) != 1 or install_intent((entry,)).owners != original:
        return None
    if binding.wlan_id and binding.wlan_id != entry.data.get(CONF_STATION_WLAN_ID):
        return {CONF_STATION_WLAN_ID: binding.wlan_id}
    return {}


def _async_keep_keys(hass: Any, entry: Any, keys: dict[str, str]) -> None:
    """Save keys on the station in the entry and reload it, without ending the flow."""

    options = {key: value for key, value in entry.options.items() if key not in _KEYS}
    had_listeners = bool(entry.update_listeners)
    changed = hass.config_entries.async_update_entry(entry, data={**entry.data, **keys}, options=options)
    async_ensure_entry_reload(hass, entry, changed=bool(changed), had_listeners=had_listeners, force=True)


class ReinstallSteps:
    """Replace the lost keys of an entry through the SSH installer."""

    _reinstall_login_tried: bool = False
    _reauth_install_task: asyncio.Task[ConfigFlowResult] | None = None

    async def async_step_reauth_reinstall(
        self: Any, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        # SSH writes continue even when the submitting browser disconnects.
        # Keep the entry update in the same task and join it on resubmission.
        task = self._reauth_install_task
        if task is None:
            work = self._async_reinstall_and_store(user_input)
            create = getattr(self.hass, "async_create_task", None)
            task = create(work, f"{DOMAIN} reauth install") if create else asyncio.create_task(work)
            self._reauth_install_task = task
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        try:
            return cast(ConfigFlowResult, await asyncio.shield(task))
        finally:
            if task.done() and self._reauth_install_task is task:
                self._reauth_install_task = None

    async def _async_reinstall_and_store(
        self: Any, user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        # The factory login is tried first; the form asks only once it was refused.
        if user_input is not None or not self._reinstall_login_tried:
            self._reinstall_login_tried = True
            connection = current_connection_options(entry)
            keys = {key: secrets.token_urlsafe(32) for key in _KEYS}
            request = None
            try:
                await async_ensure_installer_dependencies(self.hass)
                request = entry_reinstall_request(self.hass, entry, user_input)
                installed = await async_install_device_agent(
                    request,
                    api_token=keys[CONF_AGENT_TOKEN],
                    maintenance_token=keys[CONF_MAINTENANCE_TOKEN],
                )
            except C300XDeviceInstallError as err:
                if err.reason == WRONG_STATION:
                    # The address leads to another station now; nothing was written on it.
                    return cast(ConfigFlowResult, self.async_abort(reason="reauth_another_station"))
                _LOGGER.warning("Reinstalling the device agent failed: %s", err.reason)
                errors["base"] = UNCERTAIN if err.reason == STATION_UNREADABLE else err.reason
                if err.keys_written and current_connection_options(entry) == connection:
                    # The station holds these keys now: the entry keeps them
                    # while the form shows what failed after they were written.
                    updates = written_binding_data(self.hass, entry, request, err.binding)
                    if updates is not None:
                        _async_keep_keys(self.hass, entry, {**keys, **updates})
                        await async_restore_touch(self.hass, entry, keys[CONF_MAINTENANCE_TOKEN], install_verified=False)
            else:
                updates = written_binding_data(self.hass, entry, request, installed.binding)
                if updates is None or current_connection_options(entry) != connection:
                    # The entry was pointed elsewhere while the install ran.
                    return cast(ConfigFlowResult, self.async_abort(reason="reauth_wrong_device"))
                # The station holds these keys now; the reloaded entry signs in with them.
                data = {**keys, **updates}
                if getattr(installed, "display_pending", False):
                    data[CONF_DISPLAY_FOLLOWUP_PENDING] = entry.data.get(
                        CONF_DISPLAY_FOLLOWUP_PENDING, False,
                    )
                options = {key: value for key, value in entry.options.items() if key not in _KEYS}
                had_listeners = bool(entry.update_listeners)
                result = self.async_update_and_abort(entry, data_updates=data, options=options)
                async_ensure_entry_reload(
                    self.hass, entry, changed=True, had_listeners=had_listeners, force=True,
                )
                await async_restore_touch(self.hass, entry, keys[CONF_MAINTENANCE_TOKEN], install_verified=True)
                return cast(ConfigFlowResult, result)
        return cast(ConfigFlowResult, self.async_show_form(
            step_id="reauth_reinstall", data_schema=_bootstrap_install_schema(), errors=errors,
            description_placeholders={"name": str(getattr(entry, "title", "") or "")},
        ))

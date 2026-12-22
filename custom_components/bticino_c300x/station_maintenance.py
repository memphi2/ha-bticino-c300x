"""Station maintenance for settings and Repairs."""

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .agent_diagnostics import async_refresh_agent_diagnostics
from .api import C300XAgentApiError
from .capabilities import (
    auth_config_supported,
)
from .const import (
    CONF_AGENT_TOKEN,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_MAINTENANCE_TOKEN,
    CONF_SMARTPHONE_RING_HA,
    SIGNAL_QML_PATCH_CHANGED,
)
from .display_activation import (
    display_restart_pending,
    display_unsupported,
    require_display_activation,
)
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry
from .maintenance_policy import AUTH_ITEMS
from .qml_patch import async_apply_qml_patch_and_confirm, async_refresh_qml_patch_status
from .smartphone_ring_ha import reported_ring_route, store_device_user_status

ACCESS_MODES = {"keys": (False, False), "api": (True, False), "maintenance": (True, True)}
_FIREWALL = {"firewall_patch": "firewall_enabled", "ipv6_firewall_patch": "ipv6_firewall_enabled"}


def _ssh(entry: BticinoC300XConfigEntry, api: Any, status: dict[str, Any]) -> None:
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None or runtime.api is not api:
        raise C300XAgentApiError("Station changed during SSH request")
    runtime.ssh_status = {
        key: status.get(key) for key in ("running", "state", "manager", "listening", "factory_running")
    }


async def async_read_setting(
    entry: BticinoC300XConfigEntry, key: str,
) -> tuple[bool | str | None, Mapping[str, Any]]:
    """Read only the selected setting. Incomplete patches can still be repaired."""
    runtime = entry.runtime_data
    api = runtime.api
    status: Mapping[str, Any]
    if key in AUTH_ITEMS:
        status = await api.async_auth_config_status()
        if key == "maintenance_no_auth":
            if status.get("available") is False or type(status.get("no_auth")) is not bool:
                raise C300XAgentApiError("Access mode unavailable")
            if status["no_auth"] is False:
                return "keys", status
            if type(status.get("maintenance_no_auth_allowed")) is not bool:
                raise C300XAgentApiError("Maintenance access unavailable")
            return ("maintenance" if status["maintenance_no_auth_allowed"] else "api"), status
        value = status.get("mdns_enabled")
    elif key == "maintenance_ssh":
        ssh = await api.async_ssh_status()
        _ssh(entry, api, ssh)
        status, value = ssh, ssh.get("running")
    elif key in _FIREWALL:
        try:
            status = await (api.async_firewall_status() if key == "firewall_patch"
                            else api.async_ipv6_firewall_status())
        except C300XAgentApiError:
            if not auth_config_supported(runtime.capabilities):
                raise
            auth = await api.async_auth_config_status()
            if auth.get(_FIREWALL[key]) is not False and auth.get("maintenance_enabled") is not False:
                raise
            return False, {"state": "disabled"}
        value = status.get("patched")
    elif key == "restore_routing":
        status = await api.async_device_user_status()
        value = None
    elif key == "retry_display":
        status = await async_refresh_qml_patch_status(entry)
        if display_unsupported(status) or display_restart_pending(status):
            raise C300XAgentApiError("Display cannot be retried")
        value = None
    else:
        raise ValueError(key)
    if status.get("available") is False:
        raise C300XAgentApiError("Station setting unavailable")
    return (value if isinstance(value, bool) else None), status


async def async_restore_routing(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, previous: Mapping[str, Any],
) -> None:
    """Save only after the station confirms routing, including Smartphone removal."""
    from .repair_issues import async_sync_entry_repair_issues

    api = entry.runtime_data.api
    status = await api.async_restore_homeassistant_media_user_setup()
    actual = reported_ring_route(status)
    if getattr(getattr(entry, "runtime_data", None), "api", None) is not api:
        raise C300XAgentApiError("Station changed during restore")
    store_device_user_status(hass, entry, status)
    if (actual is True or (reported_ring_route(previous) is True and actual is None)
            or status.get("device_routing_applied") is not False):
        async_sync_entry_repair_issues(hass, entry)
        raise C300XAgentApiError("Station did not confirm restoration of call routing")
    options = dict(entry.options)
    for name in (CONF_CREATE_HOMEASSISTANT_USER, CONF_SMARTPHONE_RING_HA):
        if entry_config_value(entry, name) is True:
            options[name] = False
    if options != entry.options:
        hass.config_entries.async_update_entry(entry, options=options)
    async_sync_entry_repair_issues(hass, entry)
    await async_refresh_agent_diagnostics(hass, entry)


async def async_apply_setting(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, key: str, enabled: bool | str, previous: Mapping[str, Any],
) -> None:
    """Execute one confirmed action. Never retry a write on a lost response."""
    api = entry.runtime_data.api
    status: Mapping[str, Any]
    if key == "maintenance_no_auth":
        if not isinstance(enabled, str) or enabled not in ACCESS_MODES:
            raise C300XAgentApiError("Invalid access mode")
        no_auth, maintenance = ACCESS_MODES[enabled]

        def token(name: str) -> str | None:
            return None if no_auth else str(entry_config_value(entry, name, "") or "").strip() or None

        status = await api.async_set_no_auth_enabled(
            no_auth, api_token=token(CONF_AGENT_TOKEN), maintenance_token=token(CONF_MAINTENANCE_TOKEN),
            maintenance_no_auth_allowed=maintenance,
        )
        if status.get("no_auth") is not no_auth or status.get("maintenance_no_auth_allowed") is not maintenance:
            raise C300XAgentApiError("Station did not confirm access mode")
        return
    if type(enabled) is not bool:
        raise C300XAgentApiError("Invalid station setting")
    if key == "remove_agent":
        await api.async_remove_agent()
        await async_refresh_agent_diagnostics(hass, entry)
        return
    if key == "restore_routing":
        await async_restore_routing(hass, entry, previous)
        return
    if key == "retry_display":
        # A quarantined Qt 5 overlay needs an explicit retry, never a settings sync.
        patch = await async_apply_qml_patch_and_confirm(
            entry, lambda: async_dispatcher_send(hass, SIGNAL_QML_PATCH_CHANGED, entry.entry_id),
        )
        await async_refresh_agent_diagnostics(hass, entry)
        require_display_activation(patch)
        if patch.get("patched") is not True:
            raise C300XAgentApiError("Display patch not confirmed")
        return
    if key == "maintenance_ssh":
        ssh = await api.async_set_ssh_enabled(enabled)
        _ssh(entry, api, ssh)
        actual = ssh.get("running")
    elif key == "maintenance_mdns_discovery":
        status = await api.async_set_mdns_enabled(enabled)
        actual = status.get("mdns_enabled")
    elif key in _FIREWALL:
        ipv6 = key == "ipv6_firewall_patch"
        if enabled:
            if auth_config_supported(entry.runtime_data.capabilities):
                enable = api.async_set_ipv6_firewall_enabled if ipv6 else api.async_set_firewall_enabled
                await enable(True)
            status = await (api.async_apply_ipv6_firewall() if ipv6 else api.async_apply_firewall())
        else:
            status = await (api.async_restore_ipv6_firewall() if ipv6 else api.async_restore_firewall())
        actual = status.get("patched")
        await async_refresh_agent_diagnostics(hass, entry)
    else:
        raise ValueError(key)
    if actual is not enabled:
        raise C300XAgentApiError("Station did not confirm setting")

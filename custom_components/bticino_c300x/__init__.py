"""BTicino C300X Home Assistant integration."""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import config_validation as cv

from .const import (
    CONF_AGENT_HOST,
    CONF_DEVICE_ACTIVATIONS,
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_SHARED_SECRET,
    CONF_WEBHOOK_ID,
    DOMAIN,
    ENTRY_MINOR_VERSION,
)
from .device_activations import activation_items_without_light
from .entry_config import (
    normalized_update_options,
)
from .entry_types import BticinoC300XConfigEntry
from .runtime_manager import (
    C300XRuntimeManager,
    cleanup_entry_runtime_resources,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.device_registry import DeviceEntry

__all__ = (
    "async_migrate_entry",
    "async_remove_config_entry_device",
    "async_remove_entry",
    "async_setup",
    "async_setup_entry",
    "async_unload_entry",
)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the integration domain."""

    from .blueprint_installer import async_install_bundled_blueprints
    from .camera import async_register_home_call_ws
    from .camera_media.ring_preview_ws import async_register_ring_preview_ws
    from .debug_ws import async_register_debug_ws
    from .frontend import async_setup_frontend
    from .services import async_setup_services

    hass.data.setdefault(DOMAIN, {})
    await async_install_bundled_blueprints(hass)
    await async_setup_frontend(hass)
    await async_setup_services(hass)
    async_register_debug_ws(hass)
    async_register_home_call_ws(hass)
    async_register_ring_preview_ws(hass)
    return True


async def async_migrate_entry(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> bool:
    """Normalize existing entries before Home Assistant sets them up."""

    data = dict(getattr(entry, "data", {}) or {})
    options = normalized_update_options(data, dict(getattr(entry, "options", {}) or {}))
    original_data = dict(data)
    original_options = dict(getattr(entry, "options", {}) or {})

    if not str(data.get(CONF_AGENT_HOST, "") or "").strip() and data.get("controller_host"):
        data[CONF_AGENT_HOST] = data["controller_host"]

    _ensure_generated_setup_secret(data, CONF_WEBHOOK_ID, 24)
    _ensure_generated_setup_secret(data, CONF_SHARED_SECRET, 32)
    _ensure_generated_setup_secret(data, CONF_EVENT_WEBHOOK_ID, 24)
    _ensure_generated_setup_secret(data, CONF_EVENT_WEBHOOK_TOKEN, 32)
    minor_version = getattr(entry, "minor_version", 1)
    if minor_version < 4:
        for stored in (data, options):
            if CONF_DEVICE_ACTIVATIONS in stored:
                stored[CONF_DEVICE_ACTIVATIONS] = activation_items_without_light(
                    stored[CONF_DEVICE_ACTIVATIONS]
                )

    if (
        data != original_data
        or options != original_options
        or minor_version < ENTRY_MINOR_VERSION
    ):
        hass.config_entries.async_update_entry(
            entry,
            data=data,
            options=options,
            # The major version moves to 2 in setup, with the station's identity.
            version=getattr(entry, "version", 1),
            minor_version=ENTRY_MINOR_VERSION,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> bool:
    """Set up a C300X config entry."""

    manager = C300XRuntimeManager(hass, entry)
    setup_ok = await manager.async_prepare()
    if setup_ok:
        from .memory_diagnostics import async_start_memory_diagnostics
        from .notify import async_setup_notify, async_unload_notify

        try:
            async_start_memory_diagnostics(hass, entry)
            await async_setup_notify(hass, entry)
        except (Exception, asyncio.CancelledError):
            try:
                await manager.async_unload()
            finally:
                async_unload_notify(hass, entry)
                cleanup_entry_runtime_resources(hass, entry)
            raise
    return setup_ok


def _ensure_generated_setup_secret(
    data: dict[str, Any],
    key: str,
    token_bytes: int,
) -> None:
    """Generate a setup secret when an older config entry does not have one."""

    value = data.get(key)
    if isinstance(value, str) and value.strip():
        return
    if value not in (None, ""):
        return
    data[key] = secrets.token_urlsafe(token_bytes)


async def async_unload_entry(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> bool:
    """Unload a C300X config entry."""

    from .discovery_move import async_cancel_move_recheck
    from .notify import async_unload_notify

    async_cancel_move_recheck(hass, entry.entry_id)
    unload_ok = await C300XRuntimeManager(hass, entry).async_unload()
    if unload_ok:
        async_unload_notify(hass, entry)
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, device_entry: DeviceEntry,
) -> bool:
    """Let the user delete the device of an outdoor unit the station no longer reports."""

    from .unit_entity import unit_device_removable

    runtime = getattr(entry, "runtime_data", None)
    return bool(device_entry.identifiers & getattr(runtime, "absent_inventory_identifiers", set())) or (
        unit_device_removable(entry, device_entry.identifiers)
    )


async def async_remove_entry(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """Clean up after a permanently removed config entry.

    Repairs issues are keyed by entry_id and are only deleted by the
    per-issue sync while the entry is loaded, so without this hook any
    open issue would outlive the removed entry in the issue registry.
    """

    from .discovery_move import async_cancel_move_recheck
    from .notify_names import async_remove_name
    from .repair_issues import async_clear_entry_repair_issues
    from .scoped_media_index import async_remove_scoped_index
    from .visitor_journal import async_remove_journal

    async_cancel_move_recheck(hass, entry.entry_id)
    cleanup_entry_runtime_resources(hass, entry)
    async_clear_entry_repair_issues(hass, entry.entry_id)
    errors: list[Exception] = []
    for remove in (async_remove_journal, async_remove_name, async_remove_scoped_index):
        try:
            await remove(hass, entry.entry_id)
        except asyncio.CancelledError as err:
            # Stop on cancellation, retaining any earlier ordinary failure.
            if errors:
                raise err from ExceptionGroup("Failed to remove C300X entry data", errors)
            raise
        except Exception as err:
            errors.append(err)
    if errors:
        raise ExceptionGroup("Failed to remove C300X entry data", errors)

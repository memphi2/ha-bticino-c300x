"""Media-user setup and pending routing checks."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from .api import (
    C300XAgentApi,
    C300XAgentApiError,
)
from .capabilities import (
    capability_is_supported,
)
from .const import (
    CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED,
)
from .device_user import (
    device_user_bootstrap_needed,
    device_user_bootstrap_satisfied,
    routing_reboot_required,
)
from .entry_config import entry_config_value, entry_video_enabled
from .entry_types import BticinoC300XConfigEntry
from .error_text import compact_error_text
from .smartphone_ring_ha import (
    async_ensure_entry_user,
    manages_media_user,
    requested_ring_route,
    ring_route_mismatch,
    store_device_user_status,
)

if TYPE_CHECKING:

    from homeassistant.core import HomeAssistant


_LOGGER = logging.getLogger(__name__)


# Pauses between the questions while the station's services still start.
_PENDING_ROUTING_RETRY_SECONDS = (10, 20, 30, 60, 60, 120)


def schedule_pending_routing_refresh(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, api: C300XAgentApi,
) -> None:
    """Recheck a pending reboot beside the registration; unloading ends it."""
    if routing_reboot_required(getattr(getattr(entry, "runtime_data", None), "device_user_status", None)):
        entry.async_create_background_task(
            hass, _async_refresh_pending_routing(hass, entry, api), "bticino_c300x pending routing",
        )


async def _async_refresh_pending_routing(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, api: C300XAgentApi,
) -> None:
    """Recheck a pending reboot on reconnect without applying the setup again.

    After a reboot the agent answers before the station's own services run and
    cannot tell their routing yet, so an open answer is asked for again.
    """
    from .repair_issues import async_sync_entry_repair_issues

    runtime = getattr(entry, "runtime_data", None)
    if runtime is None or getattr(runtime, "api", None) is not api:
        return
    before = getattr(runtime, "device_user_status", None)
    if not routing_reboot_required(before):
        return
    for delay in (*_PENDING_ROUTING_RETRY_SECONDS, None):
        try:
            status = await api.async_device_user_status()
        except C300XAgentApiError:
            status = {}
        if (
            getattr(entry, "runtime_data", None) is not runtime
            or getattr(runtime, "device_user_status", None) is not before
        ):
            return
        if status.get("device_routing_current") is not None:
            store_device_user_status(hass, entry, status)
            async_sync_entry_repair_issues(hass, entry)
            return
        if delay is not None:
            await asyncio.sleep(delay)


async def async_sync_device_user(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Reconcile the media user and optional ring recipient once per entry setup."""

    desired = requested_ring_route(entry)
    if (not entry_video_enabled(entry) and desired is None
            and not entry_config_value(entry, CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED, False)):
        return
    capabilities = getattr(entry.runtime_data, "capabilities", {})
    if not capability_is_supported(capabilities, "device_user"):
        if desired is True:
            entry.runtime_data.device_user_status = {"available": False}
        return
    status = None
    try:
        status = await entry.runtime_data.api.async_device_user_status()
        entry.runtime_data.device_user_status = status
        entry.runtime_data.device_user_status_updated_at = datetime.now(UTC)
        manage = manages_media_user(entry)
        if (manage and device_user_bootstrap_needed(status)) or ring_route_mismatch(entry, status):
            status = await async_ensure_entry_user(hass, entry, status=status, cleanup_only=not manage)
            entry.runtime_data.device_user_status = status
        if entry_video_enabled(entry) and device_user_bootstrap_satisfied(status):
            _mark_homeassistant_media_user_bootstrapped(hass, entry)
    except C300XAgentApiError as err:
        if status is None and desired is not None:
            entry.runtime_data.device_user_status = {"available": False}
        _LOGGER.warning(
            "C300X device-user status sync failed: %s",
            compact_error_text(err),
        )


def _mark_homeassistant_media_user_bootstrapped(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> None:
    """Record that the media-user setup has been completed successfully once.

    No longer a latch against further writes -- it is kept as reported state so
    diagnostics can tell "never set up" apart from "set up and later lost".
    """

    if entry_config_value(entry, CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED, False):
        return
    data = dict(entry.data)
    data[CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED] = True
    hass.config_entries.async_update_entry(entry, data=data)

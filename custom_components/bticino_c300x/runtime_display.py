"""Display patch status and bridge registration."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from .api import (
    C300XAgentApi,
    C300XAgentApiError,
    display_bridge_callback_fingerprint,
)
from .capabilities import (
    entry_device_ui_enabled,
    maintenance_action_is_advertised,
)
from .const import (
    CONF_SHARED_SECRET,
    CONF_WEBHOOK_ID,
)
from .dashboard_images import image_tile_base_url
from .display_support import (
    entry_display_supported,
)
from .display_unread import async_send_unread_event
from .entry_types import BticinoC300XConfigEntry
from .error_text import compact_error_text

if TYPE_CHECKING:

    from homeassistant.core import HomeAssistant


_LOGGER = logging.getLogger(__name__)


async def async_sync_device_ui_patch(entry: BticinoC300XConfigEntry) -> bool:
    """Refresh Display patch status without mutating the device."""

    from .qml_patch import async_refresh_qml_patch_status

    capabilities = getattr(entry.runtime_data, "capabilities", {})
    diagnostics = entry.runtime_data.diagnostics.qml_patch_diagnostics
    try:
        if maintenance_action_is_advertised(capabilities, "qml_status"):
            diagnostics.mark_attempt(datetime.now(UTC))
            status = await async_refresh_qml_patch_status(entry)
            diagnostics.mark_success(datetime.now(UTC))
        else:
            status = {}
        entry.runtime_data.qml_patch_status = status
        return True
    except C300XAgentApiError as err:
        error = compact_error_text(err)
        diagnostics.mark_failure(error, datetime.now(UTC))
        _LOGGER.warning("C300X Display patch status sync failed: %s", error)
        return False



async def async_configure_display_bridge(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    api: C300XAgentApi,
) -> None:
    """Register the HA display-bridge webhook with the running device agent."""

    from .callback_url import (
        NoLocalCallbackAddressError,
        async_generate_agent_callback_url,
    )

    runtime_data = entry.runtime_data
    resources = getattr(runtime_data, "resources", None)

    if not entry_display_supported(entry):
        if resources is not None:
            resources.display_bridge_registration_pending = False
        return

    def check_active() -> None:
        if (
            getattr(entry, "runtime_data", None) is not runtime_data
            or getattr(resources, "closed", False)
        ):
            raise asyncio.CancelledError

    check_active()
    enabled = entry_device_ui_enabled(entry)
    if resources is not None:
        resources.display_bridge_registration_pending = True
    try:
        webhook_url = (
            await async_generate_agent_callback_url(
                hass,
                entry,
                entry.data[CONF_WEBHOOK_ID],
            )
            if enabled
            else ""
        )
    except NoLocalCallbackAddressError as err:
        # The event registration raises the Repairs issue and registers the
        # bridge once an address exists; the startup steps after this go on.
        check_active()
        runtime_data.diagnostics.display_bridge_diagnostics.mark_failure(
            compact_error_text(err), datetime.now(UTC)
        )
        return
    shared_secret = entry.data.get(CONF_SHARED_SECRET, "") if enabled else ""
    check_active()
    runtime_data.display_image_base_url = image_tile_base_url(webhook_url)
    diagnostics = runtime_data.diagnostics.display_bridge_diagnostics
    if enabled:
        diagnostics.mark_callback_attempt(webhook_url, datetime.now(UTC))
    else:
        diagnostics.callback_scheme = None
        diagnostics.callback_host_type = None
        diagnostics.mark_attempt(datetime.now(UTC))
    try:
        status = await api.async_display_bridge_status()
        check_active()
        configured = bool(status.get("configured"))
        if enabled:
            expected_hash = display_bridge_callback_fingerprint(
                True,
                webhook_url,
                shared_secret,
            )
            if configured and status.get("callback_hash") == expected_hash:
                if resources is not None:
                    resources.display_bridge_registration_pending = False
                diagnostics.mark_success(datetime.now(UTC))
                await async_notify_display_configuration(entry, api)
                return
        elif not configured:
            if resources is not None:
                resources.display_bridge_registration_pending = False
            diagnostics.mark_success(datetime.now(UTC))
            return
        await api.async_configure_display_bridge(
            enabled=enabled,
            webhook_url=webhook_url,
            shared_secret=shared_secret,
        )
        check_active()
        if resources is not None:
            resources.display_bridge_registration_pending = False
        diagnostics.mark_success(datetime.now(UTC))
        if enabled:
            await async_notify_display_configuration(entry, api)
    except C300XAgentApiError as err:
        check_active()
        if resources is not None:
            from .events import async_notify_runtime_registration_failed

            resources.display_bridge_registration_pending = True
            async_notify_runtime_registration_failed(hass, entry)
        error = compact_error_text(err)
        diagnostics.mark_failure(error, datetime.now(UTC))
        if enabled:
            _LOGGER.warning("C300X display bridge registration failed: %s", error)


async def async_notify_display_configuration(
    entry: BticinoC300XConfigEntry, api: C300XAgentApi,
) -> None:
    """Refresh visible pages once after setup/options reload, even with the same URL."""
    await async_send_unread_event(entry, entry.runtime_data, api, "display_bridge.state")

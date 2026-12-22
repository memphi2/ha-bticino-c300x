"""Reconcile activation discovery and the station stair light address."""

from __future__ import annotations

import logging
from typing import Any

from .activation_address import (
    stair_light_where_from_entry_values,
    user_stair_light_where,
)
from .api import (
    C300XAgentApi,
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
)
from .const import (
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    DEVICE_ACTIVATION_MODE_AUTO,
)
from .device_activations import (
    activation_items_match,
    desired_activation_items,
)
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry
from .error_text import compact_error_text
from .stair_light import async_refresh_stair_light_capability

_LOGGER = logging.getLogger(__name__)


async def async_configure_device_activations(
    entry: BticinoC300XConfigEntry,
    api: C300XAgentApi,
) -> None:
    """Synchronize configured C300X activation discovery with the native agent."""

    enabled, auto_discover, items = _entry_activation_config(entry)
    stair_light_address = _entry_stair_light_address(entry)
    try:
        status = await api.async_auth_config_status()
        current_enabled = status.get("activations_enabled")
        current_auto_discover = status.get("activations_auto_discover")
        if current_enabled is None or current_auto_discover is None:
            return
        stair_light_matches = status.get("stair_light_default_address") == stair_light_address
        if (
            current_enabled is enabled
            and current_auto_discover is auto_discover
            and stair_light_matches
            and await _async_device_activation_items_match(api, items)
        ):
            return
        await api.async_configure_device_activations(
            enabled=enabled,
            auto_discover=auto_discover,
            items=items,
            stair_light_address=stair_light_address,
        )
        if not stair_light_matches:
            # The capabilities were read before this sync: read where the agent switches it now.
            await async_refresh_stair_light_capability(api, entry.runtime_data.capabilities)
    except C300XAgentApiUnsupportedError:
        _LOGGER.debug("C300X device agent does not support activation configuration")
    except C300XAgentApiError as err:
        _LOGGER.warning(
            "C300X activation configuration sync failed: %s",
            compact_error_text(err),
        )


async def _async_device_activation_items_match(
    api: C300XAgentApi,
    desired_items: list[dict[str, Any]],
) -> bool:
    """Return true when the agent already reports the desired configured items."""

    try:
        activations = await api.async_activations()
    except C300XAgentApiError:
        return False
    items = activations.get("items")
    if not isinstance(items, list):
        return False
    configured_items = [
        item
        for item in items
        if isinstance(item, dict) and item.get("source") == "config"
    ]
    return activation_items_match(desired_items, configured_items)


def _entry_stair_light_address(entry: BticinoC300XConfigEntry) -> str:
    """The agent's stair light address: Manual's, else "" for the station's own."""

    return user_stair_light_where(
        entry_config_value(entry, CONF_DEVICE_ACTIVATION_MODE, ""),
        entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, ""),
        entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, ""),
    ) or ""


def _entry_activation_config(
    entry: BticinoC300XConfigEntry,
) -> tuple[bool, bool, list[dict[str, Any]]]:
    """Return the desired native-agent activation configuration.

    The station's own items are always read: Manual only sets the stair
    light's address.
    """

    mode = str(
        entry_config_value(
            entry,
            CONF_DEVICE_ACTIVATION_MODE,
            DEVICE_ACTIVATION_MODE_AUTO,
        )
    ).strip()
    p_value = entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, "")
    n_value = entry_config_value(entry, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, "")
    address = stair_light_where_from_entry_values(p_value, n_value)
    items = desired_activation_items(
        mode=mode,
        stair_light_address=address,
        device_activations=entry_config_value(entry, CONF_DEVICE_ACTIVATIONS, []),
    )
    return True, True, items

"""Reconcile the optional HA recipient without changing the station's forwarding mode."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .api_errors import C300XUnsupportedActiveRouteError, SmartphoneRouteNotConfirmed
from .const import (
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_SMARTPHONE_RING_HA,
    CONF_VIDEO_ENABLED,
    SIGNAL_FORWARDING_CHANGED,
)
from .device_user import (
    device_user_route_refusal,
    device_user_status_available,
    homeassistant_account_label,
    routing_reboot_required,
)
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry

RING_HA_SUPPORTED = "smartphone_ring_ha_supported"
RING_HA_MISMATCH = "smartphone_ring_ha_mismatch"


def manages_media_user(entry: BticinoC300XConfigEntry) -> bool:
    return (
        entry_config_value(entry, CONF_CREATE_HOMEASSISTANT_USER) is True
        and entry_config_value(entry, CONF_VIDEO_ENABLED) is True
    )


def requested_ring_route(entry: BticinoC300XConfigEntry) -> bool | None:
    """An entry that never chose this setting leaves the station's route alone."""
    setting = entry_config_value(entry, CONF_SMARTPHONE_RING_HA)
    if not isinstance(setting, bool):
        return None
    return setting and manages_media_user(entry)


def reported_ring_route(status: Mapping[str, Any]) -> bool | None:
    if not device_user_status_available(status):
        return None
    actual, supported = status.get(CONF_SMARTPHONE_RING_HA), status.get(RING_HA_SUPPORTED)
    if isinstance(actual, bool) and (supported is True or (supported is False and actual is False)):
        return actual
    return None


def ring_route_mismatch(entry: BticinoC300XConfigEntry, status: Mapping[str, Any]) -> bool:
    desired = requested_ring_route(entry)
    return bool(status) and desired is not None and reported_ring_route(status) is not desired


def store_device_user_status(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, status: dict[str, Any],
) -> None:
    """Refresh subscribed readiness even when the station's forwarding mode did not change."""
    previous = entry.runtime_data.device_user_status
    entry.runtime_data.device_user_status = status
    actual = reported_ring_route(status)
    if (
        routing_reboot_required(previous) != routing_reboot_required(status)
        or reported_ring_route(previous) is not actual
        or (actual is True and previous.get("routes_consistent") != status.get("routes_consistent"))
    ):
        async_dispatcher_send(hass, SIGNAL_FORWARDING_CHANGED, entry.entry_id)


async def async_ensure_entry_user(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, *, status: dict[str, Any] | None = None,
    cleanup_only: bool = False,
) -> dict[str, Any]:
    """Apply the saved choice with the normal ensure, never create a user for cleanup."""
    api = entry.runtime_data.api
    label = homeassistant_account_label(hass)
    desired = requested_ring_route(entry)
    if desired is None:
        return await api.async_ensure_homeassistant_user(account_label=label)
    if status is None:
        status = await api.async_device_user_status()
    store_device_user_status(hass, entry, status)
    if refusal := device_user_route_refusal(status):
        raise C300XUnsupportedActiveRouteError(refusal, agent_state=refusal)
    actual = reported_ring_route(status)
    supported = status.get(RING_HA_SUPPORTED) is True
    if actual is None or (desired and not supported):
        raise SmartphoneRouteNotConfirmed(status)
    if cleanup_only:
        if actual is desired is False:
            return status
        if desired or status.get("homeassistant_user_present") is not True:
            raise SmartphoneRouteNotConfirmed(status)
    # A stock route without this feature can still provision the regular media user.
    if not supported:
        result = await api.async_ensure_homeassistant_user(account_label=label)
    else:
        try:
            result = await api.async_ensure_homeassistant_user(account_label=label, smartphone_ring_ha=desired)
        except SmartphoneRouteNotConfirmed as err:
            store_device_user_status(hass, entry, err.status)
            raise
    store_device_user_status(hass, entry, result)
    if reported_ring_route(result) is not desired:
        raise SmartphoneRouteNotConfirmed(result)
    return result

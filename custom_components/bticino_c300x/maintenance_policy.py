"""Shared availability rules for station settings and repairs."""

from collections.abc import Mapping
from typing import Any

from .capabilities import (
    auth_config_supported,
    capability_is_supported,
    entry_device_ui_configured,
    entry_maintenance_action_is_advertised,
)
from .display_activation import display_restart_pending, display_unsupported
from .entry_config import entry_video_enabled
from .entry_types import BticinoC300XConfigEntry
from .model_names import C100X, entry_model
from .patch_hold import patches_held

AUTH_ITEMS = ("maintenance_no_auth", "maintenance_mdns_discovery")


def maintenance_items(entry: BticinoC300XConfigEntry) -> list[str]:
    """Only offer operations advertised by this station, including on C100X."""
    caps = getattr(getattr(entry, "runtime_data", None), "capabilities", {}) or {}

    def offers(*actions: str) -> bool:
        return all(entry_maintenance_action_is_advertised(entry, key) for key in actions)

    items = []
    if offers("display_channel"):
        items.append("advanced_system")
    if capability_is_supported(caps, "star_key"):
        items.append("star_key")
    if offers("ssh_start", "ssh_stop", "ssh_status"):
        items.append("maintenance_ssh")
    configurable = auth_config_supported(caps)
    if configurable:
        items.extend(AUTH_ITEMS)
    # Disabled firewall endpoints advertise no actions until enabled via auth.
    if configurable or offers("firewall_status", "firewall_apply", "firewall_restore"):
        items.append("firewall_patch")
    if caps.get("ipv6_firewall_hook") is True and (
        configurable or offers("ipv6_firewall_status", "ipv6_firewall_apply", "ipv6_firewall_restore")
    ):
        items.append("ipv6_firewall_patch")
    if capability_is_supported(caps, "device_user") and offers("device_user_status", "device_user_ensure"):
        items.append("restore_routing")
    if (offers("qml_status", "qml_patch", "qml_restore") and entry_device_ui_configured(entry) is True
            and entry_model(entry) != C100X and not patches_held(entry)):
        items.append("retry_display")
    if offers("agent_remove"):
        items.append("remove_agent")
    return items


def pending_repair(entry: BticinoC300XConfigEntry, key: str, status: Mapping[str, Any]) -> bool:
    """Only offer repairs backed by a station report."""
    if not status or key not in maintenance_items(entry):
        return False
    if key == "retry_display":
        return (not display_unsupported(status) and not display_restart_pending(status)
                and (status.get("qt5_overlay") == "failed" or status.get("patched") is False))
    return (key == "restore_routing" and not entry_video_enabled(entry)
            and status.get("device_routing_applied") is True)

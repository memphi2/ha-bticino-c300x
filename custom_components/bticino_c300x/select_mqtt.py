"""The station's MQTT bridge as one choice: off, the agent's own or legacy.

The agent runs one bridge at a time: turning one on turns the other off.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .agent_diagnostics import async_refresh_agent_diagnostics
from .api import C300XAgentApiError
from .capabilities import entry_maintenance_action_is_advertised
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry

OFF = "off"
NATIVE = "native"
LEGACY = "legacy"

_ACTIONS = ("mqtt_status", "mqtt_config", "legacy_mqtt_status", "legacy_mqtt_config")

# The agent's own bridge, as its status names it.
_NATIVE_ATTRIBUTES = (
    "configured", "connected", "subscribed", "host_configured", "username_configured",
    "password_configured", "port", "client_id", "command_host", "command_port",
    "command_topic", "event_topic", "json_event_topic", "status_topic",
    "availability_topic", "qos", "keepalive_seconds", "reconnect_initial_seconds",
    "reconnect_max_seconds", "legacy_installed", "legacy_enabled", "legacy_running",
)
# The legacy bridge's own facts, named for that bridge.
_LEGACY_ATTRIBUTES = (
    "backup_available", "script_path", "init_link", "flexisip_backup_available",
    "flexisip_restart_marker", "flexisip_reference_state", "bridge_blocked", "watchdog",
)


def mqtt_bridge_supported(entry: BticinoC300XConfigEntry) -> bool:
    return all(entry_maintenance_action_is_advertised(entry, action) for action in _ACTIONS)


class C300XMqttBridgeSelect(C300XEntity, SelectEntity):
    """Choose which MQTT bridge the station runs, if any."""

    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "mqtt_bridge"
    _attr_options = [OFF, NATIVE, LEGACY]

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "mqtt_bridge")
        self._native: Mapping[str, Any] = {}
        self._legacy: Mapping[str, Any] = {}
        self._attr_available = True

    @property
    def available(self) -> bool:
        return super().available and mqtt_bridge_supported(self._entry)

    @property
    def current_option(self) -> str | None:
        if not self._native:
            return None
        if self._native.get("enabled"):
            return NATIVE
        if self._native.get("legacy_enabled") and self._native.get("legacy_installed"):
            return LEGACY
        return OFF

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            **{key: self._native.get(key) for key in _NATIVE_ATTRIBUTES},
            **{f"legacy_{key}": self._legacy.get(key) for key in _LEGACY_ATTRIBUTES},
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self.async_update()

    async def async_update(self) -> None:
        if not mqtt_bridge_supported(self._entry):
            return
        api = self._entry.runtime_data.api
        try:
            native = await api.async_mqtt_status()
            legacy = await api.async_legacy_mqtt_status()
        except C300XAgentApiError:
            self._native, self._legacy = {}, {}
            self._attr_available = False
            return
        self._native, self._legacy = native, legacy
        self._attr_available = bool(native.get("available", True))

    async def async_select_option(self, option: str) -> None:
        api = self._entry.runtime_data.api
        current = self.current_option
        try:
            if option == NATIVE:
                await api.async_set_mqtt_enabled(True)
            elif option == LEGACY:
                await api.async_set_legacy_mqtt_enabled(True)
            elif current == NATIVE:
                await api.async_set_mqtt_enabled(False)
            elif current == LEGACY:
                await api.async_set_legacy_mqtt_enabled(False)
        except C300XAgentApiError as err:
            raise HomeAssistantError("C300X MQTT bridge update failed") from err
        await self.async_update()
        if self.hass is not None:
            await async_refresh_agent_diagnostics(self.hass, self._entry)
            self.async_write_ha_state()

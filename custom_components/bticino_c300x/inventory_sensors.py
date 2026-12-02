"""Static diagnostics for accessories already registered from the station inventory."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo

from .card_targets import schedule_card_offer_sync
from .entry_types import BticinoC300XConfigEntry
from .identity import station_unique_id
from .inventory_devices import registered_device_info

# The translated entity name is shared, but the icon describes its physical device.
_KIND_ICONS = {
    "actuator": "mdi:electric-switch",
    "amplifier": "mdi:amplifier",
    "automation": "mdi:cog",
    "auxiliary_source": "mdi:audio-input-rca",
    "circuit_breaker": "mdi:electric-switch-closed",
    "contact": "mdi:magnet",
    "dimmer": "mdi:brightness-6",
    "dimmer_100": "mdi:brightness-6",
    "energy_meter": "mdi:counter",
    "external_intercom": "mdi:phone-classic",
    "hvac": "mdi:hvac",
    "internal_intercom": "mdi:phone-classic",
    "light": "mdi:lightbulb",
    "load_control": "mdi:power-plug",
    "load_monitor": "mdi:gauge",
    "multimedia_source": "mdi:multimedia",
    "power_amplifier": "mdi:amplifier",
    "radio_source": "mdi:radio",
    "switchboard": "mdi:phone-in-talk",
    "temperature_probe": "mdi:thermometer",
    "thermostat": "mdi:thermostat",
    "tvcc": "mdi:cctv",
    "vde_camera": "mdi:cctv",
}


def inventory_address_sensors(entry: BticinoC300XConfigEntry) -> list[SensorEntity]:
    """Use current devices or the exact diagnostic previously registered on one."""

    runtime = entry.runtime_data
    candidates = set(getattr(runtime, "inventory_devices", ()))
    candidates.update(
        (kind, address) for kind, address, _ in getattr(runtime, "saved_inventory_bindings", ())
    )
    sensors: list[SensorEntity] = []
    for kind, address in sorted(candidates):
        unique_id = station_unique_id(entry, f"accessory_{kind}_{address}_bus_address")
        info = registered_device_info(entry, kind, address, unique_id=unique_id)
        if info is not None:
            sensors.append(InventoryBusAddressSensor(entry, unique_id, kind, address, info))
    return sensors


class InventoryBusAddressSensor(SensorEntity):
    """An address is an identifier, not a measurement or a live reachability check."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "bus_address"

    def __init__(
        self, entry: BticinoC300XConfigEntry, unique_id: str, kind: str, address: str, info: DeviceInfo
    ) -> None:
        self._attr_unique_id = unique_id
        self._attr_device_info = info
        self._attr_icon = _KIND_ICONS.get(kind, "mdi:identifier")
        self._attr_native_value = address
        self._entry = entry

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        schedule_card_offer_sync(self.hass, self._entry)

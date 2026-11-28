"""Register addressable equipment, without turning archive records into commands."""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import translation

from .api_errors import C300XAgentApiError
from .const import DOMAIN
from .entity import station_device_fields
from .entry_types import BticinoC300XConfigEntry
from .identity import (
    ACCESSORY_MARK,
    accessory_identifier,
    station_id,
    station_id_known,
    station_unique_id,
)
from .inventory_equipment import is_addressed_device
from .station_inventory import Row, archive_inventory
from .station_inventory_classes import function_key

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
else:
    from homeassistant.helpers.entity import DeviceInfo

def registered_device_info(
    entry: BticinoC300XConfigEntry, kind: str, address: str, *, unique_id: str | None = None,
) -> DeviceInfo | None:
    runtime = entry.runtime_data
    if ((kind, address) in getattr(runtime, "inventory_devices", ())
            or (unique_id and (kind, address, unique_id) in getattr(runtime, "saved_inventory_bindings", ()))):
        return DeviceInfo(identifiers={accessory_identifier(entry, kind, address)})
    return None


def _model_id(row: Row) -> str:
    return str(row.class_id) if row.variant_id is None else f"{row.class_id}/{row.variant_id}"


async def async_register_inventory_devices(hass: HomeAssistant, entry: BticinoC300XConfigEntry) -> None:
    """One bounded read at setup; never remove devices based on an incomplete archive."""
    if not station_id_known(entry):
        return
    runtime = entry.runtime_data
    registry = dr.async_get(hass)
    prefix = station_id(entry) + ACCESSORY_MARK
    existing = {
        (kind, address): device
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
        for domain, value in device.identifiers if domain == DOMAIN and value.startswith(prefix)
        for kind, sep, address in (value[len(prefix):].partition(":"),) if sep
    }
    # An old device is not a new grant. During an outage retain only links
    # already made for that precise HA entity (including user-disabled ones).
    entities = er.async_get(hass)
    runtime.inventory_devices = set()
    runtime.saved_inventory_bindings = {
        (kind, address, member.unique_id)
        for (kind, address), device in existing.items()
        for member in er.async_entries_for_device(entities, device.id, include_disabled_entities=True)
        if member.platform == DOMAIN and member.config_entry_id == entry.entry_id
    }
    runtime.absent_inventory_identifiers = set()
    if not runtime.connection_state.available:
        return
    try:
        async with asyncio.timeout(4):
            raw = await runtime.api.async_station_inventory()
    except (C300XAgentApiError, TimeoutError):
        return
    snapshot = archive_inventory(raw)
    if (snapshot.status != "ok" or raw.get("partial") is not False
            or any(row.class_id is None for row in snapshot.configured)
            or entry.runtime_data is not runtime):
        return
    runtime.saved_inventory_bindings.clear()
    units = [row for row in snapshot.configured
             if row.kind == "outdoor_unit" and row.class_id is not None and row.address]
    unit_counts = Counter(row.address for row in units)
    runtime.outdoor_firmware_classes = {row.address: _model_id(row) for row in units
                                        if unit_counts[row.address] == 1}
    candidates = [row for row in snapshot.configured if is_addressed_device(row)]
    counts = Counter((row.kind, row.address) for row in snapshot.configured)
    present = {(row.kind, row.address) for row in candidates}
    current = {key for key in present if counts[key] == 1}
    if current:
        labels = await translation.async_get_translations(hass, hass.config.language, "selector", {DOMAIN})
        if entry.runtime_data is not runtime:
            return
        station = registry.async_get_or_create(config_entry_id=entry.entry_id, **station_device_fields(entry))
        for row in candidates:
            if (row.kind, row.address) not in current:
                continue
            label = function_key(row.kind, row.class_id, row.variant_id)
            model = labels.get(f"component.{DOMAIN}.selector.inventory_text.options.{label}",
                               label.replace("_", " ").capitalize())
            registry.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={accessory_identifier(entry, row.kind, row.address)},
                via_device_id=station.id, name=row.name or f"{model} {row.address}",
                model=f"{model} (Bus {row.address})", model_id=_model_id(row),
            )
    for key in existing.keys() - present:
        device = existing[key]
        runtime.absent_inventory_identifiers.add(accessory_identifier(entry, *key))
        members = er.async_entries_for_device(entities, device.id, include_disabled_entities=True)
        diagnostic_id = station_unique_id(entry, f"accessory_{key[0]}_{key[1]}_bus_address")
        if all(member.platform == DOMAIN and member.domain == "sensor" and member.unique_id == diagnostic_id
               and member.config_entry_id == entry.entry_id for member in members):
            registry.async_remove_device(device.id)
    runtime.inventory_devices = current

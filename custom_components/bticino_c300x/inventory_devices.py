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
from .const import CONF_DEVICE_ACTIVATIONS, DOMAIN
from .device_activations import (
    DeviceActivationConfigError,
    normalize_device_activations,
)
from .entity import station_device_fields
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry
from .identity import (
    ACCESSORY_MARK,
    accessory_identifier,
    station_device_identifier,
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

# The intercom units the station can call: internal (10052) and external (10053).
INTERCOM_CALL_KINDS = ("internal_intercom", "external_intercom")


def intercom_call_key(kind: str, address: str) -> str:
    """The unique id key of the Call button of the intercom unit ``kind`` at ``address`` (with its ``#2``)."""

    return f"accessory_{kind}_{address}_call"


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


def _manual_activation_ids(entry: BticinoC300XConfigEntry) -> set[str] | None:
    try:
        return {item["id"] for item in normalize_device_activations(entry_config_value(entry, CONF_DEVICE_ACTIVATIONS))}
    except DeviceActivationConfigError:
        return None


def _attached_control(
    entities: er.EntityRegistry, entry: BticinoC300XConfigEntry, key: tuple[str, str],
    device_id: str, manual_ids: set[str] | None,
) -> er.RegistryEntry | None:
    kind, address = key
    if len(address) > 23 or not all(p.isascii() and p.isdecimal() for p in address.split("#")):
        return None
    suffix = address.replace("#", "_")
    if kind in ("tvcc", "vde_camera"):
        domain, entity_key = "camera", f"camera_{kind}_{suffix}"
    elif kind == "actuator" and manual_ids is not None and f"station_actuator_{suffix}" not in manual_ids:
        domain, entity_key = "button", f"device_activation_station_actuator_{suffix}"
    else:
        return None
    return _attached_member(entities, entry, domain, entity_key, device_id)


def _attached_member(
    entities: er.EntityRegistry, entry: BticinoC300XConfigEntry, domain: str, entity_key: str, device_id: str,
) -> er.RegistryEntry | None:
    entity_id = entities.async_get_entity_id(domain, DOMAIN, station_unique_id(entry, entity_key))
    member = entities.async_get(entity_id) if entity_id else None
    return member if member and member.config_entry_id == entry.entry_id and member.device_id == device_id else None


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
    manual_ids = _manual_activation_ids(entry)
    station = registry.async_get_device_by_identifier(station_device_identifier(entry), entry.entry_id)
    runtime.inventory_devices = set()
    runtime.saved_inventory_bindings = {
        (kind, address, member.unique_id)
        for (kind, address), device in existing.items()
        for member in (
            _attached_control(entities, entry, (kind, address), device.id, manual_ids),
            _attached_member(entities, entry, "sensor", f"accessory_{kind}_{address}_bus_address", device.id)
            if station is not None and device.via_device_id == station.id else None,
            _attached_member(entities, entry, "button", intercom_call_key(kind, address), device.id)
            if kind in INTERCOM_CALL_KINDS and station is not None and device.via_device_id == station.id else None,
        )
        if member is not None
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
        # Its bus-address sensor, its "Save images" switch and its Call button go with the device.
        removable = {("sensor", station_unique_id(entry, f"accessory_{key[0]}_{key[1]}_bus_address")),
                     ("switch", station_unique_id(entry, f"save_images_{key[0]}_{key[1].replace('#', '_')}")),
                     ("button", station_unique_id(entry, intercom_call_key(*key)))}
        if all(member.platform == DOMAIN and (member.domain, member.unique_id) in removable
               and member.config_entry_id == entry.entry_id for member in members):
            registry.async_remove_device(device.id)
    # The catalog may skip this entity during platform setup. Revoke its old
    # registry link now so a later partial snapshot cannot reinstate it.
    for key in existing.keys() - current:
        if member := _attached_control(entities, entry, key, existing[key].id, manual_ids):
            station = registry.async_get_or_create(config_entry_id=entry.entry_id, **station_device_fields(entry))
            entities.async_update_entity(member.entity_id, device_id=station.id)
    runtime.inventory_devices = current

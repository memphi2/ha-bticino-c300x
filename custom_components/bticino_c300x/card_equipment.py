"""Dashboard targets for individually addressed equipment of one station."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .identity import (
    accessory_identifier,
    station_device_identifier,
    station_id_known,
    station_unique_id,
)

_ROLES = {
    "tvcc": "camera",
    "vde_camera": "camera",
    "internal_intercom": "intercom",
    "external_intercom": "intercom",
    "switchboard": "intercom",
    "actuator": "actuator",
}


def _member(
    entities: er.EntityRegistry, entry: Any, device_id: str, domain: str, key: str
) -> str | None:
    entity_id = entities.async_get_entity_id(
        domain, DOMAIN, station_unique_id(entry, key)
    )
    member = entities.async_get(entity_id) if entity_id else None
    if (
        member is None
        or member.config_entry_id != entry.entry_id
        or member.device_id != device_id
        or member.disabled_by is not None
        or member.hidden_by is not None
    ):
        return None
    return member.entity_id


def equipment_card_targets(
    hass: HomeAssistant, entry: Any
) -> dict[str, dict[str, Any]]:
    """Inventory and registry must both name this device. No bus reads or commands."""
    equipment = getattr(getattr(entry, "runtime_data", None), "inventory_devices", None)
    if not equipment or not station_id_known(entry):
        return {}
    devices, entities = dr.async_get(hass), er.async_get(hass)
    station = devices.async_get_device_by_identifier(
        station_device_identifier(entry), entry.entry_id
    )
    if station is None or station.disabled_by is not None:
        return {}
    cards = {}
    for kind, address in sorted(equipment):
        role = _ROLES.get(kind)
        if role is None:
            continue
        device = devices.async_get_device_by_identifier(
            accessory_identifier(entry, kind, address), entry.entry_id
        )
        if (
            device is None
            or device.disabled_by is not None
            or device.via_device_id != station.id
        ):
            continue
        suffix = address.replace("#", "_")
        anchor = _member(
            entities,
            entry,
            device.id,
            "sensor",
            f"accessory_{kind}_{address}_bus_address",
        )
        if role == "actuator":
            button = _member(
                entities,
                entry,
                device.id,
                "button",
                f"device_activation_station_actuator_{suffix}",
            )
            state = hass.states.get(button) if button else None
            if (
                state is not None
                and state.state != "unavailable"
                and state.attributes.get("source") == "station"
                and state.attributes.get("activation_type") == kind
                and state.attributes.get("address") == address
                and state.attributes.get("unit") is None
            ):
                anchor = button
        if anchor:
            cards[f"equipment:{kind}:{address}"] = {
                "type": "custom:c300x-doorbell-call-card",
                "entry_id": entry.entry_id,
                "card_type": role,
                "entity": anchor,
                "name": device.name_by_user or device.name or address,
            }
    return cards

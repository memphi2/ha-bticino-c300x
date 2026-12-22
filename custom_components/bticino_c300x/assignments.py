"""Entrance shortcuts are references, never new bus commands or permissions."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_added_domain

from .call_sync import entry_call_registry
from .const import DOMAIN
from .identity import (
    accessory_identifier,
    station_device_identifier,
    station_id_known,
    station_unique_id,
    unit_device_identifier,
    unit_unique_id,
)

LINKS = "entrance_assignments"
KINDS = {"lock": "door_unlock", "light": "stair_light", "actuator": "actuator"}


def links(entry: Any) -> dict[str, Any]:
    value = getattr(entry, "options", {}).get(LINKS, {})
    return value if isinstance(value, dict) else {"*": None}


def track_assigned_buttons(camera: Any, entry: Any, unit_id: str | None = None) -> None:
    """Re-publish when a referenced button loads after its camera or is renamed."""
    wanted = {ref.partition("/")[0] for unit, pair in links(entry).items()
              if (unit_id is None or unit == unit_id) and isinstance(pair, dict)
              for ref in pair.values() if isinstance(ref, str) and "/" in ref}
    if not wanted:
        return

    @callback
    def added(event: Any) -> None:
        row = er.async_get(camera.hass).async_get(event.data["entity_id"])
        if row and row.config_entry_id == entry.entry_id and row.unique_id in wanted:
            camera.async_write_ha_state()

    camera.async_on_remove(async_track_state_added_domain(camera.hass, "button", added))


def _button(hass: HomeAssistant, entry: Any, uid: str, child: tuple[str, str] | None) -> str | None:
    entities = er.async_get(hass)
    entity = entities.async_get_entity_id("button", DOMAIN, uid)
    row = entities.async_get(entity) if entity else None
    if (not row or row.config_entry_id != entry.entry_id or row.platform != DOMAIN or row.unique_id != uid
            or row.disabled_by or not row.device_id):
        return None
    devices = dr.async_get(hass)
    parent = devices.async_get_device_by_identifier(station_device_identifier(entry), entry.entry_id)
    device = devices.async_get(row.device_id)
    if not parent or parent.disabled_by or not device or device.disabled_by or device.config_entry_id != entry.entry_id:
        return None
    if child and ":unit:" in child[1] and device.id == parent.id:
        return None
    if device.id != parent.id and (not child or getattr(device, "via_device_id", None) != parent.id or
                                  {i for i in device.identifiers if i[0] == DOMAIN} != {child}):
        return None
    state = hass.states.get(row.entity_id)
    if not state or state.state == "unavailable" or state.attributes.get("restored"):
        return None
    return row.entity_id


def choices(hass: HomeAssistant, entry: Any, unit_id: str) -> dict[str, dict[str, dict[str, str]]]:
    pool: dict[str, dict[str, dict[str, str]]] = {kind: {} for kind in KINDS}
    registry = entry_call_registry(entry)
    if not registry or not registry.loaded or not station_id_known(entry) or not (unit := registry.unit(unit_id)):
        return pool
    uid = unit_unique_id(entry, unit_id, "door")
    door = _button(hass, entry, uid, unit_device_identifier(entry, unit_id))
    if door and unit.lock_where:
        state = hass.states.get(door)
        if state and state.attributes.get("unit_id") == unit_id and state.attributes.get("lock_address") == unit.lock_where:
            pool["lock"][f"{uid}/{unit.where}/{unit.lock_where}"] = {
                "entity_id": door, "address": unit.lock_where, "action": "door",
            }

    runtime = entry.runtime_data
    items = (getattr(runtime, "activations", None) or {}).get("items", [])
    counts = Counter(item.get("id") for item in items)
    for item in items:
        kind, address, aid = item.get("type"), item.get("address"), item.get("id")
        if (kind not in ("lock", "stair_light", "actuator") or not isinstance(address, str)
                or not re.fullmatch(r"[0-9]+(?:#[0-9]+)*", address) or not aid or counts[aid] != 1
                or item.get("executable") is not True or item.get("unit") is not None):
            continue
        if kind == "lock" and any(address in (u.lock_where, u.where, u.action_where) for u in registry.units.values()):
            continue
        light = kind == "stair_light"
        station = item.get("source") == "station"
        # Only station-derived IDs encode the physical target. Config IDs can
        # be reused for another type or address between refresh and dispatch.
        if not (light and item.get("source") == "config") and (
            not station or aid != ("station_stair_light" if light else f"station_{kind}_{address.replace('#', '_')}")
        ):
            continue
        from .executor import user_stair_light_address

        primary_light = light and (station or address == user_stair_light_address(entry))
        uid = station_unique_id(entry, "stair_light" if primary_light else f"device_activation_{aid}")
        button = _button(hass, entry, uid, None if light else accessory_identifier(entry, kind, address))
        state = hass.states.get(button) if button else None
        if not state or not button:
            continue
        attrs = state.attributes
        if not primary_light and (attrs.get("activation_id") != aid or attrs.get("address") != address
                          or attrs.get("activation_type") != kind or attrs.get("unit") is not None
                          or attrs.get("source") != item.get("source")):
            continue
        if primary_light:
            address = user_stair_light_address(entry) or address
        ref = f"{uid}/{unit.where}/{unit.lock_where}/{address}" if kind == "lock" else f"{uid}/{unit.where}/{address}"
        pool["light" if light else kind][ref] = {
            "entity_id": button, "address": address, "action": aid,
        }
    return pool


def lock_in_use(saved: dict[str, Any], unit_id: str, ref: str) -> bool:
    """Reserve the physical address even if a different entrance names it."""
    address = ref.rsplit("/", 1)[-1]
    return any(other != unit_id and isinstance(pair, dict) and isinstance(pair.get("lock"), str)
               and pair["lock"].endswith("/" + address) for other, pair in saved.items())


def native_lock_allowed(entry: Any, unit_id: str) -> bool:
    saved = links(entry)
    if not saved:
        return True
    registry = entry_call_registry(entry)
    if not registry or not registry.loaded or "*" in saved or not station_id_known(entry):
        return False
    if unit_id == "current":
        # Never resolve a moving native 'current' after checking a different unit.
        return all(isinstance(pair, dict) and "lock" not in pair for pair in saved.values())
    unit = registry.unit(unit_id)
    if not unit:
        return False
    pair = saved.get(unit_id, {})
    ref = f"{unit_unique_id(entry, unit_id, 'door')}/{unit.where}/{unit.lock_where}"
    return (isinstance(pair, dict) and pair.get("lock", "auto") in ("auto", ref)
            and not lock_in_use(saved, unit_id, ref))


def assigned_actions(hass: HomeAssistant | None, entry: Any, unit_id: str | None) -> dict[str, Any]:
    saved = links(entry)
    if not saved or unit_id is None:
        return {}
    pair = saved.get(unit_id, {})
    if not isinstance(pair, dict) or "*" in saved:
        pair = dict.fromkeys(KINDS, "none")
    if not pair:
        return {}
    pool = choices(hass, entry, unit_id) if hass is not None else {}
    registry = entry_call_registry(entry)
    current = registry.current_call if registry else None
    actions: dict[str, Any] = {}
    for kind, key in KINDS.items():
        ref = pair.get(kind, "auto")
        if ref == "auto":
            continue
        target = pool.get(kind, {}).get(ref) if isinstance(ref, str) else None
        if kind == "lock" and target and (
            (current and target["action"] != "door")
            or lock_in_use(saved, unit_id, ref)
        ):
            target = None
        actions[key] = ({"entry_id": entry.entry_id, "unit": unit_id, "kind": kind,
                         "entity_id": target["entity_id"], "reference": ref} if target else None)
    return {"entrance_actions": actions}

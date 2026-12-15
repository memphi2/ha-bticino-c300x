"""Unlock only the door of the confirmed ring selected by the caller."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er

from ._api_calls import valid_unit_id
from .call_sync import entry_call_registry
from .const import DOMAIN
from .exceptions import service_validation_error
from .identity import station_id_known, unit_unique_id
from .schema_compat import vol
from .use_cases.common import raise_agent_command_failed


def explicit_unit_id(value: Any) -> str:
    unit = valid_unit_id(value)
    if unit is None:
        raise vol.Invalid("expected an explicit outdoor unit id")
    return unit


async def unlock_call(hass: HomeAssistant, call: ServiceCall) -> None:
    unit, call_id = call.data["unit"], call.data["call_id"]
    door = er.async_get(hass).async_get(call.data["entity_id"])
    if (door is None or door.platform != DOMAIN or door.domain != "button"
            or door.disabled_by is not None or not door.config_entry_id):
        raise service_validation_error("invalid_call_door")
    entry = hass.config_entries.async_get_entry(door.config_entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise service_validation_error("entry_not_loaded")
    if not station_id_known(entry) or door.unique_id != unit_unique_id(entry, unit, "door"):
        raise service_validation_error("invalid_call_door")
    registry = entry_call_registry(entry)
    current = registry.current_call if registry is not None else None
    if (current is None or current.call_id != call_id or current.unit != unit or current.kind != "ring"
            or current.state not in ("ringing", "answered") or current.attribution != "caller_frame"):
        raise service_validation_error("call_not_current")
    # The native guard rechecks at dispatch: the HA mirror can lag a replaced call.
    await raise_agent_command_failed(entry.runtime_data.api.async_unlock_call(unit, call_id), entry=entry)

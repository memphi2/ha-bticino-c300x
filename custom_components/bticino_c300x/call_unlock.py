"""Validate and dispatch call unlocks and assigned entrance actions."""

from __future__ import annotations

from typing import Any

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from ._api_calls import valid_call_id, valid_unit_id
from .assignments import KINDS, assigned_actions, choices, native_lock_allowed
from .call_sync import entry_call_registry
from .const import DOMAIN
from .exceptions import service_validation_error
from .identity import station_id_known, unit_unique_id
from .schema_compat import vol
from .use_cases.common import raise_agent_command_failed


def require_call_id(value: Any) -> str:
    call_id = valid_call_id(value)
    if call_id is None:
        raise vol.Invalid("invalid call id")
    return call_id


def explicit_unit_id(value: Any) -> str:
    unit = valid_unit_id(value)
    if unit is None:
        raise vol.Invalid("expected an explicit outdoor unit id")
    return unit


async def unlock_call(hass: HomeAssistant, entity_id: str, call_id: str) -> None:
    door = er.async_get(hass).async_get(entity_id)
    if (door is None or door.platform != DOMAIN or door.domain != "button"
            or door.disabled_by is not None or not door.config_entry_id):
        raise service_validation_error("invalid_call_door")
    entry = hass.config_entries.async_get_entry(door.config_entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise service_validation_error("entry_not_loaded")
    registry = entry_call_registry(entry)
    current = registry.current_call if registry is not None else None
    unit = current.unit if current else None
    if not unit:
        raise service_validation_error("call_not_current")
    if (not station_id_known(entry) or door.unique_id != unit_unique_id(entry, unit, "door")
            or not native_lock_allowed(entry, unit)):
        raise service_validation_error("invalid_call_door")
    if (current is None or current.call_id != call_id or current.kind != "ring"
            or current.state not in ("ringing", "answered") or current.attribution != "caller_frame"):
        raise service_validation_error("call_not_current")
    # The native guard rechecks at dispatch: the HA mirror can lag a replaced call.
    await raise_agent_command_failed(entry.runtime_data.api.async_unlock_call(unit, call_id), entry=entry)


async def entrance_action(hass: HomeAssistant, connection: Any, data: dict[str, Any]) -> None:
    if not connection.user.permissions.check_entity(data["entity_id"], POLICY_CONTROL):
        connection.send_error(data["id"], "unauthorized", "Button control permission required")
        return
    await _dispatch(hass, data)
    connection.send_result(data["id"])


async def _dispatch(hass: HomeAssistant, data: dict[str, Any]) -> None:
    entry = hass.config_entries.async_get_entry(data["entry_id"])
    if not entry or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise service_validation_error("entry_not_loaded")
    unit, kind = data["unit"], data["kind"]
    registry = entry_call_registry(entry)
    current = registry.current_call if registry else None
    if (not registry or (current and (current.unit != unit or current.call_id != data.get("call_id")
                                      or current.attribution != "caller_frame"))
            or (not current and data.get("call_id"))):
        raise service_validation_error("call_not_current")
    expected = assigned_actions(hass, entry, unit).get("entrance_actions", {}).get(KINDS[kind])
    if not expected or any(data.get(k) != v for k, v in expected.items()):
        raise service_validation_error("invalid_call_door")
    target = choices(hass, entry, unit)[kind][data["reference"]]
    api = entry.runtime_data.api
    if kind == "light":
        command = api.async_stair_light(target["address"])
    elif target["action"] == "door":
        if current:
            await unlock_call(hass, data["entity_id"], current.call_id)
            return
        command = api.async_unlock_outdoor_unit(unit, None)
    else:
        command = api.async_run_device_activation(target["action"])
    await raise_agent_command_failed(command, entry=entry)


def async_register_entrance_ws(hass: HomeAssistant) -> None:
    """Expose assignments to the card, not as a second public door action."""
    ws: Any = websocket_api
    command = ws.websocket_command({
        vol.Required("type"): f"{DOMAIN}/entrance/action",
        vol.Required("entry_id"): cv.string,
        vol.Required("entity_id"): cv.entity_domain("button"),
        vol.Required("unit"): explicit_unit_id,
        vol.Required("kind"): vol.In(KINDS),
        vol.Required("reference"): cv.string,
        vol.Optional("call_id"): require_call_id,
    })(ws.async_response(entrance_action))
    ws.async_register_command(hass, command)

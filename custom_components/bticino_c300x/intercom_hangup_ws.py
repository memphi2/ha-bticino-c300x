"""Card hangup: the existing station button's control grant, one native call."""

from __future__ import annotations

from typing import Any

from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import websocket_api
from homeassistant.components.button.const import DATA_COMPONENT
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from ._api_calls import valid_intercom_call_id
from .capabilities import intercom_instance_hangup_supported
from .const import DOMAIN
from .intercom_hangup_button import C300XIntercomHangupButton
from .schema_compat import vol


async def hangup_instance(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
    """Resolve the current button after authorizing its exact entity ID."""
    entity_id, message = msg["entity_id"], msg["id"]
    if not connection.user.permissions.check_entity(entity_id, POLICY_CONTROL):
        connection.send_error(message, "unauthorized", "Hang up button control permission required")
        return
    call_id = valid_intercom_call_id(msg["intercom_call_id"])
    if not call_id:
        connection.send_error(message, "invalid_format", "Invalid intercom call id")
        return
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    row = er.async_get(hass).async_get(entity_id)
    component = hass.data.get(DATA_COMPONENT)
    button = component.get_entity(entity_id) if component else None
    if (entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED
            or row is None or row.domain != "button" or row.platform != DOMAIN or row.disabled_by is not None
            or row.config_entry_id != entry.entry_id or not isinstance(button, C300XIntercomHangupButton)
            or button.platform.config_entry is not entry or row.unique_id != button.unique_id
            or not button.available or not intercom_instance_hangup_supported(entry.runtime_data.capabilities)):
        connection.send_error(message, "not_found", "Intercom hangup unavailable")
        return
    await button.async_hangup_instance(call_id)
    connection.send_result(message)


def async_register_intercom_hangup_ws(hass: HomeAssistant) -> None:
    ws: Any = websocket_api
    command = ws.websocket_command({
        vol.Required("type"): f"{DOMAIN}/intercom/hangup",
        vol.Required("entry_id"): str,
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("intercom_call_id"): str,
    })(ws.async_response(hangup_instance))
    ws.async_register_command(hass, command)

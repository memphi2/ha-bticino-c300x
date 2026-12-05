"""The Call button of an internal intercom unit: the station calls that unit.

The talk itself stays at the station; Home Assistant only starts the call.
The station's ``intercom_call`` event entity follows it with ``peer`` set to
the unit's bus address.
"""

from __future__ import annotations

import re

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.device_registry import DeviceInfo

from .api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XStationBusyError,
)
from .capabilities import intercom_call_supported
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error
from .identity import station_unique_id
from .inventory_devices import intercom_call_key, registered_device_info

INTERCOM_KIND = "internal_intercom"
# The where of an indoor unit the station can call: 1 and its address N.
_PEER = re.compile(r"1[0-9]{1,2}")
# The agent's refusal -> the translated exception.
_REFUSALS = {
    "invalid_peer": "intercom_call_unknown_peer",
    "unknown_peer": "intercom_call_unknown_peer",
    "own_where_unknown": "intercom_call_own_address_unknown",
    "station_state_unknown": "intercom_call_state_unknown",
}


def callable_peer(address: object) -> bool:
    """Whether the station can call an indoor unit at this bus address."""

    return isinstance(address, str) and _PEER.fullmatch(address) is not None


def intercom_call_buttons(entry: BticinoC300XConfigEntry) -> list[ButtonEntity]:
    """A Call button on each registered internal intercom unit the station can call."""

    runtime = entry.runtime_data
    if not intercom_call_supported(getattr(runtime, "capabilities", {})):
        return []
    candidates = {address for kind, address in getattr(runtime, "inventory_devices", ()) if kind == INTERCOM_KIND}
    candidates.update(
        address for kind, address, _ in getattr(runtime, "saved_inventory_bindings", ()) if kind == INTERCOM_KIND
    )
    buttons: list[ButtonEntity] = []
    for address in sorted(filter(callable_peer, candidates)):
        unique_id = station_unique_id(entry, intercom_call_key(address))
        info = registered_device_info(entry, INTERCOM_KIND, address, unique_id=unique_id)
        if info is not None:
            buttons.append(C300XIntercomCallButton(entry, address, info))
    return buttons


class C300XIntercomCallButton(C300XEntity, ButtonEntity):
    """The station calls this indoor unit; it rings there like a call from the station's display."""

    _attr_translation_key = "intercom_call"

    def __init__(self, entry: BticinoC300XConfigEntry, peer: str, info: DeviceInfo) -> None:
        super().__init__(entry, intercom_call_key(peer))
        self._peer = peer
        self._accessory_info = info

    @property
    def device_info(self) -> DeviceInfo:
        """The intercom unit's own device, not the station."""

        return self._accessory_info

    async def async_press(self) -> None:
        """Ask the station to call the unit; a refusal names its cause."""

        placeholders = {"peer": self._peer}
        try:
            await self._entry.runtime_data.api.async_intercom_call(self._peer)
        except C300XStationBusyError as err:
            raise home_assistant_error("intercom_call_busy", placeholders, entry=self._entry) from err
        except C300XAgentApiConnectionError as err:
            key = _REFUSALS.get(err.agent_state or "", "intercom_call_failed")
            raise home_assistant_error(key, placeholders, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise home_assistant_error("intercom_call_failed", placeholders, entry=self._entry) from err

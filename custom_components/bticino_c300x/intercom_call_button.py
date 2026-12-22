"""The Call button of an intercom unit: the station calls that unit.

An internal unit (10052) is called as an internal call, an external one
(10053, another apartment) as an external call. The talk itself stays at
the station; Home Assistant only starts the call. The station's
``intercom_call`` event entity follows it with ``peer`` set to the unit's
bus address. An external call needs an apartment interface in the
installation: without one the station places it as an internal call, and
the event reports ``kind: internal`` with ``requested_kind: external`` once
the call is answered.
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
from .capabilities import intercom_peer_call_supported
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error
from .identity import station_unique_id
from .inventory_devices import intercom_call_key, registered_device_info

# The where of an indoor unit the station can call: 1 and its address N; an
# external unit on the public riser also #2, as the station's archive names it.
_PEERS = {
    "internal_intercom": re.compile(r"1[0-9]{1,2}"),
    "external_intercom": re.compile(r"1[0-9]{1,2}(?:#2)?"),
}
# The agent's refusal -> the translated exception.
_REFUSALS = {
    "invalid_peer": "intercom_call_unknown_peer",
    "unknown_peer": "intercom_call_unknown_peer",
    "peer_kind_mismatch": "intercom_call_unknown_peer",
    "ambiguous_peer": "intercom_call_ambiguous_peer",
    "peer_inventory_incomplete": "intercom_call_ambiguous_peer",
    "own_where_unknown": "intercom_call_own_address_unknown",
    "station_state_unknown": "intercom_call_state_unknown",
}


def callable_peer(kind: str, address: object) -> bool:
    """Whether the station can call the intercom unit ``kind`` at this bus address."""

    pattern = _PEERS.get(kind)
    return pattern is not None and isinstance(address, str) and pattern.fullmatch(address) is not None


def intercom_call_buttons(entry: BticinoC300XConfigEntry) -> list[ButtonEntity]:
    """A Call button on each registered intercom unit the station can call."""

    runtime = entry.runtime_data
    capabilities = getattr(runtime, "capabilities", {})
    kinds = {kind for kind in _PEERS if intercom_peer_call_supported(capabilities, kind.removesuffix("_intercom"))}
    candidates = {(kind, address) for kind, address in getattr(runtime, "inventory_devices", ()) if kind in kinds}
    candidates.update(
        (kind, address) for kind, address, _ in getattr(runtime, "saved_inventory_bindings", ()) if kind in kinds
    )
    buttons: list[ButtonEntity] = []
    for kind, address in sorted(candidates):
        if not callable_peer(kind, address):
            continue
        unique_id = station_unique_id(entry, intercom_call_key(kind, address))
        info = registered_device_info(entry, kind, address, unique_id=unique_id)
        if info is not None:
            buttons.append(C300XIntercomCallButton(entry, kind, address, info))
    return buttons


class C300XIntercomCallButton(C300XEntity, ButtonEntity):
    """The station calls this indoor unit; it rings there like a call from the station's display."""

    _attr_translation_key = "intercom_call"

    def __init__(self, entry: BticinoC300XConfigEntry, kind: str, peer: str, info: DeviceInfo) -> None:
        super().__init__(entry, intercom_call_key(kind, peer))
        self._peer = peer
        self._kind = kind.removesuffix("_intercom")
        self._accessory_info = info

    @property
    def device_info(self) -> DeviceInfo:
        """The intercom unit's own device, not the station."""

        return self._accessory_info

    @property
    def available(self) -> bool:
        """A reconnected agent must still support this kind of pinned call."""

        return super().available and intercom_peer_call_supported(self._entry.runtime_data.capabilities, self._kind)

    async def async_press(self) -> None:
        """Ask the station to call the unit; a refusal names its cause."""

        placeholders = {"peer": self._peer}
        if not self.available:
            raise home_assistant_error("intercom_call_failed", placeholders, entry=self._entry)
        try:
            await self._entry.runtime_data.api.async_intercom_call(self._peer, kind=self._kind)
        except C300XStationBusyError as err:
            raise home_assistant_error("intercom_call_busy", placeholders, entry=self._entry) from err
        except C300XAgentApiConnectionError as err:
            key = _REFUSALS.get(err.agent_state or "", "intercom_call_failed")
            raise home_assistant_error(key, placeholders, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise home_assistant_error("intercom_call_failed", placeholders, entry=self._entry) from err

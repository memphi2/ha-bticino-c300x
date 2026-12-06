"""The station's Hang up button: ends the station's live intercom call.

The station has one intercom call at a time, and the other unit of an
incoming call is not known for its first seconds, so the button belongs to
the station, not to an intercom unit. It is available while the agent is: the
station knows whether a call is live, and a press without one is refused
with ``intercom_hangup_no_call``. Home Assistant's own view of the call can be
stale after a restart or a reload in the call.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from homeassistant.components.button import ButtonEntity

from .api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XStationBusyError,
)
from .capabilities import intercom_hangup_supported
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .exceptions import home_assistant_error

_REFUSALS = {
    "call_not_current": "call_not_current",
    "no_intercom_call": "intercom_hangup_no_call",
    "own_where_unknown": "intercom_call_own_address_unknown",
}


def intercom_hangup_buttons(entry: BticinoC300XConfigEntry) -> list[ButtonEntity]:
    """The station's Hang up button, with the agent's hang-up capability."""

    if not intercom_hangup_supported(getattr(entry.runtime_data, "capabilities", {})):
        return []
    return [C300XIntercomHangupButton(entry)]


class C300XIntercomHangupButton(C300XEntity, ButtonEntity):
    """Ends the station's intercom call, whichever unit it is with."""

    _attr_translation_key = "intercom_hangup"
    _attr_should_poll = False

    def __init__(self, entry: BticinoC300XConfigEntry) -> None:
        super().__init__(entry, "intercom_hangup")

    async def async_press(self) -> None:
        """Ask the station to end its intercom call; a refusal names its cause."""

        await self._report(self._entry.runtime_data.api.async_intercom_hangup())

    async def async_hangup_instance(self, call_id: str) -> None:
        """Only the card's displayed call; never substitute the manual press."""
        await self._report(self._entry.runtime_data.api.async_intercom_hangup_call(call_id))

    async def _report(self, request: Awaitable[dict[str, Any]]) -> None:
        try:
            await request
        except C300XAgentApiConnectionError as err:
            if isinstance(err, C300XStationBusyError) or (
                err.http_status == 502 and err.agent_state == "openwebnet_busy"
            ):
                key = "intercom_hangup_busy"
            else:
                key = _REFUSALS.get(err.agent_state or "", "intercom_hangup_failed")
            raise home_assistant_error(key, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise home_assistant_error("intercom_hangup_failed", entry=self._entry) from err

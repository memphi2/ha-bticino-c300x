"""The station's Hang up button: ends the station's live intercom call.

The station has one intercom call at a time, and the other unit of an
incoming call is not known for its first seconds, so the button belongs to
the station, not to an intercom unit. It follows the same agent events as
the Intercom call event entity and can be pressed only while a call is live.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from homeassistant.components.button import ButtonEntity
from homeassistant.core import Event, callback
from homeassistant.helpers.event import async_call_later

from .api_errors import (
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XStationBusyError,
)
from .capabilities import intercom_hangup_supported
from .const import EVENT_AGENT_EVENT_RECEIVED
from .entity import C300XEntity
from .entry_types import BticinoC300XConfigEntry
from .event_payload import agent_event_key, intercom_call_event
from .exceptions import home_assistant_error

# A live call whose end Home Assistant missed does not leave the button
# available: the station ends an unanswered call within a minute.
STALE_SECONDS = 10 * 60
_REFUSALS = {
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
        self._live_at: float | None = None
        self._stale_timer: Callable[[], None] | None = None

    @property
    def available(self) -> bool:
        """Only while the station's intercom call is live."""

        return (
            super().available
            and self._live_at is not None
            and time.monotonic() - self._live_at < STALE_SECONDS
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, self._agent_event))
        self.async_on_remove(self._cancel_stale_timer)

    @callback
    def _cancel_stale_timer(self) -> None:
        if self._stale_timer is not None:
            self._stale_timer()
            self._stale_timer = None

    @callback
    def _agent_event(self, event: Event) -> None:
        data = event.data
        if data.get("entry_id") != self._entry.entry_id or agent_event_key(data) != "intercom_call":
            return
        fired = intercom_call_event(data)
        if fired is None:
            return
        self._cancel_stale_timer()
        if fired[1]["phase"] == "ended":
            self._live_at = None
        else:
            self._live_at = time.monotonic()
            self._stale_timer = async_call_later(self.hass, STALE_SECONDS, self._stale)
        self.async_write_ha_state()

    @callback
    def _stale(self, _now: object) -> None:
        self._stale_timer = None
        self._live_at = None
        self.async_write_ha_state()

    async def async_press(self) -> None:
        """Ask the station to end its intercom call; a refusal names its cause."""

        try:
            await self._entry.runtime_data.api.async_intercom_hangup()
        except C300XStationBusyError as err:
            raise home_assistant_error("intercom_hangup_busy", entry=self._entry) from err
        except C300XAgentApiConnectionError as err:
            key = _REFUSALS.get(err.agent_state or "", "intercom_hangup_failed")
            raise home_assistant_error(key, entry=self._entry) from err
        except C300XAgentApiError as err:
            raise home_assistant_error("intercom_hangup_failed", entry=self._entry) from err

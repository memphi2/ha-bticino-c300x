"""Wake the station's display pages when what they show changed.

Callers only schedule: a burst of changes is coalesced into one event to the
agent, which the pages waiting for it then read.
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant

from .api import C300XAgentApiError
from .api_errors import C300XDisplayBridgeNotRegisteredError
from .data import BticinoC300XRuntimeData
from .display_unread import async_send_unread_event
from .entry_types import BticinoC300XConfigEntry

_LOGGER = logging.getLogger(__name__)


def async_schedule_display_bridge_notify(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    *, notifications: bool = False,
) -> None:
    """Schedule one non-blocking display bridge wake-up."""

    runtime_data = getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return
    connection_state = getattr(runtime_data, "connection_state", None)
    if connection_state is not None and not connection_state.available:
        if notifications:
            runtime_data.resources.display_bridge_registration_pending = True
        return
    if not notifications and getattr(runtime_data, "display_bridge_alarm_unheard", False):
        # No page of the station shows dashboard state. The page that opens
        # next reads it and by that request ends the pause.
        return
    runtime_data.display_bridge_notify_dirty = True
    if notifications:
        runtime_data.display_bridge_notify_messages = True
    if getattr(runtime_data, "display_bridge_alarm_notify_pending", False):
        return
    runtime_data.display_bridge_alarm_notify_pending = True
    hass.add_job(_async_notify_display_bridge_alarm_if_listening, hass, entry, runtime_data)


async def _async_notify_display_bridge_alarm_if_listening(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    runtime_data: BticinoC300XRuntimeData | None = None,
) -> None:
    """Advance the event revision, including between long-poll requests."""

    runtime_data = runtime_data or getattr(entry, "runtime_data", None)
    if runtime_data is None:
        return

    def is_current_runtime() -> bool:
        return getattr(entry, "runtime_data", None) is runtime_data

    try:
        if not is_current_runtime():
            return
        while True:
            # Coalesce a state-event burst without dropping changes during delivery.
            await asyncio.sleep(0.05)
            if not is_current_runtime():
                return
            runtime_data.display_bridge_notify_dirty = False
            topic = "notifications" if getattr(runtime_data, "display_bridge_notify_messages", False) else "alarm"
            runtime_data.display_bridge_notify_messages = False
            try:
                if topic == "notifications":
                    await async_send_unread_event(entry, runtime_data, runtime_data.api, topic)
                else:
                    asked = getattr(runtime_data, "display_bridge_requests", 0)
                    answer = await runtime_data.api.async_notify_display_bridge_event(topic)
                    if (
                        isinstance(answer, dict)
                        and answer.get("listening") is False
                        and asked == getattr(runtime_data, "display_bridge_requests", 0)
                    ):
                        runtime_data.display_bridge_alarm_unheard = True
            except C300XAgentApiError as err:
                _LOGGER.debug("C300X display bridge event failed", exc_info=True)
                registration_lost = isinstance(err, C300XDisplayBridgeNotRegisteredError)
                if (
                    (registration_lost or topic == "notifications")
                    and is_current_runtime()
                    and not runtime_data.resources.closed
                ):
                    from .events import async_notify_runtime_registration_failed

                    runtime_data.resources.display_bridge_registration_pending = True
                    async_notify_runtime_registration_failed(
                        hass, entry, prompt=registration_lost,
                    )
            if not runtime_data.display_bridge_notify_dirty:
                break
    finally:
        runtime_data.display_bridge_alarm_notify_pending = False
        runtime_data.display_bridge_notify_dirty = False

"""The talk key on the station's display: the house symbol of its home page.

A tap on the symbol comes in over the display bridge like every other display
action and does what the **Talk to Assist** button does; a tap while the
station listens ends the listening. The symbol shows what the satellite does,
so each change of that wakes the display, which then reads the state again.

No import of Home Assistant's Assist components: the display bridge asks here
also on a station that has no satellite.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .api import C300XAgentApiError
from .assist_support import assist_satellite_supported
from .capabilities import entry_device_ui_enabled_or_patch_active
from .entry_types import BticinoC300XConfigEntry

_LOGGER = logging.getLogger(__name__)
# The display action of the key and the topic that wakes the display.
ASSIST_KEY_ACTION = "assist_key"
ASSIST_DISPLAY_TOPIC = "assist"
ASSIST_DISPLAY_IDLE = "idle"
ASSIST_DISPLAY_LISTENING = "listening"
_SHOWN = frozenset({ASSIST_DISPLAY_LISTENING, "processing", "responding"})


def _satellite(entry: BticinoC300XConfigEntry) -> Any | None:
    runtime = getattr(entry, "runtime_data", None)
    if not assist_satellite_supported(getattr(runtime, "capabilities", None)):
        return None
    satellite = getattr(runtime, "assist_satellite", None)
    return satellite if satellite is not None and satellite.available else None


def assist_display_state(entry: BticinoC300XConfigEntry) -> str | None:
    """What the symbol shows; None where the station has no talk key."""

    satellite = _satellite(entry)
    if satellite is None:
        return None
    if satellite.mic_open:
        return ASSIST_DISPLAY_LISTENING
    state = str(satellite.state)
    return state if state in _SHOWN else ASSIST_DISPLAY_IDLE


def assist_display_status(entry: BticinoC300XConfigEntry) -> dict[str, str]:
    """The part of the display's state read that a station with a talk key gets."""

    state = assist_display_state(entry)
    return {} if state is None else {"assist": state}


async def async_assist_key(entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    """A tap on the symbol: listen when idle, end the listening while the microphone is open."""

    satellite = _satellite(entry)
    if satellite is None:
        raise KeyError(ASSIST_KEY_ACTION)
    ok = True
    if satellite.mic_open:
        satellite.async_stop_listening()
    elif assist_display_state(entry) == ASSIST_DISPLAY_IDLE:
        try:
            await satellite.async_listen()
        except HomeAssistantError as err:
            _LOGGER.debug("The talk key of the C300X did not start Assist: %s", err)
            ok = False
    return {
        "ok": ok,
        "action_id": ASSIST_KEY_ACTION,
        "assist": assist_display_state(entry) or ASSIST_DISPLAY_IDLE,
    }


@callback
def async_show_assist_state_on_display(
    hass: HomeAssistant, entry: BticinoC300XConfigEntry, entity_id: str,
) -> Callable[[], None]:
    """Wake the display at each change of the satellite's state; returns the unsubscribe."""

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None or (old is not None and old.state == new.state):
            return
        if not entry_device_ui_enabled_or_patch_active(entry):
            return
        entry.async_create_background_task(
            hass, _async_wake_display(entry), f"{entity_id} display state",
        )

    return async_track_state_change_event(hass, entity_id, changed)


async def _async_wake_display(entry: BticinoC300XConfigEntry) -> None:
    try:
        await entry.runtime_data.api.async_notify_display_bridge_event(ASSIST_DISPLAY_TOPIC)
    except C300XAgentApiError as err:
        # The display reads the state again when its home page is shown.
        _LOGGER.debug("The C300X display was not told the Assist state: %s", err)

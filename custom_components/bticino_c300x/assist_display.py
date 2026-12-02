"""The talk key on the station's display: the house symbol of its home page.

A tap on the symbol comes in over the display bridge like every other display
action and does what the **Talk to Assist** button does; a tap while the
station listens ends the listening. The key exists only while the assistant
the satellite would run has speech-to-text and text-to-speech; the display
asks at every state read, so it follows a change of the assistant the next
time its home page is shown. The station waits three seconds for the
answer to a tap and the microphone can take longer to open, so the tap is
answered at once with the state the satellite moves to, and the start runs
on as a task of the entry. The symbol shows what the satellite does, so each
change of that wakes the display, which then reads the state again.

No import of Home Assistant's Assist components: the display bridge asks here
also on a station that has no satellite.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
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
    if satellite is None or not satellite.available:
        return None
    # An assistant that cannot hear or speak ends a run at once: no talk key.
    return satellite if satellite.speech_ready else None


def assist_display_state(entry: BticinoC300XConfigEntry) -> str | None:
    """What the symbol shows; None where the station has no talk key."""

    satellite = _satellite(entry)
    if satellite is None:
        return None
    if satellite.mic_open or satellite.opening:
        return ASSIST_DISPLAY_LISTENING
    state = str(satellite.state)
    return state if state in _SHOWN else ASSIST_DISPLAY_IDLE


def assist_display_status(entry: BticinoC300XConfigEntry) -> dict[str, str]:
    """The part of the display's state read that a station with a talk key gets."""

    state = assist_display_state(entry)
    return {} if state is None else {"assist": state}


async def async_assist_key(entry: BticinoC300XConfigEntry) -> dict[str, Any]:
    """A tap on the symbol: listen when idle, end the listening while the microphone is open.

    Answers without waiting for the microphone, with the state the satellite
    moves to. A tap while the microphone is still being opened does nothing:
    that one start goes on. So does a tap while the assistant thinks or answers.
    """

    satellite = _satellite(entry)
    if satellite is None:
        raise KeyError(ASSIST_KEY_ACTION)
    ok = True
    if satellite.mic_open:
        satellite.async_stop_listening()
    elif assist_display_state(entry) == ASSIST_DISPLAY_IDLE:
        ok = satellite.async_listen_in_background()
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
            hass, async_wake_assist_display(entry), f"{entity_id} display state",
        )

    return async_track_state_change_event(hass, entity_id, changed)


async def async_wake_assist_display(entry: BticinoC300XConfigEntry) -> None:
    """Tell the display to read the Assist state again."""

    try:
        await entry.runtime_data.api.async_notify_display_bridge_event(ASSIST_DISPLAY_TOPIC)
    except C300XAgentApiError as err:
        # The display reads the state again when its home page is shown.
        _LOGGER.debug("The C300X display was not told the Assist state: %s", err)

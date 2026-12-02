"""The station camera reads the agent's status anew when a view starts or ends.

A fixed unit or camera path starts and ends its view without the station
path's doorbell events, so its media state and running view (view_unit,
view_station_joins) would stay as they were. The agent's video.view_changed says
only that the view changed: the status says how.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import Event, callback

from ..const import EVENT_AGENT_EVENT_RECEIVED
from ..event_types import agent_event_key

VIEW_CHANGED = "video_view_changed"


def track_view_changes(camera: Any) -> Callable[[], None]:
    """Listen for the camera's entry; each change is read once after it came."""

    pending = False

    async def read() -> None:
        nonlocal pending
        # A change during the read is read again; one before it is in it.
        while pending:
            pending = False
            await camera._async_refresh_video_status_or_none()
            camera._async_write_ha_state_if_ready()

    @callback
    def changed(event: Event) -> None:
        nonlocal pending
        if event.data.get("entry_id") != camera._entry.entry_id or agent_event_key(event.data) != VIEW_CHANGED:
            return
        pending = True
        camera._background_tasks.create(camera.hass, read(), key=VIEW_CHANGED)

    unsubscribe: Callable[[], None] = camera.hass.bus.async_listen(EVENT_AGENT_EVENT_RECEIVED, changed)
    return unsubscribe

"""The station camera follows the agent's running view.

A fixed unit or camera path starts and ends its view without the station
path's doorbell events, so its media state and running view (view_unit,
view_station_joins) would stay as they were. The agent's video.view_changed
says only that the view changed: the status says how. A change whose read
failed, or a view the camera still shows, is read again on the metrics
heartbeat, so a lost event heals there.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, cast

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from ..const import SIGNAL_VIEW_CHANGED
from ..view_unit_repair import async_sync_view_unit_issue
from .view_takeover import note_joined_view

VIEW_CHANGED = "video_view_changed"


async def async_read_video_status(camera: Any, *, apply_status: bool = True) -> dict[str, Any]:
    """Read the agent's status and apply it, unless a later read was applied first.

    Reads overlap (an event's, a stream start's, the heartbeat's): the one
    that started last says how things are, whichever answers last.
    """

    camera._status_reads_started = order = getattr(camera, "_status_reads_started", 0) + 1
    status = cast(dict[str, Any], await camera._runtime_data.api.async_doorbell_video_status())
    # Not a camera fact: it follows every read, also one that is not applied.
    if order > getattr(camera, "_start_failure_read", 0) and getattr(camera, "hass", None) is not None:
        camera._start_failure_read = order
        async_sync_view_unit_issue(camera.hass, camera._entry, status.get("bridge"))
    if apply_status and order > getattr(camera, "_status_read_applied", 0):
        camera._status_read_applied = order
        camera._view_read_failed = False
        camera._apply_status(status)
        note_joined_view(camera, camera._bridge_status.get("view"))
    return status


def note_status_written(camera: Any) -> None:
    """Facts written from an event or another read: a status read that
    started before them is older and is not applied."""

    camera._status_read_applied = getattr(camera, "_status_reads_started", 0)


def view_reconcile_due(camera: Any) -> bool:
    """A view change whose read failed, or a view the camera shows: read on the heartbeat."""

    view = getattr(camera, "_bridge_status", {}).get("view")
    return getattr(camera, "_view_read_failed", False) or isinstance(view, Mapping)


def track_view_changes(camera: Any) -> Callable[[], None]:
    """Listen for the camera's entry; each change is read once after it came."""

    pending = False

    async def read() -> None:
        nonlocal pending
        # A change during the read is read again; one before it is in it.
        while pending:
            pending = False
            if await camera._async_refresh_video_status_or_none() is None:
                camera._view_read_failed = True
            camera._async_write_ha_state_if_ready()

    @callback
    def changed(entry_id: str) -> None:
        nonlocal pending
        if entry_id != camera._entry.entry_id:
            return
        pending = True
        camera._background_tasks.create(camera.hass, read(), key=VIEW_CHANGED)

    unsubscribe: Callable[[], None] = async_dispatcher_connect(camera.hass, SIGNAL_VIEW_CHANGED, changed)
    return unsubscribe

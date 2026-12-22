"""Learn the on-demand picture control scope once per on-demand session.

The agent answers ``picture_controls_scope: "ring_and_on_demand"`` only from a
status read while it owns the media: that read runs the session's first direct
picture READ. The camera does not poll and agent events do not carry the scope,
so without a status read here the card's tune button came late, never, or from
an earlier session.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .camera_media.state_machine import MediaState
from .picture_memory import get_picture_memory

# The station applies its own picture values when the capture starts. Asking
# right at the state change could READ before that, and a failed READ makes the
# agent refuse direct control for the rest of the session.
PICTURE_SCOPE_REFRESH_DELAY_SECONDS = 2.0
_SHARED_SCOPE = "ring_and_on_demand"
_TASK_KEY = "picture_scope"
_MEMORY_TASK_KEY = "picture_memory"
# A ring may also have verified direct control; any other state has no media
# the scope could describe.
_SCOPE_STATES = frozenset({
    MediaState.ON_DEMAND_ACTIVE,
    MediaState.RING_PENDING,
    MediaState.RING_PREVIEW_ACTIVE,
    MediaState.RING_ANSWERING,
    MediaState.RING_ACTIVE,
})


def _video_kind(state: MediaState | None) -> str | None:
    if state is MediaState.ON_DEMAND_ACTIVE:
        return "view"
    return "ring" if state in _SCOPE_STATES else None


def track_picture_scope(camera: Any) -> None:
    """Call after every derived media-state change of the doorbell camera."""

    state = camera._last_media_state
    previous = getattr(camera, "_picture_scope_state", None)
    camera._picture_scope_state = state
    # Only the end of the media drops the scope; a status the agent sent is kept.
    if (previous in _SCOPE_STATES and state not in _SCOPE_STATES
            and camera._bridge_status.get("picture_controls_scope") == _SHARED_SCOPE):
        camera._bridge_status = {**camera._bridge_status, "picture_controls_scope": "ring"}
    hass = getattr(camera, "hass", None)
    memory = get_picture_memory(hass, camera._entry.entry_id)
    if memory is not None and _video_kind(state) != _video_kind(previous):
        # Each video gets the stored picture once, only while it runs.
        camera._background_tasks.cancel(_MEMORY_TASK_KEY)
        session = memory.begin(_video_kind(state))
        if session is not None and memory.kind == "ring":
            camera._background_tasks.create(
                hass, _async_apply_to_ring(camera, memory, session), key=_MEMORY_TASK_KEY)
    if (state is MediaState.ON_DEMAND_ACTIVE) == (previous is MediaState.ON_DEMAND_ACTIVE):
        return
    # Each session gets its own refresh the full delay after its own start; an
    # ended session's refresh must neither read early in the next one nor take
    # the next one's place.
    camera._picture_scope_session = getattr(camera, "_picture_scope_session", 0) + 1
    camera._background_tasks.cancel(_TASK_KEY)
    if state is MediaState.ON_DEMAND_ACTIVE and hass is not None:
        camera._background_tasks.create(
            hass, _async_refresh_scope(camera, camera._picture_scope_session), key=_TASK_KEY)


async def _async_refresh_scope(camera: Any, session: int) -> None:
    await asyncio.sleep(PICTURE_SCOPE_REFRESH_DELAY_SECONDS)
    if (camera._picture_scope_session != session
            or camera._last_media_state is not MediaState.ON_DEMAND_ACTIVE):
        return
    if await camera._async_refresh_video_status_or_none() is None:
        return
    camera._async_write_ha_state_if_ready()
    # The read verified direct control: the view can take the stored picture.
    memory = get_picture_memory(getattr(camera, "hass", None), camera._entry.entry_id)
    if (memory is not None and memory.kind == "view" and camera._picture_scope_session == session
            and camera._bridge_status.get("picture_controls_scope") == _SHARED_SCOPE):
        await memory.async_apply(camera._runtime_data.api, memory.session)


async def _async_apply_to_ring(camera: Any, memory: Any, session: object) -> None:
    # The same wait as for a view: the station sets its own values first.
    await asyncio.sleep(PICTURE_SCOPE_REFRESH_DELAY_SECONDS)
    if memory.session is session and camera._bridge_status.get("picture_controls_supported") is True:
        await memory.async_apply(camera._runtime_data.api, session)

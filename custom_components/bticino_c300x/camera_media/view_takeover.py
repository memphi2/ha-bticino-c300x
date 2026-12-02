"""The station has one on-demand view: a user's explicit start of another unit takes it over."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

VIEW_TAKEN_OVER = "view_taken_over"
_UNIT_PATH = re.compile(r"/outdoor-units/([0-9]+(?:_[0-9]+)*)/video")
_RELEASE_SECONDS = 5.0
_RELEASE_POLL_SECONDS = 0.2


def running_view_attributes(bridge: Mapping[str, Any], joined: object = None) -> dict[str, Any]:
    """The station camera's facts about the running view, from the agent's bridge.view.

    view_unit: the outdoor unit whose fixed path joins the running view, so a
    card of that unit starts beside it and only listens. view_station_joins:
    the agent says a station-path start joins the running fixed view rather
    than ending it, so a station card only listens too. view_joined: the
    station start's own outcome, from its activation answer, while the fixed
    view it joined (joined: that view as a status showed it) runs: a card that
    started with the microphone on a stale fact drops it.
    """

    view = bridge.get("view")
    view = view if isinstance(view, Mapping) else {}
    source = view.get("source")
    match = _UNIT_PATH.fullmatch(source) if isinstance(source, str) else None
    return {"view_unit": match.group(1) if match else None,
            "view_station_joins": view.get("station_joins") is True,
            "view_joined": isinstance(joined, Mapping) and view.get("fixed") is True
            and view.get("source") == joined.get("source")}


def note_joined_view(camera: Any, view: object) -> None:
    """After a status read: the view a station start joined, until it ends."""

    if not isinstance(view, Mapping):
        camera._station_joined_view = None
    elif getattr(camera, "_station_join_pending", False) and view.get("fixed") is True:
        camera._station_joined_view = dict(view)
    camera._station_join_pending = False


def close_fixed_views(resources: Any, keep: object | None = None) -> None:
    """Tell every open fixed-camera view, except keep's, that it was taken over."""

    for owner, close in tuple(getattr(resources, "fixed_view_closers", {}).items()):
        if owner is not keep:
            close(VIEW_TAKEN_OVER)


def note_activation(runtime: Any, result: object, camera: Any = None) -> None:
    """An activation that ended another unit's view closes the fixed views that showed it.

    camera: the station camera whose start it was. When the start joined a
    fixed view, the next status read names that view (note_joined_view)."""

    if camera is not None:
        camera._station_join_pending = isinstance(result, Mapping) and result.get("view_joined") is True
        camera._station_joined_view = None
    if isinstance(result, Mapping) and result.get("view_taken_over") is True:
        close_fixed_views(getattr(runtime, "resources", None))


async def async_take_view(runtime: Any, source: str, taker: object) -> None:
    """Before a fixed camera opens source: end a running view of another unit.

    The agent's status names the running view by the fixed path that joins it
    (`bridge.view.source`), without opening a connection: a view of source is
    joined and left running, any other one would refuse source's connection.
    """

    try:
        status = await runtime.api.async_doorbell_video_status()
    except Exception:  # noqa: BLE001 - the stream reports an unreachable agent
        return
    view = _bridge(status).get("view")
    if not isinstance(view, Mapping) or view.get("source") == urlsplit(source).path:
        return
    resources = runtime.resources
    close_fixed_views(resources, keep=taker)
    if (prepare := getattr(resources, "prepare_doorbell_video_stop", None)) is not None:
        await prepare(VIEW_TAKEN_OVER)
    await runtime.api.async_stop_doorbell_video()
    await _async_wait_released(runtime)


async def _async_wait_released(runtime: Any) -> None:
    """Wait, bounded, until the old view's RTSP clients have left the agent."""

    loop = asyncio.get_running_loop()
    deadline = loop.time() + _RELEASE_SECONDS
    while loop.time() < deadline:
        with suppress(Exception):
            clients = _bridge(await runtime.api.async_doorbell_video_status()).get("clients")
            if not isinstance(clients, int) or clients <= 0:
                return
        await asyncio.sleep(_RELEASE_POLL_SECONDS)


def _bridge(status: object) -> Mapping[str, Any]:
    bridge = status.get("bridge") if isinstance(status, Mapping) else None
    return bridge if isinstance(bridge, Mapping) else {}

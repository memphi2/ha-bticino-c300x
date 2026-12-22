"""Share the entrance camera's pictures and optional listener, not a second view."""

import asyncio
import re
from contextlib import aclosing
from types import SimpleNamespace

import av
from homeassistant.components import camera
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from .capabilities import capability_is_supported
from .identity import station_id
from .panel_packets import CameraClosed, dimensions, packet
from .panel_talk import PanelTalk


def _start(headers, data):
    """Wait for an IDR with both H.264 parameter sets, including separate packets."""
    keyframe = False
    inline = set()
    for nal in re.split(rb"\x00\x00\x00?\x01", data)[1:]:
        if not nal:
            continue
        kind = nal[0] & 31
        if kind in (7, 8) and len(nal) <= 65536:
            headers[kind] = b"\x00\x00\x00\x01" + nal
            inline.add(kind)
        elif kind == 5:
            keyframe = True
    if not keyframe or len(headers) != 2:
        return None
    if len(inline) != 2:
        data = headers[7] + headers[8] + data
    parser = av.CodecContext.create("h264", "r")
    parser.parse(data)
    parser.parse(None)
    if not parser.width or not parser.height:
        return None
    return dimensions(parser.width, parser.height, parser.display_aspect_ratio), data


async def play(view, index, key):
    """Bind the camera to its owning entry and the panel to its verified station."""
    hass, entry = view.hass, view.entry
    row = er.async_get(hass).async_get(key)
    entity = camera.get_camera_from_entity_id(hass, key)
    runtime = entry.runtime_data
    identity = station_id(entry)
    if (
        not row
        or row.platform != "bticino_c3x2"
        or not row.config_entry_id
        or hass.config_entries.async_get_entry(row.config_entry_id) is not entity.entry
        or runtime.agent_info.get("device_id") != identity
    ):
        raise CameraClosed("no_stream_source")

    # The source compares the configured destination with its live identity.
    destination = SimpleNamespace(
        unique_id=identity,
        runtime_data=SimpleNamespace(
            data=SimpleNamespace(identity=runtime.agent_info["device_id"])
        ),
    )
    if view.report is not None:
        view.report["transport"] = "c3x2"
    talk = None
    if (
        view.speaker is not None
        and capability_is_supported(getattr(runtime, "capabilities", {}), "mic_capture")
        and getattr(entity.camera_capabilities, "two_way_audio", False) is True
    ):
        talk = PanelTalk(view, index)
    view.talk = talk
    try:
        await _watch(view, index, entity, destination, runtime)
    finally:
        view.talk = None
        if talk:
            await talk.close()


async def _watch(view, index, entity, destination, runtime):
    hass, entry = view.hass, view.entry
    size = None
    headers = {}
    async with (
        aclosing(entity.panel_pictures(destination, sound=view.speaker, talk=view.talk)) as pictures,
        asyncio.timeout(15) as deadline,
    ):
        async for picture in pictures:
            if (
                view.failed.is_set()
                or entry.state is not ConfigEntryState.LOADED
                or entry.runtime_data is not runtime
            ):
                return
            data = picture
            if size is None:
                start = await hass.async_add_executor_job(_start, headers, data)
                if start is None:
                    continue
                size, data = start
            width, height, aspect = size
            await view.pace(picture)
            await view.send(packet(index, "H", width, height, data, round(aspect * 10000)))
            deadline.reschedule(asyncio.get_running_loop().time() + 6)
    if size is None:
        raise CameraClosed("no_stream_source")

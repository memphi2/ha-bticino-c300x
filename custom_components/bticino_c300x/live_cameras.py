"""Live camera video on the station display.

A camera tile of the display dashboard can carry the address of an H.264
stream, and so does the HA dashboard page (ha_dashboard_page.py). Home
Assistant names such a camera to the agent, which reads the stream itself
when the display page starts a view by the camera's name. The agent keeps the
names in memory only, so they are sent again after every registration pass
and after an agent restart.

An address may hold a password: it is never logged and never part of the
data sent to the display or of the diagnostics. Only the name travels.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import TYPE_CHECKING, Any

from .const import (
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    DOMAIN,
)
from .entry_config import entry_config_value
from .error_text import compact_error_text
from .ha_dashboard_page import (
    HA_DASHBOARD_CAMERA,
    STILL_URL_KEY,
    configured_ha_dashboard_page,
    ha_dashboard_stream,
)
from .live_camera_address import entry_live_camera_supported, live_camera_url

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .data import BticinoC300XRuntimeData

# The override key of a tile that holds the address.
LIVE_URL_KEY = "live_url"
LIVE_CAMERA_DOMAIN = "camera"
# The agent's limits, see "Live camera view" in native_agent/API.md.
LIVE_CAMERAS_MAX = 8
_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,63}")


def live_camera_id(entity_id: str) -> str:
    """Return the name the agent and the display know the camera by.

    The entity ID where the agent takes it, a digest of it otherwise.
    """

    if _ID_RE.fullmatch(entity_id):
        return entity_id
    return "camera." + hashlib.sha256(entity_id.encode()).hexdigest()[:32]


def live_camera_addresses(entity_ids: Any, overrides: Any) -> dict[str, str]:
    """Return entity -> address of the camera tiles that have a valid one."""

    result: dict[str, str] = {}
    if not isinstance(overrides, dict):
        return result
    for entity_id in entity_ids or ():
        options = overrides.get(entity_id)
        if not str(entity_id).startswith(LIVE_CAMERA_DOMAIN + ".") or not isinstance(options, dict):
            continue
        try:
            url = live_camera_url(options.get(LIVE_URL_KEY))
        except ValueError:
            continue
        result[str(entity_id)] = url
    return result


def configured_live_cameras(entry: Any) -> dict[str, str]:
    """Return name -> address of the cameras the agent is to know.

    The HA dashboard page comes first, then the camera tiles; the settings
    keep them within the agent's places together.
    """

    cameras = ha_dashboard_stream(entry)
    addresses = live_camera_addresses(
        entry_config_value(entry, CONF_DASHBOARD_ENTITIES, []),
        entry_config_value(entry, CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES, {}),
    )
    cameras.update((live_camera_id(entity_id), url) for entity_id, url in addresses.items())
    return dict(list(cameras.items())[:LIVE_CAMERAS_MAX])


def live_camera_tile_id(entry: Any, entity_id: str) -> str | None:
    """Return the camera name for the tile's data, or None for a tile as before."""

    if not entry_live_camera_supported(entry):
        return None
    name = live_camera_id(entity_id)
    return name if name in configured_live_cameras(entry) else None


async def async_sync_live_cameras(hass: Any, entry: Any, *, restarted: bool = False) -> None:
    """Name the configured cameras to the agent and forget the others.

    The first pass of a loaded entry and a pass after an agent restart send
    every address, because an address may have changed with the options. A
    later pass sends only what the agent no longer knows, and asks nothing
    when no camera is configured.
    """

    runtime: BticinoC300XRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is None or not entry_live_camera_supported(entry):
        return
    api = runtime.api
    wanted = configured_live_cameras(entry)
    send_all = restarted or not getattr(runtime, "live_cameras_named", False)
    if not wanted and not send_all:
        # Nothing to name, and what an earlier entry named was forgotten.
        return
    status = await api.async_live_cameras()
    known = set(status["cameras"])
    def current() -> bool:
        return getattr(entry, "runtime_data", None) is runtime

    # Forget first: the agent has a fixed number of places.
    for name in sorted(known - set(wanted)):
        if not current():
            return
        await api.async_set_live_camera(name, "")
    for name, url in wanted.items():
        if not current():
            return
        if send_all or name not in known:
            page = configured_ha_dashboard_page(entry) if name == HA_DASHBOARD_CAMERA else None
            still = (page or {}).get(STILL_URL_KEY, "")
            if still.startswith("https://"):
                await api.async_set_live_camera(name, url, media_still=still)
            else:
                await api.async_set_live_camera(name, url)
    if current():
        runtime.live_cameras_named = True


async def async_sync_live_cameras_safely(hass: Any, entry: Any, *, restarted: bool = False) -> None:
    """Run a pass that never fails its caller; the next pass tries again."""

    try:
        await async_sync_live_cameras(hass, entry, restarted=restarted)
    except Exception as err:  # noqa: BLE001 - the display's live view is not registration
        # The error of a request never holds its body, so no address is logged.
        _LOGGER.debug("C300X live cameras were not named: %s", compact_error_text(err))


def async_schedule_live_camera_sync(hass: Any, entry: Any) -> None:
    """Name the cameras again after the agent said that it restarted."""

    if not entry_live_camera_supported(entry) or not configured_live_cameras(entry):
        return
    entry.async_create_background_task(
        hass,
        async_sync_live_cameras_safely(hass, entry, restarted=True),
        f"{DOMAIN}_live_cameras_{entry.entry_id}",
        eager_start=False,
    )

"""Discover the Page 0 renderer and the addresses the monitor can reach.

Supervisor supplies the stream path and port mappings; Home Assistant supplies
the IPv4 address on the route to the monitor. Touch pairing requires the
verified renderer app to be running with touch enabled and its HTTPS port mapped.
A standalone renderer can provide the RTSP stream and HTTP still picture,
but entering a touch address does not pair it.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.hassio import is_hassio

from .discovery_move import async_ipv4_addresses
from .ha_dashboard_page import STILL_URL_KEY, STREAM_URL_KEY, TOUCH_URL_KEY

_LOGGER = logging.getLogger(__name__)

RENDERER_SLUG_SUFFIX = "_c300x_dashboard"
_PROJECT = "https://github.com/memphi2/ha-c300x-dashboard"
_RTSP_PORT = "8564/tcp"
_HTTP_PORT = "8565/tcp"
_DEFAULT_RTSP_PATH = "dash"
# The renderer app's rule for the stream path.
_RTSP_PATH_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")


@dataclass(frozen=True)
class RendererAddon:
    """The installed renderer app and its station-facing addresses."""

    name: str
    host: str
    addresses: dict[str, str]
    managed_touch: bool = False
    slug: str = ""


def supports_station_touch(options: Mapping[str, Any]) -> bool:
    """Station touches use 800x480 picture pixels, before renderer crop and zoom."""
    return (
        options.get("touch_enabled") is True
        and options.get("width", 800) == 800
        and options.get("height", 480) == 480
    )


async def async_renderer_addon(hass: HomeAssistant, agent_host: str) -> RendererAddon | None:
    """Return an installed renderer app with usable picture addresses, if available."""

    if not is_hassio(hass):
        return None
    info = await _async_addon_info(hass)
    if info is None:
        return None
    host = await _async_host_address(hass, agent_host)
    if host is None:
        return None
    network = info.get("network") or {}
    rtsp_port = _host_port(network, _RTSP_PORT)
    http_port = _host_port(network, _HTTP_PORT)
    if rtsp_port is None or http_port is None:
        # Both picture ports must be reachable from the station.
        return None
    options = info.get("options") or {}
    path = options.get("rtsp_path")
    path = path if isinstance(path, str) and _RTSP_PATH_RE.fullmatch(path) else _DEFAULT_RTSP_PATH
    addresses = {
        STREAM_URL_KEY: f"rtsp://{host}:{rtsp_port}/{path}",
        STILL_URL_KEY: f"http://{host}:{http_port}/still",
    }
    touch_port = _host_port(network, "8566/tcp") if "8566/tcp" in network else None
    if supports_station_touch(options) and touch_port is not None:
        addresses[TOUCH_URL_KEY] = f"https://{host}:{touch_port}/touch"
    managed = (
        info["project"]
        and info.get("started") is True
        and TOUCH_URL_KEY in addresses
    )
    return RendererAddon(str(info.get("name") or info["slug"]), host, addresses, managed, info["slug"])


async def _async_addon_info(hass: HomeAssistant) -> dict[str, Any] | None:
    """Read the installed renderer's options and port mapping, preferring a running app."""

    from homeassistant.components.hassio import (
        HassioNotReadyError,
        SupervisorError,
        get_addons_list,
        get_supervisor_client,
    )

    try:
        addons = get_addons_list(hass)
    except HassioNotReadyError:
        return None
    found = sorted(
        (addon for addon in addons if str(addon.get("slug", "")).endswith(RENDERER_SLUG_SUFFIX)),
        key=lambda addon: addon.get("state") != "started",
    )
    if not found:
        return None
    client = get_supervisor_client(hass)
    fallback = None
    for addon in found:
        started = addon.get("state") == "started"
        if fallback and not started:
            break
        slug = str(addon["slug"])
        try:
            info = await client.addons.addon_info(slug)
        except SupervisorError:
            continue
        project = await async_is_project_renderer(client, slug, info)
        result = {"slug": slug, "project": project, "started": started,
                  "name": info.name, "options": info.options, "network": info.network}
        if project:
            return result
        if fallback is None:
            fallback = result
    return fallback


async def async_is_project_renderer(client: Any, slug: str, info: Any) -> bool:
    """Only the Supervisor's installed source, not a third-party homepage, can authorize pairing."""
    repository = info.repository
    if not repository or slug != f"{repository}{RENDERER_SLUG_SUFFIX}":
        return False
    if repository == "local":
        # A local export has no repository URL; the administrator installed it directly.
        source = info.url
    else:
        from homeassistant.components.hassio import SupervisorError

        try:
            repo = await client.store.repository_info(repository)
        except SupervisorError:
            _LOGGER.debug("Cannot verify the Supervisor repository of %s", slug)
            return False
        source = repo.source if repo.slug == repository else None
    return isinstance(source, str) and source.lower().rstrip("/").removesuffix(".git") == _PROJECT


def _host_port(network: Mapping[str, Any], container_port: str) -> int | None:
    """Return the mapped host port, or None if the port is disabled."""

    port = network.get(container_port, int(container_port.split("/", 1)[0]))
    return port if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536 else None


async def _async_host_address(hass: HomeAssistant, agent_host: str) -> str | None:
    """Return the IPv4 address of this host on the route to the station."""

    from homeassistant.components import network

    if not agent_host.strip():
        return None
    sources: set[str] = set()
    for target in await async_ipv4_addresses(agent_host):
        try:
            address = ipaddress.IPv4Address(await network.async_get_source_ip(hass, target))
        except (HomeAssistantError, ValueError):
            return None
        if address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast:
            return None
        sources.add(str(address))
    # A name resolving across different interfaces has no unique advertised host.
    return sources.pop() if len(sources) == 1 else None

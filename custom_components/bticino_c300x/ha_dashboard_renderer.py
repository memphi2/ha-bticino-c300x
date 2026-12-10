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
from .ha_dashboard_page import (
    ADDRESS_KEYS,
    ENABLED_KEY,
    STILL_URL_KEY,
    STREAM_URL_KEY,
    TOUCH_URL_KEY,
    ha_dashboard_page_active,
)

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
    assigned_station: str = ""


def supports_station_touch(options: Mapping[str, Any]) -> bool:
    """Station touches use 800x480 picture pixels, before renderer crop and zoom."""
    return (
        options.get("touch_enabled") is True
        and options.get("width", 800) == 800
        and options.get("height", 480) == 480
    )


def renderer_addresses(host: str, info: Any) -> dict[str, str]:
    """Derive the station-facing addresses from this instance's effective options and ports."""
    network = info.network or {}
    rtsp_port = _host_port(network, _RTSP_PORT)
    http_port = _host_port(network, _HTTP_PORT)
    if rtsp_port is None or http_port is None:
        # Both picture ports must be reachable from the station.
        return {}
    options = info.options or {}
    path = options.get("rtsp_path")
    path = path if isinstance(path, str) and _RTSP_PATH_RE.fullmatch(path) else _DEFAULT_RTSP_PATH
    addresses = {
        STREAM_URL_KEY: f"rtsp://{host}:{rtsp_port}/{path}",
        STILL_URL_KEY: f"http://{host}:{http_port}/still",
    }
    touch_port = _host_port(network, "8566/tcp") if "8566/tcp" in network else None
    if supports_station_touch(options) and touch_port is not None:
        addresses[TOUCH_URL_KEY] = f"https://{host}:{touch_port}/touch"
    media_schema = any(field.get("name") == "media_psk" for field in getattr(info, "schema", None) or [])
    if options.get("media_psk") or (media_schema and TOUCH_URL_KEY in addresses):
        still_port = _host_port(network, "8567/tcp") if "8567/tcp" in network else None
        if not media_schema or still_port is None or TOUCH_URL_KEY not in addresses:
            return {}
        addresses[STREAM_URL_KEY] = f"rtsps://{host}:{rtsp_port}/{path}"
        addresses[STILL_URL_KEY] = f"https://{host}:{still_port}/still"
    return addresses


async def async_renderer_addon(
    hass: HomeAssistant, agent_host: str, *, addresses: Mapping[str, Any] | None = None, station_id: str = "",
    assigned_only: bool = False, suggest_upgrade: bool = False,
) -> RendererAddon | None:
    """Find a saved touch page by assignment; match other pages by their addresses."""
    if not is_hassio(hass) or (assigned_only and not station_id):
        return None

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
    host = await _async_host_address(hass, agent_host)
    if host is None:
        return None
    client = get_supervisor_client(hass)
    if assigned_only:
        return await _async_assigned_renderer(client, found, host, station_id)
    expected = {key: addresses[key] for key in ADDRESS_KEYS if addresses and addresses.get(key)}
    best: RendererAddon | None = None
    best_rank: tuple[bool, bool, bool, bool, bool] | None = None
    for addon in found:
        listed_started = addon.get("state") == "started"
        # A stopped instance cannot beat a running match unless it owns this station.
        if not listed_started and best_rank and best_rank[2] and (not station_id or best_rank[0]):
            break
        slug = str(addon["slug"])
        try:
            info = await client.addons.addon_info(slug)
        except SupervisorError:
            continue
        mapped = renderer_addresses(host, info)
        if not mapped:
            continue
        mismatch = any(mapped.get(key) != value for key, value in expected.items())
        if mismatch:
            # Opening the form may upgrade this exact renderer's old view-only
            # address pair. Confirmation still requires exact current addresses.
            legacy_port = _host_port(info.network or {}, _HTTP_PORT)
            if not (suggest_upgrade and listed_started and info.state == "started"
                    and mapped[STREAM_URL_KEY].startswith("rtsps://")
                    and expected == {STREAM_URL_KEY: mapped[STREAM_URL_KEY].replace("rtsps://", "rtsp://", 1),
                                     STILL_URL_KEY: f"http://{host}:{legacy_port}/still"}):
                continue
        project = await async_is_project_renderer(client, slug, info)
        if mismatch and not project:
            continue
        owner = info.options.get("touch_station") if project else None
        mine = bool(owner) and owner == station_id
        if (owner and not mine and TOUCH_URL_KEY not in expected) or (not project and TOUCH_URL_KEY in expected):
            continue
        # A foreign owner can only match an explicitly requested touch URL. Pairing
        # will explain that refusal; it must never be suggested for a new page.
        started = listed_started and info.state == "started"
        managed = project and started and TOUCH_URL_KEY in mapped
        if managed and addresses and addresses.get(ENABLED_KEY) is True and TOUCH_URL_KEY not in expected:
            # Offer to add touch to an existing view only if both picture URLs
            # matched and the app can accept the station credential.
            managed = ha_dashboard_page_active(addresses) and any(
                field.get("name") == "touch_psk" for field in info.schema or []
            )
        rank = (mine, not owner, started, project, managed)
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best = RendererAddon(str(info.name or slug), host, mapped, managed, slug, station_id if mine else "")
        elif rank == best_rank:
            best = None
    return best


async def async_foreign_renderer_name(hass: HomeAssistant, agent_host: str, station_id: str) -> str | None:
    """Name a running renderer app that another station owns, for the form's hint."""
    if not station_id or not is_hassio(hass):
        return None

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
    host = await _async_host_address(hass, agent_host)
    if host is None:
        return None
    client = get_supervisor_client(hass)
    for addon in addons:
        slug = str(addon.get("slug", ""))
        if not slug.endswith(RENDERER_SLUG_SUFFIX) or addon.get("state") != "started":
            continue
        try:
            info = await client.addons.addon_info(slug)
            if not await async_is_project_renderer(client, slug, info):
                continue
        except SupervisorError:
            continue
        owner = (info.options or {}).get("touch_station")
        if owner and owner != station_id and info.state == "started" and renderer_addresses(host, info):
            return str(info.name or slug)
    return None


async def async_owned_renderer(hass: HomeAssistant, station_id: str) -> RendererAddon | None:
    """This station's verified renderer app, running or stopped, to release its pairing."""
    if not station_id or not is_hassio(hass):
        return None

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
    client = get_supervisor_client(hass)
    for addon in addons:
        slug = str(addon.get("slug", ""))
        if not slug.endswith(RENDERER_SLUG_SUFFIX):
            continue
        try:
            info = await client.addons.addon_info(slug)
            if (info.options or {}).get("touch_station") == station_id and await async_is_project_renderer(client, slug, info):
                return RendererAddon(str(info.name or slug), "", {}, False, slug, station_id)
        except SupervisorError:
            continue
    return None


async def _async_assigned_renderer(
    client: Any, addons: list[dict[str, Any]], host: str, station_id: str,
) -> RendererAddon | None:
    """Recover one verified assignment, even if a different app has taken its old ports."""
    from homeassistant.components.hassio import SupervisorError

    match = None
    for addon in addons:
        slug = addon["slug"]
        try:
            info = await client.addons.addon_info(slug)
            if (info.options or {}).get("touch_station") != station_id:
                continue
            if not await async_is_project_renderer(client, slug, info, raise_if_unavailable=True):
                continue
        except SupervisorError:
            # An unreadable instance may be a second assignment.
            return None
        mapped = renderer_addresses(host, info)
        if (
            match is not None or addon.get("state") != "started" or info.state != "started"
            or TOUCH_URL_KEY not in mapped or not any(field.get("name") == "touch_psk" for field in info.schema or [])
        ):
            return None
        match = RendererAddon(str(info.name or slug), host, mapped, True, slug, station_id)
    return match


async def async_is_project_renderer(client: Any, slug: str, info: Any, *, raise_if_unavailable: bool = False) -> bool:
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
            if raise_if_unavailable:
                raise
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

"""Configure the renderer for the same station-specific TLS PSK as the agent."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any

from .api_errors import C300XAgentApiConnectionError
from .ha_dashboard_page import TOUCH_URL_KEY
from .ha_dashboard_renderer import (
    RendererAddon,
    async_is_project_renderer,
    renderer_addresses,
    supports_station_touch,
)


class InvalidStationCredential(ValueError):
    """The monitor identity or maintenance credential cannot derive a touch key."""


class RendererAssigned(ValueError):
    """Another monitor already owns this renderer."""


class RendererNeedsUpdate(ValueError):
    """The installed renderer does not support station credentials."""


@dataclass(frozen=True)
class Target:
    station: str
    identity: str
    addon: RendererAddon


def touch_psk(admin: str, station_id: str, url: str) -> str:
    if len(admin.encode()) < 32 or not re.fullmatch(r"c300x-[0-9a-f]{12}", station_id):
        raise InvalidStationCredential("invalid station identity or maintenance credential")
    context = f"c300x-dashboard-touch-psk-v1\n{station_id}\n{url}"
    return hmac.new(admin.encode(), context.encode(), hashlib.sha256).hexdigest()


async def _confirm_touch(agent: Any, url: str, proof: str, *, restarted: bool) -> None:
    """A Supervisor restart may finish before the renderer accepts TLS."""
    if not restarted:
        await agent.async_check_dashboard_touch(url, proof)
        return
    async with asyncio.timeout(25):
        while True:
            try:
                await agent.async_check_dashboard_touch(url, proof)
                return
            except C300XAgentApiConnectionError as err:
                if err.http_status not in (409, 502):
                    raise
            await asyncio.sleep(2)


async def configure_touch(hass: Any, target: Target, admin: str, agent: Any) -> None:
    from aiohasupervisor.models.addons import AddonsOptions
    from homeassistant.components.hassio import get_supervisor_client

    url = target.addon.addresses[TOUCH_URL_KEY]
    psk = touch_psk(admin, target.identity, url)
    if not target.addon.managed_touch:
        raise ValueError("renderer is not managed")
    async with hass.data.setdefault("bticino_c300x.renderer_touch_lock", asyncio.Lock()):
        client = get_supervisor_client(hass)
        api = client.addons
        slug = target.addon.slug
        info = await api.addon_info(slug)
        if not await async_is_project_renderer(client, slug, info):
            raise ValueError("renderer install source is not verified")
        options = dict(info.options)
        if not supports_station_touch(options):
            raise ValueError("renderer touch disabled or incompatible picture size")
        if options.get("touch_station") not in (None, "", target.identity):
            raise RendererAssigned("renderer belongs to another station")
        if not any(item.get("name") == "touch_psk" for item in info.schema or []):
            raise RendererNeedsUpdate("renderer needs update")
        mapped = renderer_addresses(target.addon.host, info)
        if info.state != "started" or any(mapped.get(k) != v for k, v in target.addon.addresses.items()):
            raise ValueError("renderer changed since discovery")
        restarted = options.get("touch_psk") != psk or options.get("touch_station") != target.identity
        if restarted:
            await api.set_addon_options(slug, AddonsOptions(config={**options, "touch_station": target.identity, "touch_psk": psk}))
            async with asyncio.timeout(60):
                await api.restart_addon(slug)
        proof = hmac.new(psk.encode("ascii"), b"c300x-dashboard-touch-check-v1", hashlib.sha256).hexdigest()
        await _confirm_touch(agent, url, proof, restarted=restarted)

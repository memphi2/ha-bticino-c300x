"""Configure the renderer for the same station-specific TLS PSK as the agent."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .api_errors import C300XAgentApiConnectionError
from .ha_dashboard_page import STILL_URL_KEY, STREAM_URL_KEY, TOUCH_URL_KEY
from .ha_dashboard_renderer import (
    RendererAddon,
    async_is_project_renderer,
    async_owned_renderer,
    renderer_addresses,
    supports_station_touch,
)

_LOGGER = logging.getLogger(__name__)
_PAIR_KEYS = ("touch_station", "touch_psk", "media_psk")


class InvalidStationCredential(ValueError):
    """The monitor identity or maintenance credential cannot derive a touch key."""


class RendererAssigned(ValueError):
    """Another monitor already owns this renderer."""


class RendererNeedsUpdate(ValueError):
    """The installed renderer does not support station credentials."""


class StationAgentNeedsUpdate(ValueError):
    """The station agent cannot pair encrypted dashboard media yet."""


class MediaDowngrade(ValueError):
    """The renderer already pairs encrypted media and the page would drop it."""


@dataclass(frozen=True)
class Target:
    station: str
    identity: str
    addon: RendererAddon
    current: Callable[[], bool] | None = field(default=None, compare=False, repr=False)

    def check_current(self) -> None:
        if self.current is not None and not self.current():
            raise ValueError("station configuration changed during pairing")


def touch_psk(admin: str, station_id: str, url: str) -> str:
    if len(admin.encode()) < 32 or not re.fullmatch(r"c300x-[0-9a-f]{12}", station_id):
        raise InvalidStationCredential("invalid station identity or maintenance credential")
    context = f"c300x-dashboard-touch-psk-v1\n{station_id}\n{url}"
    return hmac.new(admin.encode(), context.encode(), hashlib.sha256).hexdigest()


def media_psk(admin: str, station_id: str, stream: str) -> str:
    if len(admin.encode()) < 32 or not re.fullmatch(r"c300x-[0-9a-f]{12}", station_id) or not stream.startswith("rtsps://"):
        raise InvalidStationCredential("invalid dashboard media pairing")
    context = f"c300x-dashboard-media-psk-v1\n{station_id}\n{stream}"
    return hmac.new(admin.encode(), context.encode(), hashlib.sha256).hexdigest()


async def _confirm_touch(agent: Any, url: str, proof: str, *, restarted: bool, target: Target | None = None) -> None:
    """A Supervisor restart may finish before the renderer accepts TLS."""
    if not restarted:
        await agent.async_check_dashboard_touch(url, proof)
        return
    async with asyncio.timeout(25):
        while True:
            if target:
                target.check_current()
            try:
                await agent.async_check_dashboard_touch(url, proof)
                return
            except C300XAgentApiConnectionError as err:
                if err.http_status not in (409, 502):
                    raise
            await asyncio.sleep(2)


async def _verified_info(client: Any, slug: str) -> Any:
    info = await client.addons.addon_info(slug)
    if not await async_is_project_renderer(client, slug, info):
        raise ValueError("renderer install source is not verified")
    if info.repository != "local":
        # Repository verification awaited a separate request. Do not write an old
        # options snapshot over edits that completed while it was outstanding.
        fresh = await client.addons.addon_info(slug)
        if fresh.repository != info.repository:
            raise ValueError("renderer install source changed")
        return fresh
    return info


async def _options(client: Any, target: Target) -> dict[str, Any]:
    info = await _verified_info(client, target.addon.slug)
    target.check_current()
    options = dict(info.options)
    if not supports_station_touch(options):
        raise ValueError("renderer touch disabled or incompatible picture size")
    owner = options.get("touch_station")
    if owner not in (None, "", target.identity):
        raise RendererAssigned("renderer belongs to another station")
    if target.addon.assigned_station and owner != target.addon.assigned_station:
        raise ValueError("renderer assignment changed since discovery")
    if not any(item.get("name") == "touch_psk" for item in info.schema or []):
        raise RendererNeedsUpdate("renderer needs update")
    mapped = renderer_addresses(target.addon.host, info)
    if info.state != "started" or any(mapped.get(k) != v for k, v in target.addon.addresses.items()):
        raise ValueError("renderer changed since discovery")
    return options


def _pair(options: dict[str, Any]) -> dict[str, Any]:
    return {key: options[key] for key in _PAIR_KEYS if key in options}


async def _require_pair(client: Any, target: Target, pair: dict[str, str]) -> None:
    if _pair(await _options(client, target)) != pair:
        raise ValueError("renderer assignment changed during pairing")


async def _settle(work: Awaitable[None], seconds: int) -> None:
    """Keep the lock until a submitted Supervisor operation settles, even on cancellation."""
    task = asyncio.create_task(asyncio.wait_for(work, timeout=seconds))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


async def _undo(client: Any, slug: str, pair: dict[str, str], previous: dict[str, Any], restart: bool) -> None:
    """Undo only our two fields, preserving other owners, settings and stopped apps."""
    from aiohasupervisor.models.addons import AddonsOptions

    info = await _verified_info(client, slug)
    if _pair(info.options) != pair:
        return
    config = {k: v for k, v in info.options.items() if k not in _PAIR_KEYS}
    await client.addons.set_addon_options(slug, AddonsOptions(config={**config, **previous}))
    if restart and info.state == "started":
        fresh = await _verified_info(client, slug)
        if fresh.state == "started" and _pair(fresh.options) == previous:
            await client.addons.restart_addon(slug)


async def configure_touch(hass: Any, target: Target, admin: str, agent: Any) -> None:
    from aiohasupervisor.models.addons import AddonsOptions
    from homeassistant.components.hassio import get_supervisor_client

    url = target.addon.addresses[TOUCH_URL_KEY]
    psk = touch_psk(admin, target.identity, url)
    if not target.addon.managed_touch:
        raise ValueError("renderer is not managed")
    pair = {"touch_station": target.identity, "touch_psk": psk}
    if target.addon.addresses.get(STILL_URL_KEY, "").startswith("https://"):
        if (await agent.async_live_cameras()).get("paired_media") is not True:
            raise StationAgentNeedsUpdate("update station agent before pairing encrypted media")
        pair["media_psk"] = media_psk(admin, target.identity, target.addon.addresses[STREAM_URL_KEY])
    proof = hmac.new(psk.encode("ascii"), b"c300x-dashboard-touch-check-v1", hashlib.sha256).hexdigest()
    async with hass.data.setdefault("bticino_c300x.renderer_touch_lock", asyncio.Lock()):
        client = get_supervisor_client(hass)
        slug = target.addon.slug
        options = await _options(client, target)
        previous = _pair(options)
        if previous.get("media_psk") and "media_psk" not in pair:
            raise MediaDowngrade("cannot downgrade paired dashboard media")
        if previous == pair:
            try:
                await _confirm_touch(agent, url, proof, restarted=False)
            except C300XAgentApiConnectionError as err:
                if err.http_status != 502:
                    raise
                # Persisted credentials may never have reached the running app.
            else:
                await _require_pair(client, target, pair)
                return
        restart = False
        try:
            if previous != pair:
                await _settle(client.addons.set_addon_options(slug, AddonsOptions(config={**options, **pair})), 15)
            await _require_pair(client, target, pair)
            restart = True
            await _settle(client.addons.restart_addon(slug), 60)
            await _confirm_touch(agent, url, proof, restarted=True, target=target)
            await _require_pair(client, target, pair)
        except (Exception, asyncio.CancelledError):
            if previous != pair:
                try:
                    await _settle(_undo(client, slug, pair, previous, restart), 75)
                except Exception as err:
                    # Supervisor errors can include the entire submitted config.
                    _LOGGER.warning("Could not restore renderer pairing: %s", type(err).__name__)
            raise


async def release_owned_renderer(hass: Any, identity: str) -> None:
    renderer = await async_owned_renderer(hass, identity)
    if renderer is not None:
        await release_touch(hass, Target("", identity, renderer))


async def release_touch(hass: Any, target: Target) -> None:
    """Give the renderer back: drop this station's pairing and restart so the app forgets it."""
    from aiohasupervisor.models.addons import AddonsOptions
    from homeassistant.components.hassio import get_supervisor_client

    async with hass.data.setdefault("bticino_c300x.renderer_touch_lock", asyncio.Lock()):
        client = get_supervisor_client(hass)
        slug = target.addon.slug
        info = await _verified_info(client, slug)
        if info.options.get("touch_station") != target.identity:
            return
        config = {key: value for key, value in info.options.items() if key not in _PAIR_KEYS}
        restart = False
        try:
            await _settle(client.addons.set_addon_options(slug, AddonsOptions(config=config)), 15)
            if info.state == "started":
                restart = True
                await _settle(client.addons.restart_addon(slug), 60)
        except (Exception, asyncio.CancelledError):
            await _settle(_undo(client, slug, {}, _pair(info.options), restart), 75)
            raise

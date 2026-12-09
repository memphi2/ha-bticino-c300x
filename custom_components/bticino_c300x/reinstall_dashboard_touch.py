"""Recover a saved Page 0 renderer pairing after a station credential change."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.helpers import aiohttp_client

from . import dashboard_pairing, ha_dashboard_renderer
from .api import C300XAgentApi, build_agent_base_url
from .config_flow_entry_update import async_ensure_entry_reload
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_HA_DASHBOARD_PAGE,
    CONF_MAINTENANCE_TOKEN,
    CONF_STATION_ID,
    DEFAULT_AGENT_PORT,
)
from .entry_config import entry_config_value
from .ha_dashboard_page import (
    ADDRESS_KEYS,
    STILL_URL_KEY,
    TOUCH_URL_KEY,
    ha_dashboard_page_active,
    normalize_ha_dashboard_page,
)

_LOGGER = logging.getLogger(__name__)


def clear_touch_repair(hass: Any, entry: Any) -> None:
    """Clear only this entry's pairing issue after a verified pairing or Page 0 save."""
    from .repair_issues import DASHBOARD_TOUCH_REPAIR, async_delete_repair_issue

    async_delete_repair_issue(hass, entry.entry_id, DASHBOARD_TOUCH_REPAIR)


def _touch_addresses(entry: Any) -> dict[str, str]:
    page = normalize_ha_dashboard_page(entry_config_value(entry, CONF_HA_DASHBOARD_PAGE))
    if not ha_dashboard_page_active(page) or not page.get(TOUCH_URL_KEY):
        return {}
    return {key: page[key] for key in ADDRESS_KEYS}


async def async_restore_changed_touch_key(hass: Any, entry: Any, previous: str) -> None:
    """Only a change of the effective, saved maintenance key invalidates the pairing."""
    admin = entry_config_value(entry, CONF_MAINTENANCE_TOKEN, "")
    if admin != previous:
        await async_restore_touch(hass, entry, admin, install_verified=bool(admin))


async def async_restore_touch(hass: Any, entry: Any, admin: str, *, install_verified: bool) -> None:
    addresses = _touch_addresses(entry)
    if not addresses:
        return
    from .repair_issues import async_create_touch_repair

    identity = entry_config_value(entry, CONF_STATION_ID, "")
    host = entry_config_value(entry, CONF_AGENT_HOST, "")
    port = entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT)
    token = entry_config_value(entry, CONF_AGENT_TOKEN, "")

    def current() -> bool:
        return bool(
            hass.config_entries.async_get_entry(entry.entry_id) is entry and _touch_addresses(entry) == addresses
            and entry_config_value(entry, CONF_STATION_ID, "") == identity
            and entry_config_value(entry, CONF_AGENT_HOST, "") == host
            and entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT) == port
            and entry_config_value(entry, CONF_AGENT_TOKEN, "") == token
            and entry_config_value(entry, CONF_MAINTENANCE_TOKEN, "") == admin
        )

    if install_verified and current():
        try:
            async with asyncio.timeout(90):
                renderer = await ha_dashboard_renderer.async_renderer_addon(
                    hass, host, station_id=identity, assigned_only=True,
                )
                if renderer and renderer.managed_touch and current():
                    if addresses[STILL_URL_KEY].startswith("https://") and not renderer.addresses.get(STILL_URL_KEY, "").startswith("https://"):
                        raise ValueError("renderer no longer supports encrypted media")
                    moved = renderer.addresses != addresses
                    if moved and not (identity and renderer.assigned_station == identity):
                        raise ValueError("renderer assignment does not authorize an address change")
                    agent = C300XAgentApi(aiohttp_client.async_get_clientsession(hass),
                                          build_agent_base_url(host, port), token, admin)
                    await dashboard_pairing.configure_touch(
                        hass, dashboard_pairing.Target(host, identity, renderer, current=current), admin, agent,
                    )
                    if current():
                        if moved:
                            page = {**entry_config_value(entry, CONF_HA_DASHBOARD_PAGE), **renderer.addresses}
                            had_listeners = bool(entry.update_listeners)
                            changed = hass.config_entries.async_update_entry(
                                entry, options={**entry.options, CONF_HA_DASHBOARD_PAGE: page},
                            )
                            async_ensure_entry_reload(hass, entry, changed=changed, had_listeners=had_listeners)
                        clear_touch_repair(hass, entry)
                    return
        except asyncio.CancelledError:
            if current():
                async_create_touch_repair(hass, entry)
            raise
        except Exception as err:
            _LOGGER.debug("Dashboard touch pairing failed: %s", type(err).__name__)
    if current():
        async_create_touch_repair(hass, entry)

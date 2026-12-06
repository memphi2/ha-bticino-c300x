"""A saved change of maintenance key restores the station's configured touch."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.bticino_c300x import (
    config_flow_auth,
    dashboard_pairing,
    ha_dashboard_renderer,
)
from custom_components.bticino_c300x.config_flow_features import (
    current_connection_options,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_TOKEN,
    CONF_HA_DASHBOARD_PAGE,
    CONF_MAINTENANCE_TOKEN,
    CONF_STATION_ID,
)
from tests.test_config_flow_entry_security import bound_flow, entry_hass, submit

STATION = "c300x-001122334455"
ADDRESSES = {"stream_url": "rtsp://192.0.2.10:8564/dash", "still_url": "http://192.0.2.10:8565/still",
             "touch_url": "https://192.0.2.10:8566/touch"}


@pytest.mark.parametrize("route", ["reauth", "options", "finish"])
@pytest.mark.parametrize("case", ["changed", "renderer_offline", "same_admin", "rejected", "view_only"])
def test_verified_key_changes_restore_configured_touch(monkeypatch, route, case):
    entry, hass = entry_hass()
    entry.unique_id = entry.data[CONF_STATION_ID] = STATION
    old, new = "a" * 48, "b" * 48
    # The comparison must use the effective option, not the shadowed data value.
    entry.data[CONF_MAINTENANCE_TOKEN] = new
    entry.options[CONF_MAINTENANCE_TOKEN] = old
    page = {"enabled": True, **ADDRESSES}
    if case == "view_only":
        del page["touch_url"]
    entry.options[CONF_HA_DASHBOARD_PAGE] = page
    hass.config_entries.async_get_entry = lambda eid: entry if eid == entry.entry_id else None
    flow = bound_flow(entry, hass, route)
    desired = old if case == "same_admin" else new
    connection = {**current_connection_options(entry), CONF_AGENT_TOKEN: "updated-api", CONF_MAINTENANCE_TOKEN: desired}
    validation = ({"device_id": STATION}, {} if case != "rejected" else {"base": "invalid_maintenance_auth"})
    monkeypatch.setattr(config_flow_auth, "async_validate_connection", AsyncMock(return_value=validation))
    renderer = ha_dashboard_renderer.RendererAddon("Renderer", "192.0.2.10", ADDRESSES, True, "local_c300x_dashboard")
    discover = AsyncMock(return_value=None if case == "renderer_offline" else renderer)
    monkeypatch.setattr(ha_dashboard_renderer, "async_renderer_addon", discover)
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", Mock())
    create, clear = Mock(), Mock()
    monkeypatch.setattr(ir, "async_create_issue", create)
    monkeypatch.setattr(ir, "async_delete_issue", clear)

    async def verify(owner, target, admin, agent):
        assert owner is hass and target.identity == STATION and target.current()
        assert admin == current_connection_options(entry)[CONF_MAINTENANCE_TOKEN] == new
        assert agent._token == current_connection_options(entry)[CONF_AGENT_TOKEN] == "updated-api"

    pair = AsyncMock(side_effect=verify)
    monkeypatch.setattr(dashboard_pairing, "configure_touch", pair)
    if route == "reauth":
        flow.context["source"] = "reauth"
        result = asyncio.run(flow.async_step_reauth_confirm(connection))
    else:
        result = asyncio.run(submit(flow, route, connection))
    assert bool(result.get("errors")) == (case == "rejected")
    assert current_connection_options(entry)[CONF_MAINTENANCE_TOKEN] == (old if case == "rejected" else desired)

    if case == "changed":
        pair.assert_awaited_once()
        assert clear.call_args.kwargs["issue_id"] == f"dashboard_touch_repair_required_{entry.entry_id}"
    else:
        pair.assert_not_awaited()
        clear.assert_not_called()
    if case == "renderer_offline":
        assert create.call_args.kwargs["issue_id"] == f"dashboard_touch_repair_required_{entry.entry_id}"
    else:
        create.assert_not_called()
    if case not in {"changed", "renderer_offline"}:
        discover.assert_not_awaited()

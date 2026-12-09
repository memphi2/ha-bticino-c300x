"""The smartphone recipient choice belongs to the station's Home Assistant access."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_c100x_setup_defaults import C100X_INFO, C300X_INFO, setup_flow
from test_config_flow_entry_updates import entry_hass, flow_for

from custom_components.bticino_c300x import (
    config_flow_auth,
    runtime_manager,
    smartphone_ring_ha,
)
from custom_components.bticino_c300x.const import (
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_SMARTPHONE_RING_HA,
    CONF_VIDEO_ENABLED,
    SIGNAL_FORWARDING_CHANGED,
)
from custom_components.bticino_c300x.entry_config import entry_config_value
from tests.test_api import _maintenance_api, _QueuedSession


@pytest.mark.parametrize("info", [C100X_INFO, C300X_INFO], ids=["c100x", "c300x"])
@pytest.mark.parametrize(("video", "access", "choice", "expected"), [
    (True, True, None, False), (True, True, True, True),
    (True, False, True, False), (False, True, True, False),
])
def test_new_entry_stores_only_an_authorized_smartphone_choice(monkeypatch, info, video, access, choice, expected):
    flow = setup_flow(monkeypatch, info)
    flow._setup_connection["name"] = "Door"
    monkeypatch.setattr(flow, "_async_validate_setup_identity", AsyncMock(return_value={}))
    monkeypatch.setattr(flow, "async_set_unique_id", AsyncMock())
    monkeypatch.setattr(flow, "_abort_if_unique_id_configured", lambda: None)
    monkeypatch.setattr(flow, "async_create_entry", lambda **values: values)

    async def exercise():
        schema = (await flow.async_step_user_features())["data_schema"]
        keys = [str(key) for key in schema.schema]
        assert keys[keys.index(CONF_CREATE_HOMEASSISTANT_USER) + 1] == CONF_SMARTPHONE_RING_HA
        assert schema({})[CONF_SMARTPHONE_RING_HA] is False
        fields = {CONF_VIDEO_ENABLED: video, CONF_CREATE_HOMEASSISTANT_USER: access}
        if choice is not None:
            fields[CONF_SMARTPHONE_RING_HA] = choice
        await flow.async_step_user_features(fields)
        result = await flow._async_create_setup_entry(flow._setup_feature_data)
        assert result["data"][CONF_SMARTPHONE_RING_HA] is expected

    asyncio.run(exercise())


def _edit_features(monkeypatch, entry, hass, route):
    flow = flow_for(entry, hass, route)
    if route == "options":
        return flow.async_step_features
    monkeypatch.setattr(config_flow_auth, "async_validate_connection",
                        AsyncMock(return_value=({"device_id": "device-a"}, {})))

    async def finish():
        return await flow._async_finish_reconfigure_from_dashboard({}, {})

    monkeypatch.setattr(flow, "async_step_reconfigure_visitor_snapshot", finish)
    monkeypatch.setattr(flow, "async_step_reconfigure_device_activations", finish)
    return flow.async_step_reconfigure_features


@pytest.mark.parametrize("route", ["options", "reconfigure"])
@pytest.mark.parametrize(("old", "video", "access", "choice", "expected"), [
    (False, True, True, True, True), (True, True, True, False, False),
    (True, True, False, True, False), (True, False, True, True, False),
])
def test_feature_edit_saves_effective_choice_and_requests_reload(monkeypatch, route, old, video, access, choice, expected):
    entry, hass = entry_hass()
    entry.data.update({CONF_CREATE_HOMEASSISTANT_USER: True, CONF_SMARTPHONE_RING_HA: not old})
    entry.options[CONF_SMARTPHONE_RING_HA] = old
    step = _edit_features(monkeypatch, entry, hass, route)

    async def exercise():
        form = await step()
        assert form["data_schema"]({})[CONF_SMARTPHONE_RING_HA] is old
        await step({CONF_VIDEO_ENABLED: video, CONF_CREATE_HOMEASSISTANT_USER: access, CONF_SMARTPHONE_RING_HA: choice})
        assert entry_config_value(entry, CONF_SMARTPHONE_RING_HA, None) is expected
        if route == "reconfigure":
            assert CONF_SMARTPHONE_RING_HA not in entry.options
        hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)

    asyncio.run(exercise())


@pytest.mark.parametrize("route", ["options", "reconfigure"])
def test_legacy_entry_does_not_acquire_a_route_choice_on_unrelated_edit(monkeypatch, route):
    entry, hass = entry_hass()
    entry.data[CONF_CREATE_HOMEASSISTANT_USER] = True
    step = _edit_features(monkeypatch, entry, hass, route)
    asyncio.run(step({CONF_VIDEO_ENABLED: True, CONF_AUDIO_FINE_GAIN_DB: 1, CONF_SMARTPHONE_RING_HA: False}))
    assert entry_config_value(entry, CONF_AUDIO_FINE_GAIN_DB, None) == 1
    assert CONF_SMARTPHONE_RING_HA not in entry.data
    assert CONF_SMARTPHONE_RING_HA not in entry.options


@pytest.mark.parametrize("route", ["options", "reconfigure"])
def test_form_without_access_hides_the_switch(monkeypatch, route):
    entry, hass = entry_hass()
    entry.data[CONF_CREATE_HOMEASSISTANT_USER] = False
    step = _edit_features(monkeypatch, entry, hass, route)
    assert CONF_SMARTPHONE_RING_HA not in asyncio.run(step())["data_schema"].schema


@pytest.mark.parametrize("route", ["options", "reconfigure"])
def test_reported_unsupported_blocks_a_new_choice_but_allows_removal(monkeypatch, route):
    entry, hass = entry_hass()
    entry.data[CONF_CREATE_HOMEASSISTANT_USER] = True
    entry.runtime_data = SimpleNamespace(device_user_status={"available": True, "smartphone_ring_ha_supported": False})
    step = _edit_features(monkeypatch, entry, hass, route)
    assert CONF_SMARTPHONE_RING_HA not in asyncio.run(step())["data_schema"].schema
    rejected = asyncio.run(step({CONF_VIDEO_ENABLED: True, CONF_SMARTPHONE_RING_HA: True}))
    assert rejected["errors"] == {"base": "smartphone_ring_ha_unsupported"}
    hass.config_entries.async_schedule_reload.assert_not_called()
    entry.options[CONF_SMARTPHONE_RING_HA] = True
    step = _edit_features(monkeypatch, entry, hass, route)
    assert asyncio.run(step())["data_schema"]({})[CONF_SMARTPHONE_RING_HA] is True
    asyncio.run(step({CONF_VIDEO_ENABLED: True, CONF_SMARTPHONE_RING_HA: False}))
    assert entry_config_value(entry, CONF_SMARTPHONE_RING_HA, None) is False


def test_disabling_access_while_a_media_form_is_open_cannot_enable_ringing(monkeypatch):
    entry, hass = entry_hass()
    entry.data.update({CONF_CREATE_HOMEASSISTANT_USER: True, CONF_SMARTPHONE_RING_HA: False})
    step = _edit_features(monkeypatch, entry, hass, "options")
    asyncio.run(step())
    entry.options[CONF_CREATE_HOMEASSISTANT_USER] = False
    asyncio.run(step({CONF_VIDEO_ENABLED: True, CONF_CREATE_HOMEASSISTANT_USER: True, CONF_SMARTPHONE_RING_HA: True}))
    assert entry_config_value(entry, CONF_CREATE_HOMEASSISTANT_USER, None) is False
    assert entry_config_value(entry, CONF_SMARTPHONE_RING_HA, None) is False


def test_saving_the_option_adds_and_removes_the_recipient_on_reload(monkeypatch):
    entry, hass = entry_hass()
    dispatch = Mock()
    monkeypatch.setattr(smartphone_ring_ha, "async_dispatcher_send", dispatch)
    hass.config = SimpleNamespace(location_name="HA")
    entry.data[CONF_CREATE_HOMEASSISTANT_USER] = True
    status = {
        "ok": True, "supported": True, "smartphone_ring_ha_supported": True,
        "homeassistant_user_present": True, "media_identity_available": True,
        "routes_consistent": True, "device_routing_applied": True,
    }
    session = _QueuedSession([(200, json.dumps({**status, CONF_SMARTPHONE_RING_HA: actual}))
                              for actual in (False, True, True, False)])
    entry.runtime_data = SimpleNamespace(api=_maintenance_api(session), capabilities={"device_user": True})

    async def exercise():
        for choice in (True, False):
            step = flow_for(entry, hass, "options").async_step_features
            result = await step({CONF_VIDEO_ENABLED: True, CONF_CREATE_HOMEASSISTANT_USER: True, CONF_SMARTPHONE_RING_HA: choice})
            assert result["type"] == "menu"
            hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)
            hass.config_entries.async_schedule_reload.reset_mock()
            await runtime_manager._async_sync_device_user(hass, entry)
            assert entry.runtime_data.device_user_status[CONF_SMARTPHONE_RING_HA] is choice
            dispatch.assert_called_with(hass, SIGNAL_FORWARDING_CHANGED, entry.entry_id)
            dispatch.reset_mock()

    asyncio.run(exercise())
    assert [r["args"][0] for r in session.requests] == ["GET", "POST", "GET", "POST"]
    assert [r["kwargs"]["json"][CONF_SMARTPHONE_RING_HA] for r in session.requests if r["args"][0] == "POST"] == [True, False]

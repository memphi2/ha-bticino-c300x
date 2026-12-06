"""Call-bound intercom hangup over HA: one displayed id and one existing control grant."""

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import loader
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components.button.const import DATA_COMPONENT
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_component import EntityComponent
from homeassistant.helpers.entity_platform import EntityPlatform

import custom_components
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiError,
    C300XCallNotCurrentError,
)
from custom_components.bticino_c300x.const import CONF_STATION_ID, DOMAIN
from custom_components.bticino_c300x.event_payload import intercom_call_event
from custom_components.bticino_c300x.intercom_hangup_button import (
    C300XIntercomHangupButton,
)
from tests.test_api import _QueuedSession
from tests.test_identity_migration_registries import NEW, OLD, _entry, _hass

FIRST, SECOND = "abcd1234-1", "abcd1234-2"


def test_only_the_event_producers_valid_intercom_id_reaches_the_card():
    event = {"direction": "outgoing", "phase": "answered", "peer": "18", "call_seq": 1}
    for ident in (FIRST, SECOND, None, False, 2, {"id": FIRST}, "abcd1234-01", "abcd1234-0", "abcd1234-4294967296"):
        _, attrs = intercom_call_event({"call_id": SECOND, "data": {**event, "intercom_call_id": ident}})
        assert attrs.get("intercom_call_id") == (FIRST if ident == FIRST else None)
    _, attrs = intercom_call_event({"data": {**event, "call_seq": 2, "intercom_call_id": SECOND}})
    assert attrs["intercom_call_id"] == SECOND


def test_api_never_retries_with_the_station_action():
    session = _QueuedSession([(409, '{"ok":false,"error":"call_not_current"}'), (200, '{"ok":true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "token")
    with pytest.raises(C300XCallNotCurrentError):
        asyncio.run(api.async_intercom_hangup_call(FIRST))
    for invalid in ("", "18", None, "abcd1234-0", "abcd1234-1/actions/hangup"):
        with pytest.raises(C300XAgentApiError):
            asyncio.run(api.async_intercom_hangup_call(invalid))
    assert asyncio.run(api.async_intercom_hangup_call(SECOND)) == {"ok": True}
    assert [r["args"] for r in session.requests] == [
        ("POST", f"http://agent.local:8080/api/v1/intercom/calls/{ident}/actions/hangup") for ident in (FIRST, SECOND)
    ]


def test_ws_checks_the_exact_loaded_button_entry_capability_and_control_permission(tmp_path):
    from custom_components.bticino_c300x.intercom_hangup_ws import hangup_instance

    async def run():
        hass = await _hass(tmp_path)
        try:
            log = logging.getLogger(__name__)
            integration = await hass.async_add_executor_job(loader.Integration.resolve_from_root, hass, custom_components, DOMAIN)
            hass.data[loader.DATA_INTEGRATIONS][DOMAIN] = integration
            hass.data[DATA_COMPONENT] = component = EntityComponent(log, "button", hass)

            async def add(station):
                entry = _entry(hass, {CONF_STATION_ID: station}, 2)
                entry._async_set_state(hass, ConfigEntryState.LOADED, None)
                entry.runtime_data = SimpleNamespace(api=AsyncMock(), capabilities={"intercom_calls": {
                    "supported": True, "hangup": True, "hangup_instance": True,
                }})
                platform = EntityPlatform(hass=hass, logger=log, domain="button", platform_name=DOMAIN,
                                          platform=None, scan_interval=timedelta(seconds=30), entity_namespace=None)
                platform.config_entry = entry
                button = C300XIntercomHangupButton(entry)
                await platform.async_add_entities([button])
                assert component.get_entity(button.entity_id) is button
                return entry, button

            entry, button = await add(OLD)
            other, sibling = await add(NEW)
            api = entry.runtime_data.api
            msg = {"id": 3, "entity_id": button.entity_id, "entry_id": entry.entry_id, "intercom_call_id": FIRST}
            connection = Mock()
            check = connection.user.permissions.check_entity
            check.side_effect = lambda entity, policy: (entity, policy) == (button.entity_id, POLICY_CONTROL)
            await hangup_instance(hass, connection, msg)
            api.async_intercom_hangup_call.assert_awaited_once_with(FIRST)
            connection.send_result.assert_called_once_with(3)

            async def deny(code, **changes):
                connection.send_error.reset_mock()
                await hangup_instance(hass, connection, {**msg, **changes})
                assert connection.send_error.call_args.args[:2] == (3, code)
                assert api.async_intercom_hangup_call.await_count == 1
                other.runtime_data.api.async_intercom_hangup_call.assert_not_awaited()

            await deny("unauthorized", entity_id=sibling.entity_id, entry_id=other.entry_id)
            await deny("not_found", entry_id=other.entry_id)
            await deny("invalid_format", intercom_call_id=True)
            flags = entry.runtime_data.capabilities["intercom_calls"]
            for value in (False, None, "true", 1):
                flags["hangup_instance"] = value
                await deny("not_found")
            flags["hangup_instance"] = True
            registry = er.async_get(hass)
            registry.async_update_entity(button.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
            await deny("not_found")
            api.async_intercom_hangup.assert_not_awaited()
            other.runtime_data.api.async_intercom_hangup.assert_not_awaited()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())

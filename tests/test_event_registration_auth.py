"""Registration auth, transition-only logs and teardown regressions."""

import asyncio
import logging
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_events import (
    _active_scheduled_delays,
    _drain_hass_tasks,
    _FakeApi,
    _FakeEntry,
    _FakeHass,
    event_ha_boundary,  # noqa: F401
)

from custom_components.bticino_c300x import events
from custom_components.bticino_c300x.api_errors import C300XAgentApiAuthError
from custom_components.bticino_c300x.data import (
    C300XConnectionState,
    C300XRuntimeResources,
)


def registration(api, state=None):
    hass, entry = _FakeHass(), _FakeEntry()
    entry.async_start_reauth = Mock()
    state = state or C300XConnectionState()
    entry.runtime_data = SimpleNamespace(
        api=api, capabilities={}, connection_state=state,
        resources=C300XRuntimeResources(),
    )
    return events._AgentEventRegistration(hass, entry, api, {}, state, None)


@pytest.mark.parametrize("maintenance", [False, True])
def test_rejected_registration_requests_reauth_without_retry(maintenance, caplog):
    api = _FakeApi([], subscriptions=C300XAgentApiAuthError(maintenance=maintenance))
    api.async_validate_maintenance_auth = AsyncMock(side_effect=C300XAgentApiAuthError(maintenance=True))
    worker = registration(api)
    asyncio.run(worker._register())
    assert api.list_calls == 1
    worker._entry.async_start_reauth.assert_called_once_with(worker._hass)
    assert worker._connection_state.authentication_failed
    assert not worker._connection_state.available
    assert _active_scheduled_delays() == []
    asyncio.run(worker._register())
    assert api.list_calls == 1
    assert "event-token" not in caplog.text


def test_disabled_maintenance_does_not_start_reauth():
    api = _FakeApi([], subscriptions=C300XAgentApiAuthError(maintenance=True))
    api.async_validate_maintenance_auth = AsyncMock(return_value={"maintenance_enabled": False})
    worker = registration(api)
    asyncio.run(worker._register())
    worker._entry.async_start_reauth.assert_not_called()
    assert not worker._connection_state.authentication_failed
    assert "not permitted" in worker._connection_state.event_subscription_last_error
    assert 30 in _active_scheduled_delays()
    worker.unregister()


def test_warning_and_recovery_once_per_outage_even_across_rediscovery(caplog):
    caplog.set_level(logging.INFO, logger=events.__name__)
    api = _FakeApi([{"subscription": {"id": "sub"}}] * 3, subscriptions=RuntimeError("offline"))
    worker = registration(api)

    async def exercise():
        await worker._register()
        worker._connection_state.mark_connected()  # Inbound webhook is not registration recovery.
        await worker._register()
        worker._entry.runtime_data.resources.unregister_event_registration = worker.unregister
        assert events.async_request_agent_event_registration(worker._hass, worker._entry)
        await _drain_hass_tasks(worker._hass)
        replacement_cancel = worker._entry.runtime_data.resources.unregister_event_registration
        replacement = replacement_cancel.__self__
        api.subscriptions = []
        await replacement._register()
        await replacement._register()
        api.subscriptions = RuntimeError("another outage")
        await replacement._register()
        api.subscriptions = []
        await replacement._register()
        replacement_cancel()

    asyncio.run(exercise())
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    recoveries = [r for r in caplog.records if r.getMessage() == "C300X event registration recovered"]
    assert len(warnings) == 2
    assert len(recoveries) == 2
    assert _active_scheduled_delays() == []


def test_initial_success_and_optional_diagnostics_failure_are_not_transitions(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=events.__name__)
    monkeypatch.setattr(events, "async_refresh_agent_diagnostics", AsyncMock(side_effect=RuntimeError("optional")))
    worker = registration(_FakeApi([{"subscription": {"id": "sub"}}]))
    asyncio.run(worker._register())
    assert worker._connection_state.available
    assert worker._connection_state.event_subscription_last_error is None
    assert not caplog.records
    worker.unregister()


@pytest.mark.parametrize("result", ["auth", "offline", "success"])
def test_unload_during_registration_has_no_late_state_logs_or_reauth(result, caplog):
    async def exercise():
        started = asyncio.Event()

        class Api(_FakeApi):
            async def async_list_event_subscriptions(self):
                started.set()
                with suppress(asyncio.CancelledError):
                    await asyncio.Future()
                if result == "auth":
                    raise C300XAgentApiAuthError()
                if result == "offline":
                    raise RuntimeError("offline")
                return {"subscriptions": []}

        worker = registration(Api([]))
        worker.start()
        await started.wait()
        worker.unregister()
        await _drain_hass_tasks(worker._hass)
        worker._entry.async_start_reauth.assert_not_called()
        assert worker._connection_state.event_subscription_last_error is None
        assert worker._api.subscription_calls == []
        assert _active_scheduled_delays() == []
        assert not caplog.records

    asyncio.run(exercise())


def test_no_events_cleanup_does_not_delete_after_unload(monkeypatch):
    monkeypatch.setattr(events, "_active_events_for_capabilities", lambda *_: [])

    async def exercise():
        started = asyncio.Event()

        class Api(_FakeApi):
            async def async_list_event_subscriptions(self):
                started.set()
                with suppress(asyncio.CancelledError):
                    await asyncio.Future()
                return {"subscriptions": [{
                    "id": "old", "callback_url": "http://localhost:8123/webhook/event-hook",
                }]}

        worker = registration(Api([]))
        worker.start()
        await started.wait()
        worker.unregister()
        await _drain_hass_tasks(worker._hass)
        assert worker._api.delete_calls == []

    asyncio.run(exercise())


def test_a_registration_pass_does_not_announce_unchanged_diagnostics(monkeypatch):
    # Its connection signal has just rendered the entities and synced the Repairs.
    refresh = AsyncMock()
    monkeypatch.setattr(events, "async_refresh_agent_diagnostics", refresh)
    worker = registration(_FakeApi([{"subscription": {"id": "sub"}}]))
    asyncio.run(worker._register())
    refresh.assert_awaited_once_with(worker._hass, worker._entry, announce_unchanged=False)
    worker.unregister()


def test_every_registration_pass_reads_units_and_calls_again(monkeypatch):
    # The agent does not resend a lost callback; a pass (setup, reconnect,
    # renewal) replaces the call mirror with the agent's list.
    from custom_components.bticino_c300x import call_sync

    resync = AsyncMock()
    monkeypatch.setattr(call_sync, "async_resync", resync)
    worker = registration(_FakeApi([{"subscription": {"id": "sub"}}] * 2))
    asyncio.run(worker._register())
    asyncio.run(worker._register())
    assert resync.await_count == 2
    worker.unregister()


@pytest.mark.parametrize("key_rejected", [True, False])
def test_missing_local_address_keeps_a_rejected_maintenance_key(monkeypatch, key_rejected):
    """The no-local-address path marks the station connected only after the same key check."""

    from homeassistant.components import webhook
    from homeassistant.helpers.network import NoURLAvailableError

    from custom_components.bticino_c300x.runtime_auth import async_request_reauth

    def generate(*_args, **_kwargs):
        raise NoURLAvailableError

    monkeypatch.setattr(webhook, "async_generate_url", generate)
    api = _FakeApi([], subscriptions=[])
    api.async_validate_maintenance_auth = AsyncMock(
        side_effect=C300XAgentApiAuthError(maintenance=True) if key_rejected else None,
        return_value={"maintenance_enabled": True},
    )
    worker = registration(api)
    worker._hass.config = SimpleNamespace(
        external_url=None, api=SimpleNamespace(use_ssl=True, port=8123)
    )
    state = worker._connection_state
    async_request_reauth(
        worker._hass, worker._entry, state, C300XAgentApiAuthError(maintenance=True)
    )
    worker._entry.async_start_reauth.reset_mock()

    asyncio.run(worker._register())

    if key_rejected:
        assert state.authentication_failed is True
        assert state.available is False
        assert api.list_calls == 0
        worker._entry.async_start_reauth.assert_called_once_with(worker._hass)
        assert _active_scheduled_delays() == []
    else:
        assert state.authentication_failed is False
        assert state.available is True
        assert state.event_subscription_no_local_address is True
        worker.unregister()
    api.async_validate_maintenance_auth.assert_awaited()


def test_offline_station_without_a_local_address_shows_no_callback_url_issue(monkeypatch):
    """A fresh start on an https-only HA while the station is offline.

    The offline station takes the normal path (reconnecting, then unavailable
    after the grace). All repair syncs run: against the same outage with an
    http address, the address issue replaces the callback URL issue.
    """

    import test_repair_issues as repairs_test
    from homeassistant.components import webhook
    from homeassistant.helpers.network import NoURLAvailableError
    from test_events import fake_scheduler

    from custom_components.bticino_c300x import repair_issues
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
    from custom_components.bticino_c300x.const import CONF_VIDEO_ENABLED

    monkeypatch.setattr(repair_issues.ir, "async_create_issue", repairs_test._create_issue)
    monkeypatch.setattr(repair_issues.ir, "async_delete_issue", repairs_test._delete_issue)
    monkeypatch.setattr(repair_issues.er, "async_get", repairs_test._async_get_entity_registry)

    def outage(no_local_address):
        def generate(_hass, key, **_kwargs):
            if no_local_address:
                raise NoURLAvailableError
            return f"http://198.51.100.5:8123/api/webhook/{key}"

        monkeypatch.setattr(webhook, "async_generate_url", generate)
        fake_scheduler.reset()
        api = _FakeApi([], subscriptions=C300XAgentApiConnectionError("Server disconnected"))
        worker = registration(api)
        worker._hass.config = SimpleNamespace(
            external_url=None, api=SimpleNamespace(use_ssl=no_local_address, port=8123)
        )
        state = worker._connection_state
        entry = repairs_test.FakeEntry(
            data={CONF_VIDEO_ENABLED: True},
            runtime_data=repairs_test.FakeRuntimeData(
                connection_state=state,
                capabilities={"doorbell_video": {"supported": True}},
            ),
        )

        def created():
            repairs_test.CREATED_ISSUES.clear()
            repair_issues.async_sync_entry_repair_issues(repairs_test.FakeHass(), entry)
            return {
                issue_type
                for issue_type in repair_issues.ALL_REPAIR_ISSUES
                if repair_issues.repair_issue_id(issue_type, entry.entry_id)
                in repairs_test.CREATED_ISSUES
            }

        asyncio.run(worker._register())
        # The normal failure path: reconnecting, with the unavailable grace running.
        assert api.list_calls == 1
        assert state.connection_state == "reconnecting"
        assert state.expire_unavailable is not None
        during_grace = created()
        state.mark_unavailable()
        after_grace = created()
        worker.unregister()
        return during_grace, after_grace

    plain = outage(False)
    for issues, offline in zip(outage(True), plain, strict=True):
        assert issues == (
            offline - {repair_issues.UNSUPPORTED_CALLBACK_URL_ISSUE}
        ) | {repair_issues.CALLBACK_ADDRESS_UNAVAILABLE_ISSUE}
        assert repair_issues.UNSUPPORTED_CALLBACK_URL_ISSUE not in issues

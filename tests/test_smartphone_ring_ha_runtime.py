"""Reconcile the optional Smartphone ring route against what the station reports."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.bticino_c300x import (
    maintenance_policy,
    repair_issues,
    repairs,
    runtime_device_user,
    station_maintenance,
)
from custom_components.bticino_c300x.api_errors import C300XAgentApiError
from custom_components.bticino_c300x.const import SIGNAL_FORWARDING_CHANGED
from custom_components.bticino_c300x.media_readiness import media_readiness
from custom_components.bticino_c300x.repair_flows_device_user import (
    DeviceUserRepairFlow,
)
from custom_components.bticino_c300x.station_maintenance import async_restore_routing
from tests.test_api import _maintenance_api, _QueuedSession

RING = "smartphone_ring_ha"
SUPPORT = "smartphone_ring_ha_supported"


def _status(actual, **extra):
    return {
        "ok": True, "supported": True, "homeassistant_user_present": True,
        "media_identity_available": True, "routes_consistent": True, "device_routing_applied": True,
        RING: actual, SUPPORT: True, **extra,
    }


def _fixture(preference, responses, *, media=True, user=True, mode="enabled"):
    session = _QueuedSession([(200, json.dumps(status)) for status in responses])
    entry = SimpleNamespace(
        entry_id="test", title="Station", unique_id="c300x-001122334455",
        data={"station_id": "c300x-001122334455"},
        options={"video_enabled": media, "create_homeassistant_user": user,
                 **({RING: preference} if preference is not None else {})},
        runtime_data=SimpleNamespace(
            api=_maintenance_api(session), device_user_status={}, agent_info={},
            capabilities={"doorbell_video": True, "doorbell_call": True, "device_user": True,
                          "maintenance": {"supported": True, "device_user_ensure": True}},
            connection_state=SimpleNamespace(available=True),
            event_state=SimpleNamespace(smartphone_forwarding_mode=mode),
        ),
    )
    hass = SimpleNamespace(
        config=SimpleNamespace(location_name="HA"), data={}, verify_event_loop_thread=Mock(),
        config_entries=SimpleNamespace(async_update_entry=Mock(), async_get_entry=lambda _: entry),
    )
    return hass, entry, session


def test_pending_routing_reconnect_rechecks_without_writing(monkeypatch):
    hass, entry, session = _fixture(True, [
        _status(True, device_routing_current=False),
        _status(True, device_routing_current=True),
    ])
    sync = Mock()
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", sync)
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    readiness = media_readiness(entry)
    assert "station_reboot_required" in readiness["warnings"]
    assert readiness["recommended_action"] == "reboot_station"
    assert readiness["media_user_ok"] is False
    for _ in range(2):
        asyncio.run(runtime_device_user._async_refresh_pending_routing(hass, entry, entry.runtime_data.api))
    assert [r["args"][0] for r in session.requests] == ["GET", "GET"]
    assert "station_reboot_required" not in media_readiness(entry)["warnings"]
    sync.assert_called_once_with(hass, entry)


@pytest.mark.parametrize("settled", [True, False])
def test_pending_routing_is_asked_again_until_the_station_services_run(monkeypatch, settled):
    pending = _status(True, device_routing_current=False)
    starting = _status(True, device_routing_current=None)
    running = _status(True, device_routing_current=settled)
    hass, entry, session = _fixture(True, [pending, starting, starting, running])
    tasks, waits, real_sleep = [], [], asyncio.sleep
    entry.async_create_background_task = lambda _hass, coro, _name: tasks.append(asyncio.ensure_future(coro))
    sync = Mock()
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", sync)

    async def sleep(seconds):
        waits.append(seconds)
        assert "station_reboot_required" in media_readiness(entry)["warnings"]
        await real_sleep(0)

    async def reconnect():
        await runtime_device_user.async_sync_device_user(hass, entry)
        monkeypatch.setattr(runtime_device_user.asyncio, "sleep", sleep)
        runtime_device_user.schedule_pending_routing_refresh(hass, entry, entry.runtime_data.api)
        await asyncio.gather(*tasks)

    asyncio.run(reconnect())
    assert waits == [10, 20]
    assert [r["args"][0] for r in session.requests] == ["GET"] * 4
    assert ("station_reboot_required" in media_readiness(entry)["warnings"]) is not settled
    sync.assert_called_once_with(hass, entry)


def test_pending_routing_recheck_ends_and_yields_to_a_newer_status(monkeypatch):
    pending = _status(True, device_routing_current=False)
    starting = _status(True, device_routing_current=None)
    limit = len(runtime_device_user._PENDING_ROUTING_RETRY_SECONDS)
    for newer in (False, True):
        hass, entry, session = _fixture(True, [starting] * (limit + 1))
        entry.runtime_data.device_user_status = pending

        async def sleep(_seconds, entry=entry, newer=newer):
            if newer:
                entry.runtime_data.device_user_status = _status(True)

        monkeypatch.setattr(runtime_device_user.asyncio, "sleep", sleep)
        asyncio.run(runtime_device_user._async_refresh_pending_routing(hass, entry, entry.runtime_data.api))
        assert len(session.requests) == (2 if newer else limit + 1)
        assert (entry.runtime_data.device_user_status is pending) is not newer


def _writes(session):
    return [r["kwargs"]["json"] for r in session.requests if r["args"][0] == "POST"]


@pytest.mark.parametrize("desired", [True, False])
def test_wire_acknowledgement_is_literal_and_matches_the_request(desired):
    for reply in (_status(not desired), _status(int(desired)), _status(desired, **{SUPPORT: 1}),
                  _status(desired, status_available=False), {"ok": True}):
        _, entry, session = _fixture(desired, [reply])
        with pytest.raises(C300XAgentApiError):
            asyncio.run(entry.runtime_data.api.async_ensure_homeassistant_user(smartphone_ring_ha=desired))
        assert _writes(session) == [{"confirm": "ensure_homeassistant_user", RING: desired}]


@pytest.mark.parametrize("desired", [True, False])
def test_healthy_user_changed_once_then_reload_reads_only(desired):
    hass, entry, session = _fixture(desired, [_status(not desired), _status(desired), _status(desired)])
    for _ in range(2):
        asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    assert [r["args"][0] for r in session.requests] == ["GET", "POST", "GET"]
    assert _writes(session)[0][RING] is desired
    assert entry.runtime_data.device_user_status[RING] is desired


@pytest.mark.parametrize(("actual", "media", "user", "present", "posts"), [
    (True, False, False, True, 1), (True, True, False, True, 1),
    (False, False, False, False, 0), (True, False, False, False, 0),
])
def test_disabling_media_or_access_removes_only_an_existing_user_route(actual, media, user, present, posts):
    hass, entry, session = _fixture(False, [_status(actual, homeassistant_user_present=present), _status(False)],
                                    media=media, user=user)
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    assert [r["args"][0] for r in session.requests] == ["GET"] + ["POST"] * posts
    if posts:
        assert _writes(session)[0][RING] is False


def test_existing_entry_without_preference_preserves_route_during_user_repair():
    hass, entry, session = _fixture(None, [_status(True, routes_consistent=False), _status(True)])
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    assert len(_writes(session)) == 1
    assert RING not in _writes(session)[0]


@pytest.mark.parametrize(("mode", "actual", "support", "receives"), [
    ("homeassistant", False, False, True), ("enabled", True, True, True),
    ("enabled", False, True, False), ("enabled", True, False, False),
    ("blocked", True, True, False), ("unprovisioned", True, True, False),
    ("unknown", True, True, False),
])
def test_forwarding_readiness_uses_actual_route_not_saved_choice(mode, actual, support, receives):
    _, entry, _ = _fixture(not actual, [], mode=mode)
    entry.runtime_data.device_user_status = _status(actual, **{SUPPORT: support})
    readiness = media_readiness(entry)
    assert readiness["forwarding_homeassistant"] is receives
    if mode == "enabled":
        assert ("forwarding_homeassistant" in readiness["warnings"]) is not receives


@pytest.mark.parametrize(("desired", "media", "first", "response", "posts"), [
    (True, True, _status(False), _status(False), 1),
    (False, False, _status(True), _status(True), 1),
    (True, True, _status(False, **{SUPPORT: False}), None, 0),
])
def test_unapplied_choice_stays_visible_as_repair(monkeypatch, desired, media, first, response, posts):
    hass, entry, session = _fixture(desired, [first] + ([response] if response is not None else []),
                                    media=media, user=media)
    create = Mock()
    monkeypatch.setattr(repair_issues.ir, "async_create_issue", create)
    monkeypatch.setattr(repair_issues.ir, "async_delete_issue", Mock())
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    repair_issues._sync_device_user_issue(hass, entry)
    assert len(_writes(session)) == posts
    assert create.call_args.kwargs["issue_id"] == repair_issues.repair_issue_id(
        repair_issues.DEVICE_USER_REQUIRED_ISSUE, entry.entry_id,
    )
    assert create.call_args.kwargs["translation_placeholders"]["reason"] == "smartphone_ring_ha_mismatch"


@pytest.mark.parametrize("desired", [True, False])
@pytest.mark.parametrize("applied", [True, False])
def test_device_user_repair_checks_the_requested_boolean(monkeypatch, desired, applied):
    observed = desired if applied else not desired
    hass, entry, session = _fixture(desired, [_status(not desired), _status(observed)])
    flow = DeviceUserRepairFlow(hass, entry.entry_id)
    flow.async_show_form = lambda **kwargs: {"type": "form", **kwargs}
    flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
    deleted = Mock()
    monkeypatch.setattr(repair_issues.ir, "async_delete_issue", deleted)
    result = asyncio.run(flow.async_step_confirm({}))
    assert _writes(session)[0][RING] is desired
    assert entry.runtime_data.device_user_status[RING] is observed
    if applied:
        assert result["type"] == "create_entry"
        deleted.assert_called_once()
    else:
        assert result["errors"] == {"base": "smartphone_ring_ha_mismatch"}
        deleted.assert_not_called()


@pytest.fixture
def media_admin(monkeypatch):
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", Mock())
    monkeypatch.setattr(station_maintenance, "async_refresh_agent_diagnostics", AsyncMock())
    return async_restore_routing


@pytest.mark.parametrize("route", [None, False, True])
@pytest.mark.parametrize("in_data", [False, True])
def test_media_maintenance_survives_reload(media_admin, route, in_data):
    restored = _status(False, device_routing_applied=False)
    hass, entry, session = _fixture(route, [restored, restored, _status(bool(route))])
    if in_data:
        entry.data.update(entry.options)
        entry.options.clear()
    entry.options["other_setting"] = "untouched"
    entry.data["homeassistant_media_user_bootstrapped"] = True
    hass.config_entries.async_update_entry.side_effect = lambda target, *, options: setattr(target, "options", options)

    asyncio.run(media_admin(hass, entry, _status(bool(route))))
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    assert _writes(session) == [{"confirm": "restore_ha_user_setup"}]
    assert entry.options["create_homeassistant_user"] is False
    assert entry.options.get(RING, entry.data.get(RING)) is (None if route is None else False)
    assert entry.options["other_setting"] == "untouched"


def test_unconfirmed_media_restore_keeps_saved_choice(media_admin):
    hass, entry, _ = _fixture(None, [_status(False, device_routing_applied=True)])
    with pytest.raises(C300XAgentApiError, match="did not confirm"):
        asyncio.run(media_admin(hass, entry, {}))
    hass.config_entries.async_update_entry.assert_not_called()


def test_general_media_repair_carries_the_route_and_never_switches_forwarding_mode(monkeypatch):
    hass, entry, session = _fixture(True, [_status(False), _status(True),
                                           {"ok": True, "checks": {}}, _status(True)])
    entry.runtime_data.self_test_status = {"checks": {"homeassistant_user": {"ok": False}}}
    monkeypatch.setattr(repairs, "async_dispatcher_send", Mock())
    assert asyncio.run(repairs._async_repair_media_setup(hass, entry)) == ["homeassistant_user"]
    assert len(_writes(session)) == 1 and _writes(session)[0][RING] is True
    assert entry.runtime_data.event_state.smartphone_forwarding_mode == "enabled"


@pytest.mark.parametrize("reply", [_status(True), {"ok": True}])
def test_restoring_media_user_cannot_silently_leave_its_route(media_admin, reply):
    hass, entry, session = _fixture(True, [reply])
    with pytest.raises(C300XAgentApiError):
        asyncio.run(media_admin(hass, entry, _status(True)))
    hass.config_entries.async_update_entry.assert_not_called()
    assert len(_writes(session)) == 1
    assert _writes(session)[0]["confirm"] == "restore_ha_user_setup"


def test_cleanup_repair_does_not_create_a_user_after_the_route_has_disappeared(monkeypatch):
    hass, entry, session = _fixture(False, [_status(False, homeassistant_user_present=False)],
                                    media=False, user=False)
    entry.runtime_data.device_user_status = _status(True)
    flow = DeviceUserRepairFlow(hass, entry.entry_id)
    flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
    monkeypatch.setattr(repair_issues.ir, "async_delete_issue", Mock())
    assert asyncio.run(flow.async_step_confirm({}))["type"] == "create_entry"
    assert [r["args"][0] for r in session.requests] == ["GET"]


def test_foreign_route_stays_visible_when_cleanup_was_requested_with_video_off(monkeypatch):
    hass, entry, session = _fixture(False, [{"ok": False, "status_available": False}], media=False, user=False)
    entry.runtime_data.self_test_status = {"checks": {"homeassistant_user": {"ok": False, "reason": "foreign_active_route"}}}
    create = Mock()
    monkeypatch.setattr(repair_issues.ir, "async_create_issue", create)
    monkeypatch.setattr(repair_issues.ir, "async_delete_issue", Mock())
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    repair_issues._sync_unsupported_active_route_issue(hass, entry)
    assert _writes(session) == []
    assert create.call_args.kwargs["issue_id"] == repair_issues.repair_issue_id(
        repair_issues.FOREIGN_ACTIVE_ROUTE_ISSUE, entry.entry_id,
    )


def test_repair_updates_subscribed_readiness_without_a_forwarding_mode_event(monkeypatch, tmp_path):
    async def run():
        registry, entry, _ = _fixture(True, [_status(False), _status(True)])
        hass = HomeAssistant(str(tmp_path))
        hass.config_entries = registry.config_entries
        entry.runtime_data.device_user_status = _status(False)
        states = []

        @callback
        def changed(entry_id):
            assert entry_id == entry.entry_id
            states.append(media_readiness(entry)["forwarding_homeassistant"])

        cancel = async_dispatcher_connect(hass, SIGNAL_FORWARDING_CHANGED, changed)
        try:
            flow = DeviceUserRepairFlow(hass, entry.entry_id)
            flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}
            monkeypatch.setattr(repair_issues.ir, "async_delete_issue", Mock())
            assert (await flow.async_step_confirm({}))["type"] == "create_entry"
            await hass.async_block_till_done()
            assert states == [True]
        finally:
            cancel()

    asyncio.run(run())


def test_the_form_reads_an_entry_without_the_access_choice_as_the_runtime_does():
    """Missing means not managed: the form must not offer a True that the runtime ignores."""

    from custom_components.bticino_c300x.config_flow_features import (
        current_feature_options,
        options_features_schema,
        smartphone_ring_default,
    )
    from custom_components.bticino_c300x.smartphone_ring_ha import manages_media_user

    _, entry, _ = _fixture(True, [])
    del entry.options["create_homeassistant_user"]
    assert manages_media_user(entry) is False
    assert current_feature_options(entry)["create_homeassistant_user"] is False
    assert smartphone_ring_default(entry) is False
    schema = options_features_schema(entry, fields=("video_enabled",))
    assert [key.default() for key in schema.schema] == [False]
    entry.options["create_homeassistant_user"] = True
    assert manages_media_user(entry) is True
    assert current_feature_options(entry)["create_homeassistant_user"] is True
    assert smartphone_ring_default(entry) is True


def test_disabled_media_checks_previous_routing_without_provisioning():
    from custom_components.bticino_c300x.const import (
        CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED,
    )

    hass, entry, session = _fixture(None, [_status(False, device_routing_applied=True)], media=False, user=False)
    entry.data[CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED] = True
    entry.runtime_data.capabilities["maintenance"]["device_user_status"] = True
    asyncio.run(runtime_device_user.async_sync_device_user(hass, entry))
    assert [r["args"][0] for r in session.requests] == ["GET"]
    assert maintenance_policy.pending_repair(entry, "restore_routing", entry.runtime_data.device_user_status)

"""Exercise the admin option steps against the local station fixtures."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.bticino_c300x import repair_issues, station_maintenance
from custom_components.bticino_c300x.api_errors import (
    C300XAgentApiError,
    C300XUnsupportedActiveRouteError,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_TOKEN,
    CONF_MAINTENANCE_TOKEN,
)
from tests.test_config_flow_helpers import _options_flow
from tests.test_switch import _ALL_CAPABILITIES, _FakeEntry

ACTIONS = (
    "maintenance_ssh", "maintenance_no_auth", "maintenance_mdns_discovery",
    "firewall", "remove_agent",
)


PARENTS = {"network": ACTIONS[2:4], "station_access": ACTIONS[:2], "system_maintenance": ACTIONS[4:]}


def parent(name):
    return next(group for group, items in PARENTS.items() if name in items)


@pytest.fixture
def admin(monkeypatch):
    entry = _FakeEntry(options={"video_enabled": True, CONF_AGENT_TOKEN: "access", CONF_MAINTENANCE_TOKEN: "admin"})
    runtime = entry.runtime_data
    runtime.capabilities = deepcopy(_ALL_CAPABILITIES)
    runtime.capabilities["maintenance"].update(
        agent_remove=True, ssh_status=True, ssh_stop=True, device_user_status=True, device_user_ensure=True,
    )
    runtime.api.async_remove_agent = AsyncMock(return_value={"ok": True, "scheduled": True})
    flow = _options_flow(entry)
    flow.hass.config_entries.async_get_entry = lambda _: entry
    flow.hass.config.location_name = "Test"
    flow.async_abort = lambda **kwargs: kwargs
    monkeypatch.setattr(station_maintenance, "async_refresh_agent_diagnostics", AsyncMock())
    monkeypatch.setattr(station_maintenance, "async_dispatcher_send", Mock())
    monkeypatch.setattr(station_maintenance, "store_device_user_status", Mock())
    monkeypatch.setattr(repair_issues, "async_sync_entry_repair_issues", Mock())
    monkeypatch.setattr("custom_components.bticino_c300x.repair_station.async_delete_repair_issue", Mock())
    return flow, runtime.api


def _step(flow, name, data=None):
    return asyncio.run(getattr(flow, "async_step_" + name)(data))


def _apply(flow, name, enabled):
    step = "firewall" if name.endswith("_patch") else name
    form = _step(flow, step)
    assert form["step_id"] == step, form
    result = _step(flow, step, form["data_schema"]({name if step == "firewall" else "enabled": enabled}))
    assert asyncio.run(flow._finish_settings()) is None
    return result


def test_menu_does_not_depend_on_the_display_channel(admin):
    flow, api = admin
    assert "system_maintenance" in _step(flow, "init")["menu_options"]
    assert _step(flow, "system_maintenance")["menu_options"] == ["network", "station_access", "remove_agent", "init"]
    assert not api.auth_config_reads and not api.ssh_reads
    runtime = flow._config_entry.runtime_data
    runtime.agent_info = {"model": "C100X"}
    runtime.capabilities["maintenance"]["qml_patch"] = False
    runtime.capabilities["ipv6_firewall_hook"] = False
    items = [key for group in ("network", "station_access") for key in _step(flow, group)["menu_options"][:-1]]
    assert set(items) == {*ACTIONS} - {"remove_agent"}
    assert set(_step(flow, "firewall")["data_schema"].schema) == {"firewall_patch"}
    runtime.capabilities = {}
    assert "system_maintenance" not in _step(flow, "init")["menu_options"]


@pytest.mark.parametrize("name", ACTIONS)
def test_open_cancel_and_revoked_capability_never_write(admin, name):
    flow, api = admin
    form = _step(flow, name)
    assert ("confirm" in form["data_schema"].schema) is (name == "remove_agent")
    assert _step(flow, name, form["data_schema"]({}))["step_id"] == parent(name)
    _step(flow, name)
    flow._config_entry.runtime_data.capabilities = {}
    assert _step(flow, name, {"confirm": True, "enabled": True})["reason"] == "channel_unsupported"
    api.async_remove_agent.assert_not_awaited()
    assert not any(v for k, v in vars(api).items() if k.endswith(("_actions", "_sets")))


@pytest.mark.parametrize("key,method", [
    ("maintenance_ssh", "async_ssh_status"), ("firewall", "async_firewall_status"),
    ("firewall", "async_ipv6_firewall_status"),
    ("maintenance_no_auth", "async_auth_config_status"), ("maintenance_mdns_discovery", "async_auth_config_status"),
])
def test_unreachable_station_shows_no_internal_address(admin, key, method):
    flow, api = admin
    setattr(api, method, AsyncMock(side_effect=C300XAgentApiError("offline 192.0.2.10")))
    result = _step(flow, key)
    assert result["errors"] == {"base": "maintenance_failed"}
    assert "192.0.2.10" not in str(result)


def test_removal_requires_fresh_matching_confirmation(admin):
    flow, api = admin
    confirmed = {"confirm": True}
    assert _step(flow, "remove_agent", confirmed)["reason"] == "maintenance_failed"
    _step(flow, "maintenance_ssh")
    assert _step(flow, "remove_agent", confirmed)["reason"] == "maintenance_failed"
    _step(flow, "remove_agent")
    flow._config_entry.runtime_data.api = Mock()
    assert _step(flow, "remove_agent", confirmed)["reason"] == "maintenance_failed"
    api.async_remove_agent.assert_not_awaited()
    flow._config_entry.runtime_data.api = api
    _step(flow, "remove_agent")
    assert _step(flow, "remove_agent", confirmed)["reason"] == "removal_scheduled"
    assert _step(flow, "remove_agent", confirmed)["reason"] == "maintenance_failed"
    api.async_remove_agent.assert_awaited_once_with()


@pytest.mark.parametrize("enabled", [True, False])
def test_discovery(admin, enabled):
    flow, api = admin
    api.async_auth_config_status = AsyncMock(return_value={"mdns_enabled": not enabled})
    assert _apply(flow, "maintenance_mdns_discovery", enabled)["step_id"] == "network"
    assert api.mdns_sets == [enabled]


@pytest.mark.parametrize("before", ["keys", "api", "maintenance"])
@pytest.mark.parametrize("after", ["keys", "api", "maintenance"])
def test_access_mode_writes_both_flags_once_on_finish(admin, before, after):
    flow, api = admin
    api.async_auth_config_status = AsyncMock(return_value={
        "no_auth": before != "keys", "maintenance_no_auth_allowed": before == "maintenance",
    })
    step = "maintenance_no_auth"
    schema = _step(flow, step)["data_schema"]
    assert schema({}) == {"mode": before}
    assert _step(flow, step, schema({"mode": after}))["step_id"] == "station_access"
    assert _step(flow, step)["data_schema"]({}) == {"mode": after}
    assert not api.no_auth_sets
    assert asyncio.run(flow._finish_settings()) is None
    expected = {
        "keys": (False, "access", "admin", False),
        "api": (True, None, None, False),
        "maintenance": (True, None, None, True),
    }
    assert api.no_auth_sets == ([] if before == after else [expected[after]])
    assert not api.maintenance_no_auth_sets


def test_finish_rechecks_the_reloaded_station_and_keeps_pending_settings(admin):
    flow, old = admin
    step = "maintenance_mdns_discovery"
    old.async_auth_config_status = AsyncMock(return_value={"mdns_enabled": False})
    _step(flow, step)
    _step(flow, step, {"enabled": True})
    entry = flow._config_entry
    runtime = entry.runtime_data
    entry.runtime_data = None
    assert asyncio.run(flow._finish_settings())["errors"] == {"base": "maintenance_failed"}
    entry.runtime_data = runtime
    runtime.api = deepcopy(old)
    runtime.api.mdns_sets = []
    assert asyncio.run(flow._finish_settings()) is None
    assert old.mdns_sets == [] and runtime.api.mdns_sets == [True]
    assert not flow._station_settings


def test_ssh_status_is_discarded_when_reloaded_during_done(admin):
    flow, api = admin
    api.ssh_status = {"running": False}
    _step(flow, "maintenance_ssh")
    _step(flow, "maintenance_ssh", {"enabled": True})

    async def unload():
        flow._config_entry.runtime_data = None
        return {"running": False}

    api.async_ssh_status = unload
    assert _step(flow, "done")["errors"] == {"base": "maintenance_failed"}
    assert not api.ssh_sets and "maintenance_ssh" in flow._station_settings


def test_access_mode_requires_both_flags_confirmed(admin):
    flow, api = admin
    _step(flow, "maintenance_no_auth")
    _step(flow, "maintenance_no_auth", {"mode": "maintenance"})
    api.async_set_no_auth_enabled = AsyncMock(return_value={"no_auth": True, "maintenance_no_auth_allowed": False})
    assert asyncio.run(flow._finish_settings())["errors"] == {"base": "maintenance_failed"}


@pytest.mark.parametrize("enabled", [True, False])
def test_ssh_rechecks_external_management_before_writing(admin, enabled):
    flow, api = admin
    api.ssh_status = {"running": not enabled}
    _step(flow, "maintenance_ssh")
    api.ssh_status = {"running": True, "state": "managed_externally", "manager": "other"}
    _step(flow, "maintenance_ssh", {"enabled": enabled})
    assert asyncio.run(flow._finish_settings())["errors"] == {"base": "maintenance_failed"}
    assert not api.ssh_sets
    api.ssh_status = {"running": not enabled}
    assert _apply(flow, "maintenance_ssh", enabled)["step_id"] == "station_access"
    assert api.ssh_sets == [enabled]
    assert flow._config_entry.runtime_data.ssh_status["running"] is enabled


@pytest.mark.parametrize("prefix", ["", "ipv6_"])
@pytest.mark.parametrize("disabled", ["maintenance", "endpoint"])
def test_firewall_enables_its_endpoint_only_for_apply(admin, prefix, disabled):
    flow, api = admin
    key = prefix + "firewall_patch"
    maintenance = flow._config_entry.runtime_data.capabilities["maintenance"]
    for action in ("status", "apply", "restore"):
        maintenance[prefix + "firewall_" + action] = False
    assert "firewall" in _step(flow, "network")["menu_options"]
    setattr(api, prefix + "firewall_supported", False)
    setattr(api, "maintenance_config_enabled" if disabled == "maintenance" else prefix + "firewall_config_enabled", False)
    assert not _step(flow, "firewall")["data_schema"]({})[key]
    assert _apply(flow, key, True)["step_id"] == "network"
    setattr(api, prefix + "firewall_supported", True)
    api.maintenance_config_enabled = True
    assert _apply(flow, key, False)["step_id"] == "network"
    assert getattr(api, prefix + "firewall_enable_sets") == [True]
    assert getattr(api, prefix + "firewall_actions") == ["apply", "restore"]


def _repair(flow, name):
    from custom_components.bticino_c300x.repair_station import StationRepair

    repair = StationRepair(flow.hass, flow._config_entry.entry_id, name)
    repair.async_show_form = lambda **kwargs: kwargs
    repair.async_create_entry = lambda **kwargs: {"type": "create_entry"}
    return asyncio.run(repair._confirm({}))


def test_restore_is_explicit_and_never_provisions_a_user(admin):
    flow, api = admin
    entry = flow._config_entry
    entry.options.update(create_homeassistant_user=True, smartphone_ring_ha=True, video_enabled=False)
    assert "restore_routing" not in _step(flow, "system_maintenance")["menu_options"]
    assert _repair(flow, "restore_routing")["type"] == "create_entry"
    assert api.device_user_actions == ["restore"]
    assert entry.options["create_homeassistant_user"] is False
    assert entry.options["smartphone_ring_ha"] is False


@pytest.mark.parametrize("refusal", ["foreign_active_route", "unsupported_active_route"])
def test_restore_names_a_foreign_active_route(admin, refusal):
    flow, api = admin
    api.async_restore_homeassistant_media_user_setup = AsyncMock(
        side_effect=C300XUnsupportedActiveRouteError(refusal, agent_state=refusal),
    )
    flow._config_entry.options["video_enabled"] = False
    assert _repair(flow, "restore_routing")["errors"] == {"base": refusal}
    assert "create_homeassistant_user" not in flow._config_entry.options


def test_retry_display_only_for_enabled_pages_and_never_changes_preference(admin):
    flow, api = admin
    entry = flow._config_entry
    assert "retry_display" not in _step(flow, "system_maintenance")["menu_options"]
    entry.options["device_ui_enabled"] = True
    saved = dict(entry.options)
    assert "retry_display" not in _step(flow, "system_maintenance")["menu_options"]
    assert not api.qml_patch_actions
    assert _repair(flow, "retry_display")["type"] == "create_entry"
    assert api.qml_patch_actions == ["apply"]
    assert entry.options == saved
    assert station_maintenance.async_dispatcher_send.called


@pytest.mark.parametrize("overlay", ["failed", "incomplete", "off"])
def test_unconfirmed_display_retry_is_not_success(admin, monkeypatch, overlay):
    flow, _ = admin
    flow._config_entry.options["device_ui_enabled"] = True
    monkeypatch.setattr(station_maintenance, "async_apply_qml_patch_and_confirm",
                        AsyncMock(return_value={"patched": True, "qt5_overlay": overlay}))
    assert _repair(flow, "retry_display")["errors"] == {"base": "maintenance_failed"}


def test_mdns_can_be_reopened_and_undone_before_done(admin):
    flow, api = admin
    name = "maintenance_mdns_discovery"
    assert _step(flow, name)["data_schema"]({}) == {"enabled": True}
    _step(flow, name, {"enabled": False})
    assert _step(flow, name)["data_schema"]({}) == {"enabled": False}
    assert not api.mdns_sets
    _step(flow, name, {"enabled": True})
    assert _step(flow, "done")["type"] == "create_entry"
    assert not api.mdns_sets


def test_repair_does_not_restore_routing_after_media_was_enabled_again(admin):
    flow, api = admin
    assert _repair(flow, "restore_routing")["type"] == "create_entry"
    assert not api.device_user_actions


def test_active_display_does_not_get_patched_again(admin):
    flow, api = admin
    flow._config_entry.options["device_ui_enabled"] = True
    api.async_qml_patch_status = AsyncMock(return_value={"available": True, "patched": True})
    assert _repair(flow, "retry_display")["type"] == "create_entry"
    assert not api.qml_patch_actions

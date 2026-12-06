"""Reinstall keeps encrypted dashboard touch or tells the owner how to repair it."""

import asyncio
import hashlib
import hmac
import logging
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.bticino_c300x import (
    config_flow,
    dashboard_pairing,
    ha_dashboard_renderer,
    reinstall_dashboard_touch,
)
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.const import (
    CONF_HA_DASHBOARD_PAGE,
    CONF_STATION_ID,
)
from custom_components.bticino_c300x.device_installer import C300XDeviceInstallError
from tests.test_agent_reinstall import (
    _entry,
    _installed_for,
    _reauth_flow,
    _reinstall,
    _setup_flow,
    _setup_verification,
)

ID = "c300x-001122334455"
URL = "https://192.0.2.10:8566/touch"


@pytest.mark.parametrize("error_type", [RuntimeError, asyncio.CancelledError])
def test_restore_touch_pairing_error_logging(monkeypatch, caplog, error_type):
    entry = _entry()
    addresses = {"stream_url": "rtsp://192.0.2.10/dash", "still_url": "http://192.0.2.10/still", "touch_url": URL}
    entry.options[CONF_HA_DASHBOARD_PAGE] = {"enabled": True, **addresses}
    hass = _reauth_flow(entry).hass
    hass.config_entries.async_get_entry = Mock(return_value=entry)
    renderer = SimpleNamespace(managed_touch=True, addresses=addresses)
    monkeypatch.setattr(ha_dashboard_renderer, "async_renderer_addon", AsyncMock(return_value=renderer))
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", Mock())
    admin = entry.data["maintenance_token"]
    pair = AsyncMock(side_effect=error_type(f"private pairing failure: {admin} {entry.options}"))
    monkeypatch.setattr(dashboard_pairing, "configure_touch", pair)
    notices = Mock()
    monkeypatch.setattr(ir, "async_create_issue", notices)
    caplog.set_level(logging.DEBUG, logger=reinstall_dashboard_touch.__name__)

    restore = reinstall_dashboard_touch.async_restore_touch(hass, entry, admin, install_verified=True)
    if error_type is asyncio.CancelledError:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(restore)
    else:
        asyncio.run(restore)

    pair.assert_awaited_once()
    notices.assert_called_once()
    assert notices.call_args.kwargs["issue_id"] == f"dashboard_touch_repair_required_{entry.entry_id}"
    records = [record for record in caplog.records if record.name == reinstall_dashboard_touch.__name__]
    if error_type is asyncio.CancelledError:
        assert not records
    else:
        (record,) = records
        assert record.levelno == logging.DEBUG
        assert record.getMessage() == "Dashboard touch pairing failed: RuntimeError"
        assert record.exc_info is None and record.stack_info is None


@pytest.mark.parametrize("flow_kind", ["reauth", "setup"])
@pytest.mark.parametrize("case", [
    "paired", "proof_failed", "touch_url", "stream_url", "still_url", "view_only", "written_error",
])
def test_rotated_maintenance_key_and_existing_touch(monkeypatch, flow_kind, case):
    entry = _entry()
    entry.unique_id = entry.data[CONF_STATION_ID] = ID
    page = {"enabled": True, "stream_url": "rtsp://192.0.2.10/dash",
            "still_url": "http://192.0.2.10/still"}
    if case != "view_only":
        page["touch_url"] = URL
    entry.options[CONF_HA_DASHBOARD_PAGE] = page.copy()
    flow = _reauth_flow(entry) if flow_kind == "reauth" else _setup_flow(True, [entry])
    manager = flow.hass.config_entries
    manager.async_get_entry = lambda eid: entry if eid == entry.entry_id else None

    def update(entry, *, data, options):
        entry.data, entry.options = data, options
        return True

    manager.async_update_entry = update
    if flow_kind == "reauth":
        flow.async_update_and_abort.side_effect = lambda entry, *, data_updates, options: (
            update(entry, data={**entry.data, **data_updates}, options=options)
            and {"reason": "reauth_successful"}
        )
    else:
        manager.async_schedule_reload = Mock(wraps=manager.async_schedule_reload)
    notices = Mock()
    monkeypatch.setattr(ir, "async_create_issue", notices)
    cleared = Mock()
    monkeypatch.setattr(ir, "async_delete_issue", cleared)
    addresses = {k: v for k, v in page.items() if k != "enabled"}
    if case in addresses:
        addresses[case] = addresses[case].replace(".10", ".11")
    renderer = ha_dashboard_renderer.RendererAddon("Renderer", "192.0.2.10", addresses, True, "local_c300x_dashboard")
    discover = AsyncMock(return_value=renderer)
    monkeypatch.setattr(ha_dashboard_renderer, "async_renderer_addon", discover)
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", Mock())
    pair = AsyncMock(side_effect=RuntimeError("private failure") if case == "proof_failed" else None)
    monkeypatch.setattr(dashboard_pairing, "configure_touch", pair)
    error = C300XDeviceInstallError("device_install_verify_failed")
    error.keys_written = True
    error.binding = _installed_for(entry).binding
    installer = AsyncMock(return_value=_installed_for(entry), side_effect=error if case == "written_error" else None)
    if flow_kind == "reauth":
        result, _ = _reinstall(monkeypatch, flow, installer)
        assert result.get("reason") == "reauth_successful" or result["errors"] == {"base": error.reason}
    else:
        flow._setup_expect_entry(entry)
        monkeypatch.setattr(config_flow, "async_install_device_agent", installer)
        monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", AsyncMock())
        _setup_verification(monkeypatch, ID)
        result = asyncio.run(flow.async_step_bootstrap_install())
        assert result.get("reason") == "reinstall_entry_updated" or result["errors"] == {"base": error.reason}
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == page
    manager.async_schedule_reload.assert_called_once_with(entry.entry_id)
    if case == "view_only":
        discover.assert_not_awaited()
    if case in {"paired", "proof_failed"}:
        pair.assert_awaited_once()
        hass, target, key, agent = pair.await_args.args
        assert hass is flow.hass and target.identity == ID and target.addon == renderer
        assert key == entry.data["maintenance_token"] != "lost-too"
        assert agent is not entry.runtime_data
    else:
        pair.assert_not_awaited()
    if case not in {"paired", "view_only"}:
        notices.assert_called_once()
        issue = notices.call_args.kwargs
        assert issue["translation_key"] == "dashboard_touch_repair_required"
        assert issue["issue_id"] == f"dashboard_touch_repair_required_{entry.entry_id}"
        assert issue["is_persistent"] and issue["translation_placeholders"]["entry_title"] == entry.title
        assert entry.data["maintenance_token"] not in str(issue) and "private failure" not in str(issue)
        cleared.assert_not_called()
    else:
        notices.assert_not_called()
        if case == "paired":
            assert cleared.call_args.kwargs["issue_id"] == f"dashboard_touch_repair_required_{entry.entry_id}"


def test_reinstalled_station_confirms_new_renderer_key(monkeypatch):
    entry = _entry()
    entry.unique_id = entry.data[CONF_STATION_ID] = ID
    entry.options[CONF_HA_DASHBOARD_PAGE] = {
        "enabled": True, "stream_url": "rtsp://192.0.2.10:8564/dash",
        "still_url": "http://192.0.2.10:8565/still", "touch_url": URL,
    }
    flow = _reauth_flow(entry)
    flow.hass.data = {}
    flow.hass.config_entries.async_get_entry = lambda eid: entry

    def update(entry, *, data_updates, options):
        entry.data.update(data_updates)
        entry.options = options
        return {"reason": "reauth_successful"}

    flow.async_update_and_abort.side_effect = update
    renderer = ha_dashboard_renderer.RendererAddon("Renderer", "192.0.2.10", {
        k: v for k, v in entry.options[CONF_HA_DASHBOARD_PAGE].items() if k != "enabled"
    }, True, "local_c300x_dashboard")
    monkeypatch.setattr(ha_dashboard_renderer, "async_renderer_addon", AsyncMock(return_value=renderer))
    addons = AsyncMock()
    original = {"touch_enabled": True, "touch_station": ID, "touch_psk": "old-psk", "fps": 15}
    addons.addon_info.return_value = SimpleNamespace(
        repository="local", url="https://github.com/memphi2/ha-c300x-dashboard",
        state="started", network={"8566/tcp": 8566},
        options=original.copy(), schema=[{"name": "touch_psk"}],
    )
    addons.set_addon_options.side_effect = lambda _slug, posted: setattr(addons.addon_info.return_value, "options", posted.config)
    monkeypatch.setitem(sys.modules, "homeassistant.components.hassio", SimpleNamespace(
        get_supervisor_client=lambda _: SimpleNamespace(addons=addons)))
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", Mock())
    verified = []

    async def station_response(agent, method, path, *, json_data):
        assert agent._token == entry.data["agent_token"]
        assert method == "POST" and path == "/api/v1/display/dashboard-touch/check"
        assert json_data["url"] == URL
        options = addons.set_addon_options.await_args.args[1].config
        expected = dashboard_pairing.touch_psk(entry.data["maintenance_token"], ID, URL)
        assert options == {**original, "touch_psk": expected}
        assert json_data["proof"] == hmac.new(expected.encode(), b"c300x-dashboard-touch-check-v1",
                                               hashlib.sha256).hexdigest()
        verified.append(True)
        return {"ok": True}

    monkeypatch.setattr(C300XAgentApi, "_request_json", station_response)
    notices = Mock()
    monkeypatch.setattr(ir, "async_create_issue", notices)
    monkeypatch.setattr(ir, "async_delete_issue", Mock())
    result, _ = _reinstall(monkeypatch, flow, AsyncMock(return_value=_installed_for(entry)))
    assert result["reason"] == "reauth_successful"
    assert verified == [True]
    addons.restart_addon.assert_awaited_once_with(renderer.slug)
    notices.assert_not_called()

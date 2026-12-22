"""Lost agent keys: the SSH installer writes the agent again with new ones."""

import asyncio
import hashlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from installer_station import WLAN_ID, WLAN_MAC, WLAN_READ

from custom_components.bticino_c300x import (
    config_flow,
    config_flow_auth,
    config_flow_reinstall,
    device_installer,
)
from custom_components.bticino_c300x.config_flow import BticinoC300XConfigFlow
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_BOOTSTRAP_SSH_PASSWORD,
    CONF_BOOTSTRAP_SSH_USERNAME,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_MAINTENANCE_TOKEN,
    CONF_REINSTALL_AGENT,
)
from custom_components.bticino_c300x.device_installer import (
    DEFAULT_REMOTE_DIR,
    C300XDeviceInstallError,
    C300XDeviceInstallRequest,
    C300XDeviceInstallResult,
)
from custom_components.bticino_c300x.display_settings import INTEGRATION_VERSION
from custom_components.bticino_c300x.install_identity import (
    CONF_STATION_WLAN_ID,
    InstallBinding,
    decide_install,
    install_intent,
)
from custom_components.bticino_c300x.station_identity import (
    STATION_UNREADABLE,
    WRONG_STATION,
)
from tests import station_flow_harness

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ROOT / "custom_components/bticino_c300x"


def _setup_flow(needs_token: bool, entries=None) -> BticinoC300XConfigFlow:
    flow = BticinoC300XConfigFlow()
    station_flow_harness.attach(flow, station_flow_harness.hass(entries))
    flow._setup_connection = {"name": "Door", CONF_AGENT_HOST: "192.0.2.10", CONF_AGENT_PORT: 8091}
    flow._setup_agent_needs_token = needs_token
    flow._async_abort_if_manual_setup_duplicate = AsyncMock()
    return flow


def _setup_verification(monkeypatch, station_id):
    bundle = {"agent_version": INTEGRATION_VERSION, "api_version": "2", "bundle_hash": "test-bundle"}
    ready = AsyncMock(return_value={
        "device_id": station_id, "version": INTEGRATION_VERSION, "api_version": "2", "model": "C300X",
        "agent": {"bundle_hash": bundle["bundle_hash"]},
    })
    monkeypatch.setattr(config_flow, "async_identity_proven", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "_async_agent_ready_for_setup", ready)
    monkeypatch.setattr(config_flow, "load_packaged_bundle_metadata", lambda: bundle)
    return ready


def _fields(result) -> dict[str, object]:
    return {str(key): key for key in result["data_schema"].schema}


def test_an_agent_that_asks_for_a_key_offers_the_reinstall():
    form = asyncio.run(_setup_flow(True).async_step_agent_auth())
    fields = _fields(form)
    assert form["step_id"] == "agent_auth"
    assert list(fields) == [CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN, CONF_REINSTALL_AGENT]
    # A form with a required empty field cannot be sent from the dialog.
    assert form["data_schema"]({CONF_REINSTALL_AGENT: True})[CONF_REINSTALL_AGENT] is True
    assert form["data_schema"]({})[CONF_REINSTALL_AGENT] is False


def test_an_agent_without_a_key_shows_the_form_as_before():
    form = asyncio.run(_setup_flow(False).async_step_agent_auth())
    assert list(_fields(form)) == [CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN]


def test_the_access_key_is_still_asked_for_without_the_reinstall(monkeypatch):
    flow = _setup_flow(True)
    validate = AsyncMock()
    monkeypatch.setattr(config_flow_auth, "async_validate_connection", validate)
    result = asyncio.run(flow.async_step_agent_auth({CONF_AGENT_TOKEN: "", CONF_REINSTALL_AGENT: False}))
    assert result["step_id"] == "agent_auth"
    assert result["errors"] == {CONF_AGENT_TOKEN: "required"}
    validate.assert_not_called()


def test_setup_without_the_keys_installs_the_agent_with_new_ones(monkeypatch):
    flow = _setup_flow(True)

    def install(request, **_keys):
        return C300XDeviceInstallResult(
            request.remote_dir, (), decide_install(request.identity, None, WLAN_ID),
            display_kind="qt4_ondisk",
        )

    installer = AsyncMock(side_effect=install)
    probe = _setup_verification(monkeypatch, WLAN_ID)
    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(config_flow, "async_install_device_agent", installer)
    monkeypatch.setattr(config_flow, "async_migrate_legacy_mqtt_for_connection", AsyncMock())
    result = asyncio.run(flow.async_step_agent_auth({CONF_AGENT_TOKEN: "", CONF_REINSTALL_AGENT: True}))
    assert result["step_id"] == "user_features"
    request = installer.await_args.args[0]
    keys = installer.await_args.kwargs
    # The factory login first; nothing typed, nothing stored.
    assert request.factory_login is True and request.host == "192.0.2.10"
    assert len(keys["api_token"]) >= 32 and keys["api_token"] != keys["maintenance_token"]
    assert flow._setup_connection[CONF_AGENT_TOKEN] == keys["api_token"]
    assert flow._setup_connection[CONF_MAINTENANCE_TOKEN] == keys["maintenance_token"]
    assert probe.await_args.kwargs["api_token"] == keys["api_token"]
    assert CONF_REINSTALL_AGENT not in flow._setup_connection


def test_setup_reinstall_asks_for_the_ssh_login_once_the_factory_login_is_refused(monkeypatch):
    flow = _setup_flow(True)
    installer = AsyncMock(side_effect=C300XDeviceInstallError("ssh_login_refused"))
    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(config_flow, "async_install_device_agent", installer)
    result = asyncio.run(flow.async_step_agent_auth({CONF_REINSTALL_AGENT: True}))
    assert result["step_id"] == "bootstrap_install"
    assert result["errors"] == {"base": "ssh_login_refused"}
    assert CONF_AGENT_TOKEN not in flow._setup_connection


def test_setup_reinstall_of_a_classe_100x_asks_for_its_confirmation_first(monkeypatch):
    flow = _setup_flow(True)
    installer = AsyncMock(side_effect=C300XDeviceInstallError("c100x_confirmation_required"))
    monkeypatch.setattr(config_flow, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(config_flow, "async_install_device_agent", installer)
    result = asyncio.run(flow.async_step_agent_auth({CONF_REINSTALL_AGENT: True}))
    assert result["step_id"] == "c100x_confirm"
    assert installer.await_args.args[0].c100x_confirmed is False


def _entry(**data):
    return SimpleNamespace(
        data={CONF_AGENT_HOST: "c300x.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "lost",
              CONF_MAINTENANCE_TOKEN: "lost-too", "shared_secret": "keep", **data},
        options={CONF_AGENT_TOKEN: "shadow", CONF_DEVICE_ACTIVATION_MODE: "manual"},
        unique_id="bticino_c300x:c300x.local:8091", entry_id="entry", title="Door",
        update_listeners=[], runtime_data=None,
    )


def _reauth_flow(existing, *others):
    flow = BticinoC300XConfigFlow()
    flow.context = {"source": "reauth", "entry_id": "entry"}
    flow._get_reauth_entry = lambda: existing
    flow.hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_schedule_reload=Mock(), async_get_entry=lambda eid: existing if existing.entry_id == eid else None,
        async_entries=lambda domain, include_ignore: [existing, *others],
    ))
    flow.async_update_and_abort = Mock(return_value={"type": "abort", "reason": "reauth_successful"})
    return flow


def _reinstall(monkeypatch, flow, installer, user_input=None, first=True):
    monkeypatch.setattr(config_flow_reinstall, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(config_flow_reinstall, "async_install_device_agent", installer)
    validate = AsyncMock(return_value=({}, {}))
    monkeypatch.setattr(config_flow_auth, "async_validate_connection", validate)
    if first:
        return asyncio.run(flow.async_step_reauth_confirm({CONF_REINSTALL_AGENT: True})), validate
    return asyncio.run(flow.async_step_reauth_reinstall(user_input)), validate


def test_reauth_offers_the_reinstall():
    existing = _entry()
    form = asyncio.run(_reauth_flow(existing).async_step_reauth_confirm())
    assert list(_fields(form)) == [CONF_AGENT_TOKEN, CONF_MAINTENANCE_TOKEN, CONF_REINSTALL_AGENT]


def _installed_for(entry, *, display_pending=False):
    return C300XDeviceInstallResult(
        DEFAULT_REMOTE_DIR, (), InstallBinding(entry.entry_id, entry.unique_id, wlan_id=WLAN_ID),
        display_pending=display_pending, display_kind="qt4_ondisk",
    )


def test_reauth_reinstall_stores_the_new_keys_in_the_entry(monkeypatch):
    existing = _entry()
    existing.unique_id = "c300x-000350810210"
    flow = _reauth_flow(existing)
    installer = AsyncMock(return_value=_installed_for(existing))
    result, _ = _reinstall(monkeypatch, flow, installer)
    assert result["reason"] == "reauth_successful"
    request, keys = installer.await_args.args[0], installer.await_args.kwargs
    assert request.host == "c300x.local" and request.agent_port == 8091
    assert request.factory_login is True and request.c100x_confirmed is True
    assert request.device_activation_mode == "manual" and request.apply_gui_patch is False
    assert "lost" not in (keys["api_token"], keys["maintenance_token"])
    saved = flow.async_update_and_abort.call_args.kwargs
    assert saved["data_updates"] == {
        CONF_AGENT_TOKEN: keys["api_token"], CONF_MAINTENANCE_TOKEN: keys["maintenance_token"],
        CONF_STATION_WLAN_ID: WLAN_ID,
    }
    assert saved["options"] == {CONF_DEVICE_ACTIVATION_MODE: "manual"}
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("entry")


@pytest.mark.parametrize("late_failure", [False, True])
def test_reauth_disconnect_cannot_interrupt_the_key_handoff(monkeypatch, late_failure):
    entry = _entry()
    flow = _reauth_flow(entry)
    flow.hass.config_entries.async_update_entry = Mock(return_value=True)
    monkeypatch.setattr(config_flow_reinstall, "async_ensure_installer_dependencies", AsyncMock())
    restore = AsyncMock()
    monkeypatch.setattr(config_flow_reinstall, "async_restore_touch", restore)
    keys = {}

    async def run():
        written = asyncio.Event()
        finish = asyncio.Event()
        workers = []

        async def installer(request, **tokens):
            workers.append(asyncio.current_task())
            keys.update(tokens)
            written.set()
            await finish.wait()
            installed = _installed_for(entry)
            if late_failure:
                raise C300XDeviceInstallError(
                    "device_install_verify_failed", keys_written=True, binding=installed.binding,
                )
            return installed

        monkeypatch.setattr(config_flow_reinstall, "async_install_device_agent", installer)
        submit = asyncio.create_task(flow.async_step_reauth_reinstall())
        await written.wait()
        submit.cancel()
        with pytest.raises(asyncio.CancelledError):
            await submit
        if late_failure:
            retry = asyncio.create_task(flow.async_step_reauth_reinstall({}))
            await asyncio.sleep(0)
            finish.set()
            result = await retry
            assert result["errors"] == {"base": "device_install_verify_failed"}
        else:
            # No browser returns to collect the result.
            finish.set()
            await workers[0]
        assert len(workers) == 1

    asyncio.run(run())
    if late_failure:
        update = flow.hass.config_entries.async_update_entry
        field = "data"
    else:
        update = flow.async_update_and_abort
        field = "data_updates"
    update.assert_called_once()
    saved = update.call_args.kwargs
    assert saved[field][CONF_AGENT_TOKEN] == keys["api_token"]
    assert saved[field][CONF_MAINTENANCE_TOKEN] == keys["maintenance_token"]
    assert CONF_AGENT_TOKEN not in saved["options"]
    restore.assert_awaited_once_with(flow.hass, entry, keys["maintenance_token"], install_verified=not late_failure)


def test_reauth_reinstall_records_a_display_step_the_install_owes(monkeypatch):
    entry = _entry()
    flow = _reauth_flow(entry)
    result, _ = _reinstall(monkeypatch, flow, AsyncMock(return_value=_installed_for(entry, display_pending=True)))
    assert result["reason"] == "reauth_successful"
    assert flow.async_update_and_abort.call_args.kwargs["data_updates"][CONF_DISPLAY_FOLLOWUP_PENDING] is False


def test_reauth_reinstall_asks_for_the_ssh_login_once_the_factory_login_is_refused(monkeypatch):
    existing = _entry()
    flow = _reauth_flow(existing)
    installer = AsyncMock(side_effect=C300XDeviceInstallError("ssh_login_refused"))
    result, _ = _reinstall(monkeypatch, flow, installer)
    assert result["step_id"] == "reauth_reinstall"
    assert result["errors"] == {"base": "ssh_login_refused"}
    assert result["description_placeholders"]["name"] == "Door"
    flow.async_update_and_abort.assert_not_called()
    installer.side_effect = None
    installer.return_value = _installed_for(existing)
    typed = {CONF_BOOTSTRAP_SSH_USERNAME: "ssh-user", CONF_BOOTSTRAP_SSH_PASSWORD: "ssh-secret"}
    result, _ = _reinstall(monkeypatch, flow, installer, user_input=typed, first=False)
    assert result["reason"] == "reauth_successful"
    request = installer.await_args.args[0]
    assert (request.ssh_username, request.ssh_password, request.factory_login) == ("ssh-user", "ssh-secret", False)
    assert "ssh-secret" not in str(flow.async_update_and_abort.call_args)


def test_reauth_reinstall_names_the_entry_s_station_and_asks_its_agent_nothing(monkeypatch):
    existing = _entry()
    existing.unique_id = "c300x-aabbccddeeff"
    other = _entry()
    other.entry_id, other.unique_id = "other", WLAN_ID
    flow = _reauth_flow(existing, other)
    installer = AsyncMock(return_value=_installed_for(existing))
    result, validate = _reinstall(monkeypatch, flow, installer)
    assert result["reason"] == "reauth_successful"
    # The installer compares the station it reached over SSH with this name
    # before it writes; the agent there may be missing or broken.
    assert installer.await_args.args[0].identity == install_intent((existing, other), existing.entry_id)
    validate.assert_not_called()


@pytest.mark.parametrize("change", ["moved", "removed", "replaced"])
def test_reauth_reinstall_saves_no_keys_for_a_stale_entry(monkeypatch, change):
    existing = _entry()
    flow = _reauth_flow(existing)

    async def install(*_args, **_kwargs):
        if change == "moved":
            existing.data = {**existing.data, CONF_AGENT_HOST: "elsewhere.local"}
        else:
            flow.hass.config_entries.async_get_entry = Mock(return_value=None if change == "removed" else _entry())
        return _installed_for(existing)

    result, _ = _reinstall(monkeypatch, flow, AsyncMock(side_effect=install))
    assert result["reason"] == "reauth_wrong_device"
    flow.async_update_and_abort.assert_not_called()


@pytest.mark.parametrize("written", [True, False])
def test_reauth_reinstall_keeps_the_keys_on_the_station_when_a_later_step_fails(monkeypatch, written):
    existing = _entry()
    flow = _reauth_flow(existing)

    def update(entry, *, data, options):
        entry.data, entry.options = data, options
        return True

    flow.hass.config_entries.async_update_entry = Mock(side_effect=update)
    failure = C300XDeviceInstallError("device_install_verify_failed", keys_written=written,
                                      binding=_installed_for(existing).binding if written else None)
    installer = AsyncMock(side_effect=failure)
    result, _ = _reinstall(monkeypatch, flow, installer)
    # The failure is shown either way.
    assert result["step_id"] == "reauth_reinstall"
    assert result["errors"] == {"base": "device_install_verify_failed"}
    flow.async_update_and_abort.assert_not_called()
    keys = installer.await_args.kwargs
    if written:
        assert existing.data[CONF_STATION_WLAN_ID] == WLAN_ID
        assert existing.data[CONF_AGENT_TOKEN] == keys["api_token"]
        assert existing.data[CONF_MAINTENANCE_TOKEN] == keys["maintenance_token"]
        assert existing.data["shared_secret"] == "keep"
        assert existing.options == {CONF_DEVICE_ACTIVATION_MODE: "manual"}
        flow.hass.config_entries.async_schedule_reload.assert_called_once_with("entry")
    else:
        assert CONF_STATION_WLAN_ID not in existing.data
        assert existing.data[CONF_AGENT_TOKEN] == "lost"
        flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.parametrize("reason", [WRONG_STATION, STATION_UNREADABLE, "reinstall_identity_unavailable"])
def test_reauth_identity_refusal_is_translated_and_saves_nothing(monkeypatch, reason):
    entry = _entry()
    flow = _reauth_flow(entry)
    result, _ = _reinstall(monkeypatch, flow, AsyncMock(side_effect=C300XDeviceInstallError(reason)))
    if reason == WRONG_STATION:
        assert result == flow.async_abort(reason="reauth_another_station")
    else:
        assert result["errors"] == {"base": "reinstall_identity_unavailable"}
    flow.async_update_and_abort.assert_not_called()
    flow.hass.config_entries.async_schedule_reload.assert_not_called()


def test_reauth_with_keys_is_as_before(monkeypatch):
    flow = _reauth_flow(_entry())
    installer = AsyncMock()
    monkeypatch.setattr(config_flow_reinstall, "async_install_device_agent", installer)
    monkeypatch.setattr(config_flow_auth, "async_validate_connection", AsyncMock(return_value=({}, {})))
    result = asyncio.run(flow.async_step_reauth_confirm({CONF_AGENT_TOKEN: "new", CONF_REINSTALL_AGENT: False}))
    assert result["reason"] == "reauth_successful"
    assert flow.async_update_and_abort.call_args.kwargs["data_updates"][CONF_AGENT_TOKEN] == "new"
    installer.assert_not_called()


@pytest.mark.parametrize("language", ["en", "de", "fr", "it", "es"])
def test_the_reinstall_texts_exist(language):
    steps = json.loads((TEXTS / f"translations/{language}.json").read_text())["config"]["step"]
    for step in ("agent_auth", "reauth_confirm"):
        assert steps[step]["data"][CONF_REINSTALL_AGENT]
        assert steps[step]["data_description"][CONF_REINSTALL_AGENT]
    assert steps["reauth_reinstall"]["data"].keys() == {
        CONF_BOOTSTRAP_SSH_USERNAME, CONF_BOOTSTRAP_SSH_PASSWORD, "bootstrap_ssh_key", "bootstrap_ssh_key_passphrase",
    }
    assert "{name}" in steps["reauth_reinstall"]["description"]


# The installer.


class _Station:
    """The station as the installer sees it; records the order of its steps."""

    last: _Station

    def __init__(self, existing: dict | None, fail: str = "") -> None:
        self.existing = existing
        self.steps: list[str] = []
        self.config: bytes | None = None
        self.fail = fail
        self.firewall: list[str] = []
        self.display: list[str] = []
        _Station.last = self

    def run(self, command: str, input_data: bytes | None = None) -> str:
        if self.fail == "display" and "qml_patch.sh " in command:
            self.display.append(command.rsplit(" ", 1)[1])
            raise C300XDeviceInstallError("device_install_verify_failed")
        output = self._run(command, input_data)
        if self.steps and self.steps[-1] == self.fail:
            self.fail = ""
            raise C300XDeviceInstallError("device_install_failed")
        return output

    def _run(self, command: str, input_data: bytes | None) -> str:
        if command == WLAN_READ:
            return WLAN_MAC
        if command.startswith("if [ -e "):
            return "M" if self.existing is None else "F" + json.dumps(self.existing)
        if command.startswith("sh -s stop"):
            # The bundled init script stops the agent, not the one on the station.
            assert input_data and input_data.startswith(b"#!/bin/sh")
            self.steps.append("stop")
            assert "killall" not in command and "pkill" not in command and "bt_" not in command
        elif command.endswith(" restart"):
            self.steps.append("restart")
        elif command.startswith("C300X_IPTABLES="):
            self.steps.append("firewall")
            self.firewall.append(command)
        elif command.endswith(" start; fi"):
            self.steps.append("start")
        elif input_data and b'"adminToken"' in input_data:
            self.steps.append("config")
            self.config = input_data
        elif command.startswith("sha256sum ") and self.config is not None:
            # A configuration write whose answer was lost: the file is there.
            return f"{hashlib.sha256(self.config).hexdigest()}  config.json"
        elif "qml_patch.sh " in command:
            self.display.append(command.rsplit(" ", 1)[1])
            return json.dumps({"ok": True, "core_patched": True, "gui_running": True, "patched": False})
        return ""

    def put_file(self, source: Path, remote_path: str, mode: str | None = None) -> bool:
        return True

    def close(self) -> None:
        pass


def _install(monkeypatch, tmp_path, existing, api="new-access", maintenance="new-maintenance", fail="",
             kind="qt4_ondisk", firewall=False):
    station = _Station(existing, fail)
    init_script = tmp_path / "c300x-native-agent"
    init_script.write_text(f'#!/bin/sh\nDEFAULT_AGENT_DIR="{DEFAULT_REMOTE_DIR}"\n', encoding="utf-8")
    monkeypatch.setattr(device_installer, "_station_kind_sync", lambda *_: kind)
    monkeypatch.setattr(device_installer, "_admit_c100x_install", lambda *_: None)
    monkeypatch.setattr(device_installer, "_connect_device_client", lambda _r: station)
    monkeypatch.setattr(device_installer, "_verify_startup_sync", lambda _c: None)
    config = device_installer._device_config_json(
        api_token=api, maintenance_token=maintenance, agent_port=8091,
    ).encode()
    station.result = device_installer._install_device_agent_sync(
        C300XDeviceInstallRequest(
            host="c300x.local", ssh_username="root", ssh_password="secret", apply_firewall_patch=firewall,
        ),
        device_installer._ResolvedBundle((), init_script), config,
    )
    return station


def _installed(api: str, maintenance: str) -> dict:
    return {
        "api": {"token": api, "noAuth": False},
        "maintenance": {"adminToken": maintenance},
        "mqtt": {"enabled": True, "host": "broker.lan"},
    }


@pytest.mark.parametrize("old", [("old-access", "old-maintenance"), ("new-access", "old-maintenance"),
                                 ("old-access", "new-maintenance")])
def test_an_agent_with_other_keys_is_stopped_before_its_keys_are_replaced(monkeypatch, tmp_path, old):
    station = _install(monkeypatch, tmp_path, _installed(*old))
    assert station.steps == ["stop", "config", "restart"]
    written = json.loads(station.config)
    assert written["api"]["token"] == "new-access"
    assert written["maintenance"]["adminToken"] == "new-maintenance"
    assert "old-" not in station.config.decode()
    # What the station set up itself stays.
    assert written["mqtt"] == {"enabled": True, "host": "broker.lan"}


@pytest.mark.parametrize("existing", [None, _installed("new-access", "new-maintenance")])
def test_an_install_that_replaces_no_keys_runs_as_before(monkeypatch, tmp_path, existing):
    station = _install(monkeypatch, tmp_path, existing)
    assert station.steps == ["config", "restart"]


@pytest.mark.parametrize("failing", ["stop", "config", "restart"])
def test_an_install_that_fails_after_the_stop_starts_the_agent_again(monkeypatch, tmp_path, failing):
    with pytest.raises(C300XDeviceInstallError):
        _install(monkeypatch, tmp_path, _installed("old-access", "old-maintenance"), fail=failing)
    station = _Station.last
    # Whatever configuration the station holds now, an agent runs with it.
    assert station.steps[-1] == "start" and station.steps.count("start") == 1


def test_an_install_that_fails_before_any_stop_starts_nothing(monkeypatch, tmp_path):
    with pytest.raises(C300XDeviceInstallError):
        _install(monkeypatch, tmp_path, _installed("new-access", "new-maintenance"), fail="config")
    assert _Station.last.steps == ["config"]


@pytest.mark.parametrize("failing,written", [
    ("stop", False), ("config", True), ("restart", True), ("display", True),
])
def test_a_failed_install_tells_whether_the_station_holds_its_keys(monkeypatch, tmp_path, failing, written):
    with pytest.raises(C300XDeviceInstallError) as raised:
        _install(monkeypatch, tmp_path, _installed("old-access", "old-maintenance"), fail=failing)
    assert raised.value.keys_written is written
    assert raised.value.binding == (InstallBinding(None, WLAN_ID, wlan_id=WLAN_ID) if written else None)


# The same on every display kind: 1.7.19/2.0.2 (Qt 4 on disk), 3.0.6 (Qt 5
# overlay: a failed display step is owed, not an install failure) and the
# C100X (no display step; its firewall step gets the video settings).
KINDS = ["qt4_ondisk", "qt5_rcc", "qt5_ondisk"]
DISPLAY_STEPS = {"qt4_ondisk": ["core-apply"], "qt5_rcc": ["core-apply"], "qt5_ondisk": []}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("old", [("old-access", "old-maintenance"), ("new-access", "old-maintenance")])
def test_every_display_kind_stops_the_old_agent_before_its_keys_are_replaced(monkeypatch, tmp_path, kind, old):
    station = _install(monkeypatch, tmp_path, _installed(*old), kind=kind, firewall=True)
    assert station.steps == ["stop", "config", "firewall", "restart"]
    assert station.display == DISPLAY_STEPS[kind]
    assert (station.result.display_kind, station.result.display_pending) == (kind, False)
    assert json.loads(station.config)["api"]["token"] == "new-access"
    # Every model's firewall step carries the video settings of the new configuration.
    assert "C300X_VIDEO_ENABLED=" in station.firewall[0]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("failing,written", [("stop", False), ("config", True), ("firewall", True),
                                             ("restart", True)])
def test_every_display_kind_starts_the_agent_again_after_a_failure(monkeypatch, tmp_path, kind, failing, written):
    with pytest.raises(C300XDeviceInstallError) as raised:
        _install(monkeypatch, tmp_path, _installed("old-access", "old-maintenance"), fail=failing,
                 kind=kind, firewall=True)
    station = _Station.last
    assert station.steps[-1] == "start" and station.steps.count("start") == 1
    assert raised.value.keys_written is written
    assert station.display == []


@pytest.mark.parametrize("kind", ["qt4_ondisk", "qt5_rcc"])
def test_a_failed_display_step_is_owed_only_on_the_qt5_display(monkeypatch, tmp_path, kind):
    existing = _installed("old-access", "old-maintenance")
    if kind == "qt4_ondisk":
        with pytest.raises(C300XDeviceInstallError) as raised:
            _install(monkeypatch, tmp_path, existing, fail="display", kind=kind)
        assert raised.value.keys_written is True
    else:
        # 3.0.6: the agent runs with its new keys, the core Repair owes the display step.
        station = _install(monkeypatch, tmp_path, existing, fail="display", kind=kind)
        assert station.result.display_pending is True
    station = _Station.last
    assert station.steps == ["stop", "config", "restart"]
    assert station.display == ["core-apply"]


class _Shell:
    def __init__(self, env: dict[str, str]) -> None:
        self.env = env

    def run(self, command: str, input_data: bytes | None = None) -> str:
        if command == WLAN_READ:
            return WLAN_MAC
        result = subprocess.run(["sh", "-c", command], input=input_data or b"", capture_output=True,
                                check=False, env=self.env, timeout=120)
        if result.returncode:
            raise C300XDeviceInstallError("device_install_failed")
        return result.stdout.decode()

    def put_file(self, source: Path, remote_path: str, mode: str | None = None) -> bool:
        raise AssertionError("no payload in these tests")

    def close(self) -> None:
        pass


def test_an_agent_that_cannot_be_stopped_keeps_its_configuration(tmp_path):
    leftover = tmp_path / "config.json.tmp.Ab12Cd"
    leftover.write_text("{}")
    with pytest.raises(C300XDeviceInstallError):
        device_installer._retire_old_keys_sync(_Shell(dict(os.environ)), str(tmp_path), b"#!/bin/sh\nexit 1\n")
    assert leftover.exists()

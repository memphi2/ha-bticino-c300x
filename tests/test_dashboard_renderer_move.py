"""A saved Page 0 follows its assigned renderer, not its former socket addresses."""

import asyncio
import hashlib
import hmac
import sys
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components import network
from homeassistant.helpers import issue_registry as ir

from custom_components.bticino_c300x import dashboard_pairing, reinstall_dashboard_touch
from custom_components.bticino_c300x.api import C300XAgentApi
from custom_components.bticino_c300x.const import (
    CONF_HA_DASHBOARD_PAGE,
    CONF_MAINTENANCE_TOKEN,
    DOMAIN,
)
from custom_components.bticino_c300x.dashboard import async_dashboard_payload
from custom_components.bticino_c300x.entry_config import entry_config_value
from custom_components.bticino_c300x.live_cameras import async_sync_live_cameras
from custom_components.bticino_c300x.runtime_manager import _entry_update_listener
from tests.test_ha_dashboard_page import _Agent, _entry, _hass, _shown, _step
from tests.test_ha_dashboard_renderer import (
    HOST,
    PROJECT,
    ROOT,
    _flow,
    _open,
    _Supervisor,
    _SupervisorError,
)

MINE = "f2ff750e_c300x_dashboard"
OTHER = "local_c300x_dashboard"
ID = "c300x-001122334455"
ADMIN = "a" * 64


def _page(host, ports):
    return {"enabled": True, "stream_url": f"rtsp://{host}:{ports[0]}/dash",
            "still_url": f"http://{host}:{ports[1]}/still", "touch_url": f"https://{host}:{ports[2]}/touch"}


PORTS = (8564, 8565, 8566)
OLD = _page(HOST, PORTS)


def _ports(ports):
    return dict(zip((f"{p}/tcp" for p in PORTS), ports, strict=True))


@pytest.fixture
def installed(monkeypatch):
    def info(ports, **options):
        return {"options": {"touch_enabled": True, "fps": 15, **options}, "schema": [{"name": "touch_psk"}],
                "network": _ports(ports)}

    state = _Supervisor([{"slug": slug, "state": "started"} for slug in (OTHER, MINE)], {
        OTHER: info(PORTS), MINE: info((18564, 18565, 18566), touch_station=ID,
                                       touch_psk=dashboard_pairing.touch_psk(ADMIN, ID, OLD["touch_url"])),
    })
    running = {slug: values["options"].copy() for slug, values in state.infos.items()}

    def write(slug, payload):
        state.infos[slug]["options"] = payload.config.copy()

    def restart(slug):
        running[slug] = state.infos[slug]["options"].copy()

    addons = SimpleNamespace(addon_info=AsyncMock(side_effect=state.addon_info),
                             set_addon_options=AsyncMock(side_effect=write), restart_addon=AsyncMock(side_effect=restart))
    module = state.module()
    module.get_supervisor_client = lambda _: SimpleNamespace(addons=addons, store=state)
    monkeypatch.setitem(sys.modules, "homeassistant.components.hassio", module)
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    monkeypatch.setattr(network, "async_get_source_ip", AsyncMock(return_value=HOST))
    return state, addons, running


def _saved(page=OLD):
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: page.copy()})
    entry.data.update(station_id=ID, maintenance_token=ADMIN)
    return entry


@pytest.mark.parametrize("operation", ["options", "repair"])
@pytest.mark.parametrize("change", ["ha_ip", "ports", "rtsp_only"])
def test_confirm_and_propagate_assigned_renderer_move(installed, monkeypatch, tmp_path, operation, change):
    state, addons, running = installed
    host = "192.0.2.15" if change == "ha_ip" else HOST
    ports = {"ha_ip": PORTS, "ports": (18564, 18565, 18566), "rtsp_only": (28564, 8565, 8566)}[change]
    moved = _page(host, ports)
    state.infos[MINE]["network"] = _ports(ports)
    if change != "ports":
        state.infos[OTHER]["network"] = _ports((28561, 28562, 28563))
    if change == "ha_ip":
        state.infos[OTHER].update(url=PROJECT + "-other")
        state.infos[OTHER]["options"]["touch_station"] = ID
    monkeypatch.setattr(network, "async_get_source_ip", AsyncMock(return_value=host))
    psk = dashboard_pairing.touch_psk(ADMIN, ID, moved["touch_url"])
    proof = hmac.new(psk.encode(), b"c300x-dashboard-touch-check-v1", hashlib.sha256).hexdigest()

    async def run():
        (tmp_path / "custom_components").symlink_to(ROOT / "custom_components", target_is_directory=True)
        hass = core.HomeAssistant(str(tmp_path))
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await bootstrap.async_load_base_functionality(hass)
        try:
            await (await loader.async_get_integration(hass, DOMAIN)).async_get_platform("config_flow")
            hass.config.components.add("hassio")
            saved = _saved()
            entry = config_entries.ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="Station", source="user", data=saved.data,
                options=saved.options, unique_id=ID, discovery_keys=MappingProxyType({}), subentries_data=None,
            )
            hass.config_entries._entries[entry.entry_id] = entry
            entry.runtime_data = saved.runtime_data
            reload = AsyncMock(return_value=True)
            monkeypatch.setattr(hass.config_entries, "async_reload", reload)
            entry.add_update_listener(_entry_update_listener(entry))

            def confirm(url, challenge):
                assert entry.options[CONF_HA_DASHBOARD_PAGE] == OLD
                assert (url, challenge) == (moved["touch_url"], proof)
                assert running[MINE] == {"touch_enabled": True, "fps": 15, "touch_station": ID, "touch_psk": psk}

            agent = SimpleNamespace(async_check_dashboard_touch=AsyncMock(side_effect=confirm))
            entry.runtime_data.api = agent
            if operation == "options":
                monkeypatch.setattr("custom_components.bticino_c300x.config_flow_display_menu.PAGE_ZERO_IN_OPTIONS", True)
                manager = hass.config_entries.options
                form = await manager.async_init(entry.entry_id)
                for step in ("display", "dashboard_page_list", "ha_dashboard_page"):
                    form = await manager.async_configure(form["flow_id"], {"next_step_id": step})
                assert _shown(form) == moved
                assert entry.options[CONF_HA_DASHBOARD_PAGE] == OLD
                result = await manager.async_configure(form["flow_id"], _shown(form))
                assert result["step_id"] == "dashboard_page_list"
            else:
                monkeypatch.setattr(reinstall_dashboard_touch, "C300XAgentApi", lambda *_: agent)
                monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", lambda _: None)
                await reinstall_dashboard_touch.async_restore_touch(hass, entry, ADMIN, install_verified=True)
            agent.async_check_dashboard_touch.assert_awaited_once_with(moved["touch_url"], proof)
            assert entry.options[CONF_HA_DASHBOARD_PAGE] == moved
            await hass.async_block_till_done()
            reload.assert_awaited_once_with(entry.entry_id)
            if change == "rtsp_only":
                addons.set_addon_options.assert_not_awaited()
                addons.restart_addon.assert_not_awaited()
            else:
                assert [c.args[0] for c in addons.set_addon_options.await_args_list] == [MINE]
                addons.restart_addon.assert_awaited_once_with(MINE)
            await hass.config_entries._store.async_save(hass.config_entries._data_to_save())
            await hass.config_entries.async_initialize()
            reloaded = hass.config_entries.async_get_entry(entry.entry_id)
            assert reloaded is not entry and reloaded.options[CONF_HA_DASHBOARD_PAGE] == moved
            reloaded.runtime_data = _entry().runtime_data
            # A fresh runtime must replace even a camera already named in the agent.
            reloaded.runtime_data.api = cameras = _Agent()
            cameras.known["ha_dashboard"] = OLD["stream_url"]
            await async_sync_live_cameras(hass, reloaded)
            assert cameras.posts == [("ha_dashboard", moved["stream_url"])]
            payload = await async_dashboard_payload(_hass(), reloaded)
            assert payload["data"]["pages"][0]["stream"] == {
                "camera": "ha_dashboard", "still": moved["still_url"], "touch": moved["touch_url"],
            }
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize("case", ["ambiguous", "stopped_duplicate", "unowned", "foreign_owner",
                                  "foreign_project", "unknown", "view_only", "former_view_only", "no_identity"])
def test_stale_urls_cannot_authorize_a_different_renderer(installed, monkeypatch, case):
    state, addons, _ = installed
    page = OLD.copy()
    if case in {"ambiguous", "stopped_duplicate"}:
        state.infos[OTHER]["options"]["touch_station"] = ID
        if case == "stopped_duplicate":
            state.addons_list[0]["state"] = "stopped"
    elif case == "unowned":
        state.infos[MINE]["options"].pop("touch_station")
    elif case == "foreign_owner":
        state.infos[MINE]["options"]["touch_station"] = "c300x-abcdef123456"
    elif case == "foreign_project":
        state.sources["f2ff750e"] = PROJECT + "-other"
    elif case == "unknown":
        state.infos[OTHER] = _SupervisorError("unavailable")
    elif case == "view_only":
        page.update(stream_url=f"rtsp://{HOST}:8554/custom", still_url=f"http://{HOST}:8080/custom")
        page.pop("touch_url")
    elif case == "former_view_only":
        page.pop("touch_url")
        state.infos[OTHER]["network"] = _ports((28561, 28562, 28563))
    entry = _saved(page)
    if case == "no_identity":
        del entry.data["station_id"]
    flow, form = _open(entry)
    assert _shown(form) == {"touch_url": None, **page}
    agent = SimpleNamespace(async_check_dashboard_touch=AsyncMock())
    entry.runtime_data.api = agent
    if "touch_url" in page:
        refused = _step(flow, form["step_id"], page.copy())
        assert refused["errors"] == {"touch_url": "dashboard_touch_unmanaged"}
    else:
        assert _step(flow, form["step_id"], page.copy())["step_id"] == "dashboard_page_list"
    monkeypatch.setattr(reinstall_dashboard_touch, "C300XAgentApi", lambda *_: agent)
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", lambda _: None)
    notice = Mock()
    monkeypatch.setattr(ir, "async_create_issue", notice)
    asyncio.run(reinstall_dashboard_touch.async_restore_touch(flow.hass, entry, ADMIN, install_verified=True))
    assert notice.call_count == ("touch_url" in page)
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == page
    agent.async_check_dashboard_touch.assert_not_awaited()
    addons.set_addon_options.assert_not_awaited()
    addons.restart_addon.assert_not_awaited()


@pytest.mark.parametrize("stage", ["open_form", "pair_lock", "confirmation"])
def test_moved_renderer_must_remain_assigned_through_confirmation(installed, stage):
    state, addons, _ = installed
    entry = _saved()
    flow, form = _open(entry)
    moved = _page(HOST, (18564, 18565, 18566))
    assert _shown(form) == moved
    probe = AsyncMock()
    entry.runtime_data.api = SimpleNamespace(async_check_dashboard_touch=probe)
    if stage == "open_form":
        state.infos[MINE]["options"].pop("touch_station")
    elif stage == "pair_lock":
        async def change_owner(slug):
            info = await state.addon_info(slug)
            if slug == MINE:
                # The discovery response predates a concurrent Supervisor edit.
                info.options = info.options.copy()
                state.infos[MINE]["options"].pop("touch_station", None)
            return info

        addons.addon_info.side_effect = change_owner
    else:
        probe.side_effect = RuntimeError("no confirmation")
    refused = _step(flow, form["step_id"], moved.copy())
    assert refused["errors"]
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == OLD
    if stage == "confirmation":
        probe.assert_awaited_once()
        assert state.infos[MINE]["options"]["touch_psk"] == dashboard_pairing.touch_psk(ADMIN, ID, OLD["touch_url"])
    else:
        addons.set_addon_options.assert_not_awaited()
        addons.restart_addon.assert_not_awaited()
        probe.assert_not_awaited()


def test_stale_move_form_cannot_replace_a_new_custom_view(installed):
    _, addons, _ = installed
    entry = _saved()
    flow, form = _open(entry)
    moved = _page(HOST, (18564, 18565, 18566))
    view = {"enabled": True, "stream_url": f"rtsp://{HOST}:9123/custom", "still_url": f"http://{HOST}:8080/wall"}

    entry.options = {**entry.options, CONF_HA_DASHBOARD_PAGE: view}
    probe = AsyncMock()
    entry.runtime_data.api = SimpleNamespace(async_check_dashboard_touch=probe)
    assert _step(flow, form["step_id"], moved.copy())["errors"]
    probe.assert_not_awaited()
    addons.set_addon_options.assert_not_awaited()
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == view


@pytest.mark.parametrize("during_check", ["unrelated_edit", "new_page", "view_only", "new_key", "failed_proof"])
def test_move_and_changed_key_require_current_proof(installed, monkeypatch, during_check):
    _, addons, running = installed
    entry = _saved()
    new_key, later_key = "b" * 64, "c" * 64
    entry.options[CONF_MAINTENANCE_TOKEN] = new_key  # A saved override of the old data key.
    hass = _flow(entry).hass
    moved = _page(HOST, (18564, 18565, 18566))
    replacement = _page("192.0.2.35", (19901, 19902, 19903))
    if during_check == "view_only":
        replacement.pop("touch_url")
    expected_psk = dashboard_pairing.touch_psk(new_key, ID, moved["touch_url"])
    expected_proof = hmac.new(expected_psk.encode(), b"c300x-dashboard-touch-check-v1", hashlib.sha256).hexdigest()
    checks = []

    async def confirm(agent, method, path, *, json_data):
        assert agent._maintenance_token == entry_config_value(entry, CONF_MAINTENANCE_TOKEN) == new_key
        assert entry.options[CONF_HA_DASHBOARD_PAGE] == OLD
        assert (method, path) == ("POST", "/api/v1/display/dashboard-touch/check")
        assert json_data == {"url": moved["touch_url"], "proof": expected_proof}
        assert running[MINE]["touch_psk"] == expected_psk
        checks.append(True)
        if during_check == "failed_proof":
            raise RuntimeError("station did not confirm")
        if during_check in {"new_page", "view_only"}:
            entry.options = {**entry.options, CONF_HA_DASHBOARD_PAGE: replacement}
        elif during_check == "new_key":
            entry.options = {**entry.options, CONF_MAINTENANCE_TOKEN: later_key}
        else:
            entry.options = {**entry.options, "unrelated": "concurrent edit"}
        return {"ok": True}

    monkeypatch.setattr(C300XAgentApi, "_request_json", confirm)
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", lambda _: None)
    create, clear = Mock(), Mock()
    monkeypatch.setattr(ir, "async_create_issue", create)
    monkeypatch.setattr(ir, "async_delete_issue", clear)
    asyncio.run(reinstall_dashboard_touch.async_restore_touch(hass, entry, new_key, install_verified=True))
    assert checks == [True]
    saved = entry.options[CONF_HA_DASHBOARD_PAGE]
    if during_check == "unrelated_edit":
        assert saved == moved and entry.options["unrelated"] == "concurrent edit"
        addons.restart_addon.assert_awaited_once_with(MINE)
    else:
        assert saved == (replacement if during_check in {"new_page", "view_only"} else OLD)
        assert running[MINE]["touch_psk"] == dashboard_pairing.touch_psk(ADMIN, ID, OLD["touch_url"])
        assert [c.args[0] for c in addons.restart_addon.await_args_list] == [MINE, MINE]
    assert entry_config_value(entry, CONF_MAINTENANCE_TOKEN) == (later_key if during_check == "new_key" else new_key)
    assert create.call_count == (during_check == "failed_proof")
    assert clear.call_count == (during_check == "unrelated_edit")

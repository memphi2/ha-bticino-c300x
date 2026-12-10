"""Page 0 renderer discovery, view-only configuration and verified touch pairing."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import sys
from pathlib import Path
from types import MappingProxyType, ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components import network
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.bticino_c300x.const import (
    CONF_HA_DASHBOARD_PAGE,
    CONF_MAINTENANCE_TOKEN,
    CONF_STATION_ID,
    DOMAIN,
)
from tests.test_ha_dashboard_page import ON, _entry, _options_flow, _shown, _step

ROOT = Path(__file__).resolve().parents[1]
SLUG = "a0d7b954_c300x_dashboard"
HOST = "192.0.2.10"
PROJECT = "https://github.com/memphi2/ha-c300x-dashboard"
VIEW_ONLY = {"enabled": True, "stream_url": f"rtsp://{HOST}:8564/dash", "still_url": f"http://{HOST}:8565/still"}
MANAGED_TOUCH = f"https://{HOST}:18566/touch"


class _NotReady(Exception):
    pass


class _SupervisorError(Exception):
    pass


class _Supervisor:
    def __init__(self, addons: list[dict[str, Any]], infos: dict[str, Any]):
        self.addons_list = addons
        self.infos = infos
        self.asked: list[str] = []
        self.sources: dict[str, str] = {"f2ff750e": PROJECT}

    def module(self) -> ModuleType:
        module = ModuleType("homeassistant.components.hassio")
        module.HassioNotReadyError = _NotReady  # type: ignore[attr-defined]
        module.SupervisorError = _SupervisorError  # type: ignore[attr-defined]
        module.get_addons_list = self.get_addons_list  # type: ignore[attr-defined]
        module.get_supervisor_client = lambda _hass: SimpleNamespace(  # type: ignore[attr-defined]
            addons=SimpleNamespace(addon_info=self.addon_info), store=SimpleNamespace(repository_info=self.repository_info),
        )
        return module

    def get_addons_list(self, _hass: Any) -> list[dict[str, Any]]:
        if isinstance(self.addons_list, Exception):
            raise self.addons_list
        return self.addons_list

    async def addon_info(self, slug: str) -> Any:
        self.asked.append(slug)
        info = self.infos[slug]
        if isinstance(info, Exception):
            raise info
        state = next(addon["state"] for addon in self.addons_list if addon["slug"] == slug)
        return SimpleNamespace(name=info.get("name", "C300X Dashboard Renderer"), options=info.get("options", {}),
                               state=info.get("state", state),
                               schema=info.get("schema", []),
                               url=info.get("url", PROJECT), repository=slug.split("_", 1)[0],
                               network=info.get("network", {"8564/tcp": 8564, "8565/tcp": 8565, "8566/tcp": 18566}))

    async def repository_info(self, slug: str) -> Any:
        return SimpleNamespace(slug=slug, source=self.sources.get(slug, "https://example.org/foreign"))


@pytest.fixture
def supervisor(monkeypatch):
    """Home Assistant under the Supervisor with the renderer add-on installed and started."""

    state = _Supervisor(
        [{"slug": "core_mosquitto", "state": "started"}, {"slug": SLUG, "state": "started"}],
        {SLUG: {"options": {"rtsp_path": "dash", "touch_enabled": True}}},
    )
    targets: list[Any] = []

    async def source_ip(_hass, target_ip=None):
        targets.append(target_ip)
        return HOST

    monkeypatch.setitem(sys.modules, "homeassistant.components.hassio", state.module())
    monkeypatch.setattr(network, "async_get_source_ip", source_ip)
    state.targets = targets  # type: ignore[attr-defined]
    return state


def _flow(entry: Any, hassio: bool = True) -> Any:
    flow = _options_flow(entry)
    flow.hass.config_entries.async_get_entry = lambda eid: entry if eid == entry.entry_id else None
    flow.hass.config = SimpleNamespace(components={"hassio"} if hassio else set())
    return flow


def _open(entry: Any, hassio: bool = True) -> tuple[Any, dict[str, Any]]:
    flow = _flow(entry, hassio)
    _step(flow, "dashboard_page_list")
    return flow, _step(flow, "ha_dashboard_page")


def test_the_form_opens_with_the_addresses_of_the_installed_add_on(supervisor):
    entry = _entry()
    flow, form = _open(entry)
    assert form["step_id"] == "ha_dashboard_page_renderer"
    assert form["description_placeholders"] == {"addon": "C300X Dashboard Renderer", "host": HOST}
    assert _shown(form) == {
        "enabled": False,
        "stream_url": f"rtsp://{HOST}:8564/dash",
        "still_url": f"http://{HOST}:8565/still",
        "touch_url": None,
    }
    # The address on the route to the station, which the station can reach.
    assert supervisor.targets == ["192.0.2.20"] and supervisor.asked == [SLUG]
    # Switched on and sent, it is saved like a typed page.
    result = _step(flow, "ha_dashboard_page_renderer", {**_shown(form), "enabled": True})
    assert result["step_id"] == "dashboard_page_list"
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == {
        "enabled": True,
        "stream_url": f"rtsp://{HOST}:8564/dash",
        "still_url": f"http://{HOST}:8565/still",
    }


def test_an_error_shows_the_add_on_form_again(supervisor):
    flow, form = _open(_entry())
    sent = {**_shown(form), "enabled": True, "still_url": ""}
    refused = _step(flow, "ha_dashboard_page_renderer", sent)
    assert (refused["step_id"], refused["errors"]) == ("ha_dashboard_page_renderer", {"still_url": "ha_dashboard_address_missing"})
    assert refused["description_placeholders"] == {"addon": "C300X Dashboard Renderer", "host": HOST}


def test_the_add_ons_options_and_ports_make_the_addresses(supervisor):
    supervisor.infos[SLUG] = {"name": "Dashboard", "options": {"rtsp_path": "home-1", "touch_enabled": False},
                              "network": {"8564/tcp": 18564, "8565/tcp": 18565}}
    form = _open(_entry())[1]
    assert _shown(form) == {"enabled": False, "stream_url": f"rtsp://{HOST}:18564/home-1",
                            "still_url": f"http://{HOST}:18565/still", "touch_url": None}
    assert form["description_placeholders"]["addon"] == "Dashboard"
    # A path the add-on would not take is its default.
    supervisor.infos[SLUG] = {"options": {"rtsp_path": "a/b"}}
    assert _shown(_open(_entry())[1])["stream_url"] == f"rtsp://{HOST}:8564/dash"


def test_an_unrelated_add_on_does_not_overwrite_a_saved_page(supervisor):
    saved = {**ON, "touch_url": "https://192.0.2.30:8566/touch"}
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: saved})
    assert _shown(_open(entry)[1]) == saved


def test_secure_renderer_needs_no_plain_still_port(supervisor):
    from custom_components.bticino_c300x.ha_dashboard_renderer import renderer_addresses

    info = SimpleNamespace(network={"8565/tcp": None, "8566/tcp": 8566, "8567/tcp": 8567},
                           options={"touch_enabled": True}, schema=[{"name": "media_psk"}])
    assert renderer_addresses(HOST, info)["still_url"] == f"https://{HOST}:8567/still"
    info.schema = []
    assert renderer_addresses(HOST, info) == {}


def test_saved_plain_picture_pair_can_discover_its_secure_renderer(supervisor):
    identity = "c300x-001122334455"
    supervisor.sources[SLUG.split("_", 1)[0]] = PROJECT
    info = supervisor.infos[SLUG]
    info["schema"] = [{"name": "touch_psk"}, {"name": "media_psk"}]
    info["network"] = {"8564/tcp": 8564, "8565/tcp": 8565, "8566/tcp": 18566, "8567/tcp": 18567}
    info["options"]["touch_station"] = identity
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: VIEW_ONLY.copy()})
    entry.data[CONF_STATION_ID] = identity
    assert _shown(_open(entry)[1]) == {
        "enabled": True, "stream_url": f"rtsps://{HOST}:8564/dash",
        "still_url": f"https://{HOST}:18567/still", "touch_url": MANAGED_TOUCH,
    }
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == VIEW_ONLY
    info["options"]["touch_station"] = "c300x-000000000001"
    assert _shown(_open(entry)[1])["stream_url"] == VIEW_ONLY["stream_url"]


def test_reopen_clear_and_confirm_managed_touch_in_ha_options_flow(supervisor, monkeypatch, tmp_path):
    identity = "c300x-001122334455"
    supervisor.sources[SLUG.split("_", 1)[0]] = PROJECT
    info = supervisor.infos[SLUG]
    info["schema"] = [{"name": "touch_psk"}]
    module = sys.modules["homeassistant.components.hassio"]
    addons = module.get_supervisor_client(None).addons

    def set_options(slug, payload):
        assert slug == SLUG
        info["options"] = payload.config

    addons.set_addon_options = AsyncMock(side_effect=set_options)
    addons.restart_addon = AsyncMock()
    monkeypatch.setattr(module, "get_supervisor_client", lambda _: SimpleNamespace(addons=addons, store=supervisor))
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    check = AsyncMock(side_effect=[RuntimeError("monitor could not confirm"), None])

    async def run():
        (tmp_path / "custom_components").symlink_to(ROOT / "custom_components", target_is_directory=True)
        hass = core.HomeAssistant(str(tmp_path))
        hass.config.skip_pip = True
        loader.async_setup(hass)
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await bootstrap.async_load_base_functionality(hass)
        try:
            integration = await loader.async_get_integration(hass, DOMAIN)
            await integration.async_get_platform("config_flow")
            hass.config.components.add("hassio")
            stored = _entry(**{CONF_HA_DASHBOARD_PAGE: VIEW_ONLY.copy()})
            entry = config_entries.ConfigEntry(
                version=1, minor_version=1, domain=DOMAIN, title="Station", source="user",
                data={**stored.data, CONF_STATION_ID: identity, CONF_MAINTENANCE_TOKEN: "a" * 64},
                options=stored.options, unique_id=identity, discovery_keys=MappingProxyType({}), subentries_data=None,
            )
            hass.config_entries._entries[entry.entry_id] = entry
            entry.runtime_data = stored.runtime_data
            entry.runtime_data.api = SimpleNamespace(async_check_dashboard_touch=check)
            entry.add_update_listener(AsyncMock())
            manager = hass.config_entries.options
            before = entry.options
            form = await manager.async_init(entry.entry_id)
            flow_id = form["flow_id"]
            for step in ("display", "dashboard_page_list", "ha_dashboard_page"):
                form = await manager.async_configure(flow_id, {"next_step_id": step})
            assert form["step_id"] == "ha_dashboard_page_renderer"
            assert _shown(form) == {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}
            assert entry.options is before and entry.options[CONF_HA_DASHBOARD_PAGE] == VIEW_ONLY
            # HA omits a cleared optional field, even when it had a suggestion.
            saved = await manager.async_configure(flow_id, VIEW_ONLY.copy())
            assert saved["step_id"] == "dashboard_page_list"
            assert entry.options[CONF_HA_DASHBOARD_PAGE] == VIEW_ONLY
            addons.set_addon_options.assert_not_awaited()
            addons.restart_addon.assert_not_awaited()
            check.assert_not_awaited()

            form = await manager.async_configure(flow_id, {"next_step_id": "ha_dashboard_page"})
            values = _shown(form)
            refused = await manager.async_configure(flow_id, values)
            assert refused["errors"] == {"base": "dashboard_pair_failed"}
            assert entry.options[CONF_HA_DASHBOARD_PAGE] == VIEW_ONLY
            assert "touch_station" not in info["options"]
            saved = await manager.async_configure(flow_id, values)
            assert saved["step_id"] == "dashboard_page_list"
            assert entry.options[CONF_HA_DASHBOARD_PAGE] == {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}
            assert info["options"]["touch_station"] == identity
            assert [call.args[0] for call in check.await_args_list] == [MANAGED_TOUCH, MANAGED_TOUCH]
            form = await manager.async_configure(flow_id, {"next_step_id": "ha_dashboard_page"})
            assert _shown(form) == {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}
            assert (await manager.async_configure(flow_id, VIEW_ONLY.copy()))["step_id"] == "dashboard_page_list"
            assert entry.options[CONF_HA_DASHBOARD_PAGE] == VIEW_ONLY
            assert check.await_count == 2
            form = await manager.async_configure(flow_id, {"next_step_id": "ha_dashboard_page"})
            assert _shown(form)["touch_url"] == MANAGED_TOUCH
            assert entry.options[CONF_HA_DASHBOARD_PAGE] == VIEW_ONLY
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


@pytest.mark.parametrize(("page", "options", "state", "source"), [
    ({}, {"touch_station": "c300x-abcdef123456"}, "started", PROJECT),
    ({}, {"width": 1280}, "started", PROJECT),
    ({}, {"touch_enabled": False}, "started", PROJECT),
    ({}, {}, "stopped", PROJECT),
    ({}, {}, "started", PROJECT + "-other"),
    ({"stream_url": f"rtsp://{HOST}:8564/custom"}, {}, "started", PROJECT),
    ({"still_url": f"http://{HOST}:8565/custom"}, {}, "started", PROJECT),
], ids=["foreign_owner", "wrong_geometry", "touch_disabled", "stale_started_list", "foreign_repo",
        "custom_stream", "custom_still"])
def test_view_only_page_never_suggests_unsuitable_touch(supervisor, page, options, state, source):
    supervisor.sources[SLUG.split("_", 1)[0]] = source
    supervisor.infos[SLUG] = {"options": {"touch_enabled": True, **options}, "state": state,
                              "schema": [{"name": "touch_psk"}]}
    saved = {**VIEW_ONLY, **page}
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: saved.copy()})
    entry.data[CONF_STATION_ID] = "c300x-001122334455"
    assert _shown(_open(entry)[1]) == {**saved, "touch_url": None}
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == saved


@pytest.mark.parametrize("missing", ["stream_url", "still_url", "touch_schema", "touch_port"])
def test_adding_touch_requires_the_complete_view_and_a_pairable_renderer(supervisor, missing):
    supervisor.sources[SLUG.split("_", 1)[0]] = PROJECT
    info = supervisor.infos[SLUG]
    info["schema"] = [] if missing == "touch_schema" else [{"name": "touch_psk"}]
    if missing == "touch_port":
        info["network"] = {"8564/tcp": 8564, "8565/tcp": 8565}
    saved = {k: v for k, v in VIEW_ONLY.items() if k != missing}
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: saved.copy()})
    assert _shown(_open(entry)[1]) == {**VIEW_ONLY, "touch_url": None}
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == saved


@pytest.mark.parametrize("operation", ["saved", "view_only", "save", "restore", "station", "ambiguous"])
def test_multiple_installed_renderers_use_the_page_and_station(supervisor, monkeypatch, operation):
    from custom_components.bticino_c300x import (
        dashboard_pairing,
        reinstall_dashboard_touch,
    )

    identity = "c300x-001122334455"
    first, second = "local_c300x_dashboard", "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"} for slug in (first, second)]
    for slug, base in ((first, 10000), (second, 20000)):
        supervisor.infos[slug] = {
            "options": {"touch_enabled": True},
            "schema": [{"name": "touch_psk"}],
            "network": {f"{port}/tcp": base + port for port in (8564, 8565, 8566)},
        }
    saved = {"enabled": True, "stream_url": f"rtsp://{HOST}:28564/dash",
             "still_url": f"http://{HOST}:28565/still", "touch_url": f"https://{HOST}:28566/touch"}
    if operation == "view_only":
        saved.pop("touch_url")
    entry = _entry()
    entry.data.update({CONF_STATION_ID: identity, CONF_MAINTENANCE_TOKEN: "a" * 64})
    if operation in ("saved", "view_only", "restore"):
        entry.options[CONF_HA_DASHBOARD_PAGE] = saved.copy()
    if operation in ("station", "restore"):
        supervisor.infos[second]["options"]["touch_station"] = identity
    pair = AsyncMock()
    monkeypatch.setattr(dashboard_pairing, "configure_touch", pair)
    if operation == "restore":
        hass = _flow(entry).hass
        hass.config_entries.async_get_entry = Mock(return_value=entry)
        monkeypatch.setattr("homeassistant.helpers.aiohttp_client.async_get_clientsession", Mock())
        asyncio.run(reinstall_dashboard_touch.async_restore_touch(hass, entry, "a" * 64, install_verified=True))
    else:
        flow, form = _open(entry)
        if operation != "save":
            shown = _shown(form)
            if operation == "ambiguous":
                assert form["step_id"] == "ha_dashboard_page"
                assert not any(shown.values())
            else:
                assert shown == {**saved, "enabled": operation != "station", "touch_url": f"https://{HOST}:28566/touch"}
                if operation == "view_only":
                    assert entry.options[CONF_HA_DASHBOARD_PAGE] == saved
            pair.assert_not_awaited()
            return
        entry.runtime_data.api = AsyncMock()
        assert _step(flow, form["step_id"], saved)["step_id"] == "dashboard_page_list"
    pair.assert_awaited_once()
    target = pair.await_args.args[1]
    assert target.identity == identity and target.addon.slug == second


@pytest.mark.parametrize("availability", ["stopped", "missing_touch_port", "info_unavailable", "mismatched_touch"])
def test_unavailable_renderer_keeps_saved_touch_until_explicitly_cleared(supervisor, availability):
    slug = "f2ff750e_c300x_dashboard"
    saved = {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: saved.copy()})
    supervisor.addons_list = [{"slug": slug, "state": "stopped" if availability == "stopped" else "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True}}
    if availability == "missing_touch_port":
        supervisor.infos[slug]["network"] = {"8564/tcp": 8564, "8565/tcp": 8565}
    elif availability == "info_unavailable":
        supervisor.infos[slug] = _SupervisorError("updating")
    elif availability == "mismatched_touch":
        supervisor.infos[slug]["network"] = {"8564/tcp": 8564, "8565/tcp": 8565, "8566/tcp": 28566}

    flow, form = _open(entry)
    registry = flow.hass.data[ir.DATA_REGISTRY]
    values = _shown(form)
    assert values["touch_url"] == saved["touch_url"]
    refused = _step(flow, form["step_id"], values)
    assert refused["errors"] == {"touch_url": "dashboard_touch_unmanaged"}
    assert _shown(refused) == values
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == saved
    registry.async_delete.assert_not_called()

    values.pop("touch_url")  # HA omits an explicitly emptied optional field.
    assert _step(flow, form["step_id"], values)["step_id"] == "dashboard_page_list"
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == values
    registry.async_delete.assert_called_once()


def test_a_started_add_on_comes_before_a_stopped_one(supervisor):
    supervisor.addons_list = [{"slug": "local_c300x_dashboard", "state": "stopped"}, {"slug": SLUG, "state": "started"}]
    supervisor.infos["local_c300x_dashboard"] = {"options": {}}
    _open(_entry())
    assert supervisor.asked == [SLUG]


@pytest.mark.parametrize("suffix", [".git", "/", ".git/"])
def test_managed_touch_recognizes_the_installed_repository_source(supervisor, suffix):
    import hashlib

    source = PROJECT + suffix
    prefix = hashlib.sha1(source.encode(), usedforsecurity=False).hexdigest()[:8]
    slug = prefix + "_c300x_dashboard"
    supervisor.addons_list.append({"slug": slug, "state": "started"})
    supervisor.sources[prefix] = source
    supervisor.infos[slug] = {"options": {"touch_enabled": True}}
    # A same-name foreign repository also declares PROJECT as its homepage.
    # Only the Supervisor's install source identifies our managed renderer.
    assert _shown(_open(_entry())[1])["touch_url"] == f"https://{HOST}:18566/touch"


def test_wrong_repository_cannot_receive_touch_even_with_official_name_and_homepage(supervisor):
    slug = "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"url": PROJECT, "options": {"touch_enabled": True}}
    supervisor.sources["f2ff750e"] = PROJECT + "-other"
    assert _shown(_open(_entry())[1])["touch_url"] is None


@pytest.mark.parametrize(("size", "touch"), [
    ({}, True), ({"width": 800, "height": 480, "zoom": 1.5}, True),
    ({"width": 1280}, False), ({"height": 720}, False), ({"width": 400, "height": 240}, False),
])
def test_touch_needs_display_picture_coordinates_but_viewing_does_not(supervisor, size, touch):
    slug = "local_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True, **size}}
    entry = _entry()
    flow, form = _open(entry)
    values = {**_shown(form), "enabled": True}
    url = f"https://{HOST}:18566/touch"
    assert values["touch_url"] == (url if touch else None)
    if not touch:
        refused = _step(flow, form["step_id"], {**values, "touch_url": url})
        assert refused["errors"] == {"touch_url": "dashboard_touch_unmanaged"}
        assert CONF_HA_DASHBOARD_PAGE not in entry.options
    result = _step(flow, form["step_id"], {k: v for k, v in values.items() if k != "touch_url"})
    assert result["step_id"] == "dashboard_page_list"
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == {
        "enabled": True, "stream_url": f"rtsp://{HOST}:8564/dash", "still_url": f"http://{HOST}:8565/still",
    }


@pytest.mark.parametrize("route", ["station_lan", "unresolved", "conflicting"])
def test_hostname_uses_only_the_route_to_its_resolved_station_ipv4(supervisor, monkeypatch, route):
    entry = _entry()
    entry.data["agent_host"] = "station.local"
    stations = ["192.0.2.21", "192.0.2.22"]
    resolve = AsyncMock(return_value=[
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 0)) for ip in stations
    ], side_effect=socket.gaierror() if route == "unresolved" else None)
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)

    async def source_ip(_hass, target_ip=None):
        supervisor.targets.append(target_ip)
        if target_ip is None or (route == "conflicting" and target_ip == stations[1]):
            return "198.51.100.10"
        return HOST

    monkeypatch.setattr(network, "async_get_source_ip", source_ip)
    _, form = _open(entry)
    resolve.assert_awaited_once_with("station.local", None, family=socket.AF_INET, type=socket.SOCK_STREAM)
    assert supervisor.targets == ([] if route == "unresolved" else stations)
    assert _shown(form)["stream_url"] == (f"rtsp://{HOST}:8564/dash" if route == "station_lan" else None)


@pytest.mark.parametrize("case", ["no_supervisor", "no_add_on", "not_ready", "supervisor_error", "port_off",
                                  "no_address", "loopback"])
def test_without_a_usable_add_on_the_addresses_are_typed(supervisor, monkeypatch, case):
    hassio = case != "no_supervisor"
    if case == "no_add_on":
        supervisor.addons_list = [{"slug": "core_mosquitto", "state": "started"}]
    elif case == "not_ready":
        supervisor.addons_list = _NotReady()
    elif case == "supervisor_error":
        supervisor.infos[SLUG] = _SupervisorError("boom")
    elif case == "port_off":
        supervisor.infos[SLUG] = {"network": {"8564/tcp": None, "8565/tcp": 8565, "8566/tcp": 18566}}
    elif case in ("no_address", "loopback"):
        async def source_ip(_hass, target_ip=None):
            if case == "no_address":
                raise HomeAssistantError("no address")
            return "127.0.0.1"

        monkeypatch.setattr(network, "async_get_source_ip", source_ip)
    form = _open(_entry(), hassio)[1]
    assert form["step_id"] == "ha_dashboard_page"
    assert form["description_placeholders"] == {}
    assert _shown(form) == {"enabled": False, "stream_url": None, "still_url": None, "touch_url": None}


def test_every_language_distinguishes_standalone_viewing_from_renderer_app_touch():
    base = ROOT / "custom_components" / "bticino_c300x"
    empty_field = {"strings": "empty", "en": "empty", "de": "leer", "es": "vacío", "fr": "vide", "it": "vuoto"}
    for path in (base / "strings.json", *sorted((base / "translations").glob("*.json"))):
        steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
        manual, renderer = steps["ha_dashboard_page"], steps["ha_dashboard_page_renderer"]
        assert "C300X Dashboard Renderer" in manual["description"], path.name
        assert "Supervisor" in manual["description"], path.name
        assert "{addon}" in renderer["description"] and "{host}" in renderer["description"], path.name
        assert "{" not in manual["description"], path.name
        assert renderer["title"] == manual["title"], path.name
        assert renderer["data"] == manual["data"], path.name
        assert renderer["data_description"].keys() == manual["data_description"].keys(), path.name
        manual_touch = manual["data_description"]["touch_url"]
        app_touch = renderer["data_description"]["touch_url"]
        assert empty_field[path.stem] in manual_touch.lower(), path.name
        assert manual_touch != app_touch and "HTTPS" in app_touch, path.name
        assert "C300X Dashboard Renderer" in steps["dashboard_page_list"]["menu_option_descriptions"]["ha_dashboard_page"]


def test_the_manifest_names_the_integrations_it_reads():
    manifest = json.loads((ROOT / "custom_components" / "bticino_c300x" / "manifest.json").read_text())
    assert "network" in manifest["dependencies"] and "hassio" in manifest["after_dependencies"]

@pytest.mark.parametrize("outcome", ["ok", "missing", "unreachable"])
def test_managed_page_saves_only_after_monitor_confirmation(supervisor, monkeypatch, outcome):
    from unittest.mock import AsyncMock

    from custom_components.bticino_c300x import dashboard_pairing

    slug = "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True}}
    entry = _entry()
    entry.unique_id = "c300x-001122334455"
    probe = AsyncMock(side_effect=RuntimeError() if outcome == "unreachable" else None)
    entry.runtime_data.api = SimpleNamespace(async_check_dashboard_touch=probe)
    configure = AsyncMock(side_effect=RuntimeError() if outcome != "ok" else None)
    monkeypatch.setattr(dashboard_pairing, "configure_touch", configure)
    flow, form = _open(entry)
    configure.assert_not_awaited()
    result = _step(flow, "ha_dashboard_page_renderer", {**_shown(form), "enabled": True})
    configure.assert_awaited_once()
    if outcome == "ok":
        assert result["step_id"] == "dashboard_page_list"
        assert "paired_renderer" not in entry.options[CONF_HA_DASHBOARD_PAGE]
    else:
        assert result["step_id"] == "ha_dashboard_page_renderer"
        assert result["errors"]["base"] == "dashboard_pair_failed"


@pytest.mark.parametrize(("failure", "expected"), [
    ("StationAgentNeedsUpdate", "dashboard_agent_update"),
    ("MediaDowngrade", "dashboard_media_downgrade"),
])
def test_encrypted_media_refusals_say_what_to_do(supervisor, monkeypatch, failure, expected):
    from unittest.mock import AsyncMock

    from custom_components.bticino_c300x import dashboard_pairing

    slug = "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True}}
    entry = _entry()
    entry.unique_id = "c300x-001122334455"
    entry.runtime_data.api = SimpleNamespace(async_check_dashboard_touch=AsyncMock())
    monkeypatch.setattr(dashboard_pairing, "configure_touch", AsyncMock(side_effect=getattr(dashboard_pairing, failure)()))
    flow, form = _open(entry)
    result = _step(flow, "ha_dashboard_page_renderer", {**_shown(form), "enabled": True})
    assert result["step_id"] == "ha_dashboard_page_renderer"
    assert result["errors"] == {"base": expected}
    assert CONF_HA_DASHBOARD_PAGE not in entry.options


@pytest.mark.parametrize(("cause", "expected"), [
    ("assigned", "dashboard_touch_assigned"),
    ("no_key", "dashboard_touch_credential"),
    ("old_app", "dashboard_touch_update"),
])
def test_pairing_refusal_shows_its_own_form_error_without_logging_credentials(supervisor, monkeypatch, caplog, cause, expected):
    from unittest.mock import AsyncMock

    slug = "f2ff750e_c300x_dashboard"
    secret = "test-only-private-renderer-credential"
    admin = "test-only-private-station-maintenance-credential"
    options = {"touch_enabled": True, "touch_psk": secret}
    if cause == "assigned":
        options["touch_station"] = "c300x-abcdef123456"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": options, "schema": [] if cause == "old_app" else [{"name": "touch_psk"}]}
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    entry = _entry()
    entry.data[CONF_STATION_ID] = "c300x-001122334455"
    if cause != "no_key":
        entry.data[CONF_MAINTENANCE_TOKEN] = admin
    entry.runtime_data.api = AsyncMock()
    caplog.set_level(logging.DEBUG)
    flow, form = _open(entry)
    values = {**_shown(form), "enabled": True}
    if cause == "assigned":
        # A foreign assignment is not suggested, but explicit pairing explains the refusal.
        assert not _shown(form)["touch_url"]
        values.update(stream_url=f"rtsp://{HOST}:8564/dash", still_url=f"http://{HOST}:8565/still",
                      touch_url=f"https://{HOST}:18566/touch")
    refused = _step(flow, form["step_id"], values)
    assert refused["step_id"] == form["step_id"]
    assert refused["errors"] == {"base": expected}
    assert _shown(refused) == values
    assert CONF_HA_DASHBOARD_PAGE not in entry.options
    flow.hass.data[ir.DATA_REGISTRY].async_delete.assert_not_called()
    entry.runtime_data.api.async_check_dashboard_touch.assert_not_awaited()
    assert expected in caplog.text
    assert secret not in caplog.text and admin not in caplog.text


@pytest.mark.parametrize("change", ["stopped", "uninstalled", "custom_stream", "custom_touch"])
def test_changed_renderer_never_saves_unconfirmed_touch(supervisor, change):
    slug = "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True}}
    entry = _entry()
    flow, form = _open(entry)
    values = {**_shown(form), "enabled": True}
    if change == "uninstalled":
        supervisor.addons_list = []
    elif change == "stopped":
        supervisor.addons_list[0]["state"] = "stopped"
    elif change == "custom_stream":
        values["stream_url"] += "-other"
    else:
        values["touch_url"] = "https://192.0.2.90:8566/touch"
    result = _step(flow, "ha_dashboard_page_renderer", values)
    assert result["errors"] == {"touch_url": "dashboard_touch_unmanaged"}
    assert CONF_HA_DASHBOARD_PAGE not in entry.options


IDENTITY = "c300x-001122334455"


def test_a_renderer_owned_by_another_monitor_is_named_instead_of_an_empty_form(supervisor):
    from custom_components.bticino_c300x.const import CONF_STATION_ID

    slug = "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True, "touch_station": "c300x-abcdef123456"}}
    entry = _entry()
    entry.data[CONF_STATION_ID] = IDENTITY
    _flow_unused, form = _open(entry)
    assert form["step_id"] == "ha_dashboard_page_foreign"
    assert form["description_placeholders"] == {"addon": "C300X Dashboard Renderer"}
    assert _shown(form) == {"enabled": False, "stream_url": None, "still_url": None, "touch_url": None}


@pytest.mark.parametrize("enabled", [False, True])
def test_leaving_touch_gives_the_renderer_back(supervisor, monkeypatch, enabled):
    from custom_components.bticino_c300x.const import CONF_STATION_ID

    slug = "f2ff750e_c300x_dashboard"
    paired = {"touch_enabled": True, "touch_station": IDENTITY, "touch_psk": "x" * 64}
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": dict(paired), "schema": [{"name": "touch_psk"}]}
    module = sys.modules["homeassistant.components.hassio"]
    addons = module.get_supervisor_client(None).addons
    addons.set_addon_options = AsyncMock(side_effect=lambda _slug, payload: supervisor.infos[slug].update(options=payload.config))
    addons.restart_addon = AsyncMock()
    monkeypatch.setattr(module, "get_supervisor_client", lambda _: SimpleNamespace(addons=addons, store=supervisor))
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}})
    entry.data[CONF_STATION_ID] = IDENTITY
    flow = _flow(entry)
    _step(flow, "dashboard_page_list")
    form = _step(flow, "ha_dashboard_page")
    assert form["step_id"] == "ha_dashboard_page_renderer"
    result = _step(flow, "ha_dashboard_page_renderer", {**VIEW_ONLY, "enabled": enabled})
    assert result["step_id"] == "dashboard_page_list"
    addons.restart_addon.assert_awaited_once_with(slug)
    assert supervisor.infos[slug]["options"] == {"touch_enabled": True}


def test_disabling_display_patch_releases_renderer(monkeypatch):
    release = AsyncMock()
    monkeypatch.setattr("custom_components.bticino_c300x.dashboard_pairing.release_owned_renderer", release)
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}})
    entry.data[CONF_STATION_ID] = IDENTITY
    flow = _flow(entry)
    result = _step(flow, "dashboard", {"device_ui_enabled": False})
    assert result["type"] == "menu"
    assert entry.options[CONF_HA_DASHBOARD_PAGE] == {"enabled": False}
    release.assert_awaited_once_with(flow.hass, IDENTITY)


def test_a_stopped_renderer_is_given_back_too(supervisor, monkeypatch):
    from custom_components.bticino_c300x.const import CONF_STATION_ID

    slug = "f2ff750e_c300x_dashboard"
    supervisor.addons_list = [{"slug": slug, "state": "started"}]
    supervisor.infos[slug] = {"options": {"touch_enabled": True, "touch_station": IDENTITY, "touch_psk": "x" * 64},
                              "schema": [{"name": "touch_psk"}]}
    module = sys.modules["homeassistant.components.hassio"]
    addons = module.get_supervisor_client(None).addons
    addons.set_addon_options = AsyncMock(side_effect=lambda _slug, payload: supervisor.infos[slug].update(options=payload.config))
    addons.restart_addon = AsyncMock()
    monkeypatch.setattr(module, "get_supervisor_client", lambda _: SimpleNamespace(addons=addons, store=supervisor))
    monkeypatch.setitem(sys.modules, "aiohasupervisor.models.addons", SimpleNamespace(AddonsOptions=SimpleNamespace))
    entry = _entry(**{CONF_HA_DASHBOARD_PAGE: {**VIEW_ONLY, "touch_url": MANAGED_TOUCH}})
    entry.data[CONF_STATION_ID] = IDENTITY
    flow = _flow(entry)
    _step(flow, "dashboard_page_list")
    form = _step(flow, "ha_dashboard_page")
    # The user stops the app, then turns Page 0 off.
    listed = supervisor.addons_list
    supervisor.addons_list = _NotReady()
    refused = _step(flow, form["step_id"], {**VIEW_ONLY, "enabled": False})
    assert refused["errors"] == {"base": "dashboard_release_failed"}
    assert entry.options[CONF_HA_DASHBOARD_PAGE]["touch_url"] == MANAGED_TOUCH
    addons.set_addon_options.assert_not_awaited()
    supervisor.addons_list = listed
    supervisor.addons_list[0]["state"] = "stopped"
    result = _step(flow, form["step_id"], {**VIEW_ONLY, "enabled": False})
    assert result["step_id"] == "dashboard_page_list"
    assert supervisor.infos[slug]["options"] == {"touch_enabled": True}
    addons.restart_addon.assert_not_awaited()

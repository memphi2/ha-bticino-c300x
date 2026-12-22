"""The system key setting survives display changes and can be removed."""

import asyncio
from http.client import HTTPConnection
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import qml_standins as standins
from native_build import station_agent
from test_native_agent_maintenance_jobs import lab as lab
from test_native_agent_maintenance_jobs import (
    maintenance_options as maintenance_options,
)
from test_native_agent_maintenance_jobs import response
from test_qml_patch_script import (
    ORIGINAL_EVENT_MANAGER,
    _run_qml_patch,
    _run_qml_patch_raw,
    _write_original_gui,
)

from custom_components.bticino_c300x.api import C300XAgentApi
from native_agent.test.smoke import (
    CallbackServer,
    api_post,
    callback_url,
    managed_tcp_server,
)
from tests.test_config_flow_helpers import _options_flow


@pytest.fixture
def binary(request):
    if getattr(request, "param", None) == "C100X":
        return station_agent("C100X", "1.5.8", markers=("BtClass100",))
    return station_agent("C300X", "1.7.19")


@pytest.mark.parametrize("binary,supported", [("C300X", True), ("C100X", False)], indirect=["binary"])
def test_native_key_events(binary, lab, supported):
    caps = response(lab.request("/api/v1/capabilities"))
    assert caps["capabilities"]["star_key"] is supported
    topics = ["star_key.pressed", "star_key.released"]
    with managed_tcp_server(CallbackServer()) as server:
        api_post(lab.port, "/api/v1/events/subscriptions", {
            "callback_url": callback_url(server), "token": "star", "events": topics,
        }, expected_status=201)
        for edge in ("pressed", "released"):
            for headers, status in (({}, 403), ({"X-C300X-GUI": "star-v1"}, 200 if supported else 404)):
                conn = HTTPConnection("127.0.0.1", lab.ui_port, timeout=3)
                try:
                    conn.request("POST", "/ui/star-key/" + edge, headers=headers)
                    response(conn, status)
                finally:
                    conn.close()
        events = response(lab.request("/api/v1/events/recent"))["events"]
        assert [event["type"] for event in events] == (topics if supported else [])
        assert all(event["data"] == {} for event in events)


def test_native_policy(lab):
    path = "/api/v1/maintenance/qml-patch/actions/apply-core"
    payload = {"confirm": "apply_qml_core_patch"}
    lab.script('echo "{\\"ok\\":true,\\"action\\":\\"$1\\"}"\n')
    response(lab.request(path, {**payload, "suppress_star": "false"}), 400)
    for action, extra in (("core-apply", {}), ("star-suppress", {"suppress_star": True}),
                          ("star-default", {"suppress_star": False})):
        assert response(lab.request(path, {**payload, **extra}))["action"] == action


@pytest.mark.parametrize("enabled,confirmed", [(True, True), (False, True), (True, False)])
def test_star_key_option(enabled, confirmed):
    api = C300XAgentApi(Mock(), "http://station.invalid", "test", "maintenance")
    writes = []

    async def request(method, path, **kwargs):
        if method == "POST":
            assert path.endswith("/apply-core")
            writes.append(kwargs["json_data"])
        return {"ok": True, "core_patched": True, "gui_running": True,
                "star_suppressed": enabled if writes and confirmed else not enabled}

    api._request_json = request
    runtime = SimpleNamespace(api=api, agent_info={"model": "C300X"}, capabilities={})
    entry = SimpleNamespace(entry_id="monitor", data={}, options={}, runtime_data=runtime)
    flow = _options_flow(entry)
    assert "star_key" not in asyncio.run(flow.async_step_system_maintenance())["menu_options"]
    runtime.capabilities["star_key"] = True
    assert "star_key" in asyncio.run(flow.async_step_system_maintenance())["menu_options"]
    form = asyncio.run(flow.async_step_star_key())
    assert form["data_schema"]({}) == {"suppress": not enabled}
    asyncio.run(flow.async_step_star_key({"suppress": enabled}))
    assert not writes
    result = asyncio.run(flow.async_step_done())
    assert writes == [{"confirm": "apply_qml_core_patch", "suppress_star": enabled}]
    if confirmed:
        assert result["type"] == "create_entry"
    else:
        assert result["errors"]["base"] == "star_save_failed"


def test_star_key_core_and_restore(tmp_path):
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    page = gui / "EventManager.qml"
    original = ORIGINAL_EVENT_MANAGER

    def run(action):
        return _run_qml_patch(tmp_path, gui, tmp_path / "backups", action)

    assert run("core-apply")["star_suppressed"] is False
    assert run("star-suppress")["star_suppressed"] is True
    assert run("apply")["star_suppressed"] is True
    assert run("core-apply")["star_suppressed"] is True
    generated = page.read_text()
    for edge in ("true", "false"):
        assert generated.count(f"if (!c300xStar({edge})) return") == 1
    assert run("star-default")["star_suppressed"] is False
    assert run("restore")["star_suppressed"] is False
    run("core-restore")
    assert page.read_text() == original


_ONLY_THE_PRESS_LINE = standins.marked_row("EventManager.qml", """import QtQuick 1.1

Item {  @root

    Connections {
        target: onlySource
        onFirstOver: {  @call_end
            firstEnded()
        }
        onDown: {  @keys
            standInKeyDown()  @star_down
        }
        onUp: {  @keys
        }
    }
}
""")


@pytest.mark.parametrize("known_lines", ["no star lines", "only the press line"])
def test_missing_star_hook_rejects_suppression(tmp_path, known_lines):
    """The key is held back only on a page with both of its lines."""
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    page = gui / "EventManager.qml"
    original, rows = standins.EVENT_MANAGER_WITHOUT_STAR, ()
    if known_lines == "only the press line":
        original, row = _ONLY_THE_PRESS_LINE
        rows = (row,)
    page.write_text(original)
    tables = tmp_path / "tables"
    tables.mkdir()
    env = {"C300X_QML_PAGE_TABLE": str(standins.write_page_table(tables, *rows))}
    result = _run_qml_patch_raw(tmp_path, gui, tmp_path / "backups", "star-suppress", env_overrides=env)
    assert result.returncode != 0
    assert page.read_text() == original
    assert "Unknown original page" not in result.stderr

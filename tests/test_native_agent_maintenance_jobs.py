"""Bounded script execution through the native HTTP loop, without a device."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import select
import socket
import subprocess
import time
from dataclasses import dataclass, field
from http.client import HTTPConnection
from pathlib import Path

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import TOKEN, api_get, free_tcp_ports, wait_for_health

ROOT = Path(__file__).resolve().parents[1]
QML = "/api/v1/maintenance/qml-patch"
GUI = "/api/v1/maintenance/gui/actions/reload"
HEADERS = {"Authorization": "Bearer " + TOKEN,
           "X-Bticino-C300X-Maintenance-Token": "maintenance-token"}


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition did not become true"
        time.sleep(0.01)


@pytest.fixture(scope="module")
def binary(tmp_path_factory):
    return default_host_agent(tmp_path_factory)


@dataclass
class Lab:
    root: Path
    port: int
    ui_port: int
    process: subprocess.Popen
    connections: list[HTTPConnection] = field(default_factory=list)

    def script(self, body):
        path = self.root / "job.sh"
        # Written aside and renamed: a test that sees "started" reads the whole pid.
        path.write_text('#!/bin/sh\ncd "$(dirname "$0")" || exit 1\n'
                        'printf "%s" "$$" > started.tmp && mv started.tmp started\n' + body)
        path.chmod(0o700)

    def request(self, path=QML, payload=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=13)
        self.connections.append(conn)
        conn.request("GET" if payload is None else "POST", path,
                     body=None if payload is None else json.dumps(payload),
                     headers=HEADERS if headers is None else headers)
        return conn

    def started(self):
        wait_until(lambda: (self.root / "started").exists())

    def release(self):
        (self.root / "release").touch()


@pytest.fixture
def maintenance_options():
    return {}


@pytest.fixture
def agent_home_page_env():
    return "0"


@pytest.fixture
def lab(binary, tmp_path, maintenance_options, request):
    # Modules that import only lab have no agent_home_page_env fixture.
    try:
        agent_home_page_env = request.getfixturevalue("agent_home_page_env")
    except pytest.FixtureLookupError:
        agent_home_page_env = "0"
    port, ui_port, own = free_tcp_ports(3)
    config = {
        "listen": {"host": "127.0.0.1", "apiPort": port, "uiPort": ui_port},
        "api": {"token": TOKEN},
        "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
        "maintenance": {"enabled": True, "adminToken": "maintenance-token",
                        "qmlPatch": {"enabled": True, "script": str(tmp_path / "job.sh")},
                        "guiReload": {"enabled": True, "script": str(tmp_path / "job.sh")},
                        **maintenance_options},
        "activations": {"enabled": False, "autoDiscover": False},
        "events": {"udp": {"enabled": False}},
        "answeringMachine": {"messages": {"enabled": False}},
        "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
        "video": {"enabled": False}, "displayBridge": {"enabled": False},
        "mqtt": {"enabled": False}, "mdns": {"enabled": False},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    env = {**os.environ, "C300X_QML_DYNAMIC_HOME_PAGE": agent_home_page_env,
           "C300X_QML_DISPLAY_MODE": "renderer",
           "C300X_OVERLAY_STORE": str(tmp_path / "overlay-store"),
           "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
    with (tmp_path / "agent.log").open("w") as log:
        process = subprocess.Popen([str(binary), "--config", str(path)], cwd=tmp_path,
                                   stdout=log, stderr=log, env=env)
        lab = Lab(tmp_path, port, ui_port, process)
        try:
            wait_for_health(port)
            yield lab
        finally:
            for conn in lab.connections:
                conn.close()
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            assert process.returncode == 0, (tmp_path / "agent.log").read_text()


def response(conn, status=200):
    result = conn.getresponse()
    body = json.loads(result.read())
    assert result.status == status, body
    return body


@pytest.mark.parametrize("path,payload", [
    (QML, None),
    (QML + "/actions/apply", {"confirm": "apply_qml_patch", "dynamic_homepage": True}),
    (GUI, {"confirm": "reload_gui"}),
])
def test_slow_job_preserves_api_ui_auth_and_single_writer(lab, path, payload):
    lab.script('while [ ! -e release ]; do sleep 0.02; done\n'
               'printf \'{"ok":true,"changed_files":0,"dynamic":"%s"}\' "$C300X_QML_DYNAMIC_HOME_PAGE"\n')
    pending = lab.request(path, payload)
    lab.started()
    started = time.monotonic()
    assert api_get(lab.port, "/api/v1/health")["ok"]
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    assert time.monotonic() - started < 1
    assert response(lab.request(), 409)["error"] == "maintenance_busy"
    assert response(lab.request("/api/v1/device-user"), 409)["error"] == "maintenance_busy"
    assert response(lab.request(GUI, {"confirm": "reload_gui"}), 409)["error"] == "maintenance_busy"
    assert response(lab.request(GUI, {}, headers={"Authorization": "Bearer " + TOKEN}), 403)["error"] == "maintenance_unauthorized"
    assert response(lab.request(GUI, {}, headers={"X-Bticino-C300X-Maintenance-Token": "maintenance-token"}), 401)["error"] == "unauthorized"
    assert response(lab.request(headers={}), 401)["error"] == "unauthorized"
    lab.release()
    assert response(pending)["dynamic"] == ("1" if payload and payload.get("dynamic_homepage") else "0")
    assert response(lab.request())["ok"]


@pytest.mark.parametrize("body,status,expected", [
    ('printf \'{"ok":true,"changed_files":0}\'\n', 200, {"ok": True, "changed_files": 0}),
    ("exit 1\n", 502, {"ok": False, "available": False, "state": "script_failed"}),
    ("printf invalid\n", 502, {"ok": False, "available": False, "state": "invalid_script_response"}),
    ("while :; do printf 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx'; done\n", 502,
     {"ok": False, "available": False, "state": "script_failed"}),
])
def test_job_response_and_failure_cleanup(lab, body, status, expected):
    lab.script(body)
    assert response(lab.request(), status) == expected
    assert api_get(lab.port, "/api/v1/health")["ok"]
    # A timed-out/overfull process is reaped before another command may start.
    time.sleep(0.15)
    lab.script('printf \'{"ok":true,"changed_files":0}\'\n')
    assert response(lab.request())["ok"]


def test_monitor_accepts_all_home_assistant_events(lab):
    from custom_components.bticino_c300x.event_types import HA_EVENT_TYPES

    path = "/api/v1/events/subscriptions"
    names = list(HA_EVENT_TYPES)
    response(lab.request(path, {
        "callback_url": f"http://127.0.0.1:{free_tcp_ports(1)[0]}/callback",
        "events": names,
    }), 201)
    subscription, = response(lab.request(path))["subscriptions"]
    assert subscription["events"] == names


def test_subscription_duplicate_cannot_hide_a_new_event(lab):
    path = "/api/v1/events/subscriptions"
    callback = f"http://127.0.0.1:{free_tcp_ports(1)[0]}/callback"
    press = "doorbell.pressed"
    events = [press, "doorbell.view_requested"]
    for names, status in (([press, press], 201), (events, 201), (events[::-1], 200)):
        response(lab.request(path, {"callback_url": callback, "events": names}), status)
    subscription, = response(lab.request(path))["subscriptions"]
    assert subscription["events"] == events


def test_disconnect_keeps_one_job_and_does_not_reuse_its_client_fd(lab):
    lab.script('while [ ! -e release ]; do sleep 0.02; done\nprintf \'{"ok":true}\'\n')
    pending = lab.request()
    lab.started()
    pending.close()
    for _ in range(8):
        assert api_get(lab.port, "/api/v1/health")["agent"] == "native-c"
    assert response(lab.request(), 409)["error"] == "maintenance_busy"
    lab.release()
    time.sleep(0.2)
    assert response(lab.request())["ok"]


@pytest.mark.parametrize("path,payload", [(QML, None)])
def test_timeout_with_closed_stdout_does_not_block_and_reaps_child(lab, path, payload):
    lab.script("exec 1>&-\nexec sleep 30\n")
    pending = lab.request(path, payload)
    lab.started()
    pid = int((lab.root / "started").read_text())
    assert api_get(lab.port, "/api/v1/health")["ok"]
    expected = {"error": "reload_failed"} if path == GUI else {"state": "script_failed"}
    result = response(pending, 502)
    assert all(result[key] == value for key, value in expected.items())
    wait_until(lambda: not Path(f"/proc/{pid}").exists())
    lab.script('printf \'{"ok":true}\'\n')
    assert response(lab.request())["ok"]


def test_shutdown_kills_pending_script_without_waiting(lab):
    lab.script("exec sleep 30\n")
    lab.request()
    lab.started()
    pid = int((lab.root / "started").read_text())
    lab.process.terminate()
    assert lab.process.wait(timeout=2) == 0
    def child_has_exited():
        try:
            return Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z"
        except (FileNotFoundError, ProcessLookupError):
            return True

    wait_until(child_has_exited)


def test_completed_jobs_leave_no_fd_timer_or_write_churn(lab):
    lab.script('printf \'{"ok":true,"changed_files":0}\'\n')
    before = api_get(lab.port, "/api/v1/diagnostics")
    for _ in range(10):
        assert response(lab.request(QML + "/actions/apply", {"confirm": "apply_qml_patch"}))["ok"]
    after = api_get(lab.port, "/api/v1/diagnostics")
    assert after["open_fd_count"] == before["open_fd_count"]
    assert after["agent_write_count"] == before["agent_write_count"]
    time.sleep(0.3)
    idle = api_get(lab.port, "/api/v1/diagnostics")
    assert idle["loop_iterations"] - after["loop_iterations"] <= 3
    lab.script('printf \'{"ok":true,"changed_files":1}\'\n')
    assert response(lab.request(QML + "/actions/apply", {"confirm": "apply_qml_patch"}))["ok"]
    changed = api_get(lab.port, "/api/v1/diagnostics")
    assert changed["agent_write_count"] == before["agent_write_count"] + 1


def test_diagnostics_tell_how_long_after_boot_the_agent_started(lab):
    # A reboot test needs to see that the agent came up with this boot, not
    # from a later manual start. The monotonic clock counts from boot.
    diagnostics = api_get(lab.port, "/api/v1/diagnostics")
    host_uptime = float(Path("/proc/uptime").read_text().split()[0])
    started = diagnostics["agent_started_after_boot_seconds"]
    assert isinstance(started, int) and 0 <= started <= host_uptime
    assert abs(host_uptime - started - diagnostics["uptime_seconds"]) <= 3


def test_confirmation_and_missing_script_do_not_start_jobs(lab):
    assert response(lab.request(GUI, {}), 400)["error"] == "maintenance_confirmation_required"
    assert not (lab.root / "started").exists()
    assert response(lab.request(GUI, {"confirm": "reload_gui"}), 502)["error"] == "reload_script_missing"
    assert response(lab.request(), 502)["state"] == "script_missing"
    lab.script("printf ready\n")
    assert response(lab.request(GUI, {"confirm": "reload_gui"}))["action"] == "reload_gui"


@pytest.mark.parametrize("busy", ["api", "ui"])
def test_failed_listener_never_opens_recovery_script(lab, binary, busy):
    lab.script('printf "{}"\n')
    config = json.loads((lab.root / "config.json").read_text())
    free, = free_tcp_ports(1)
    config["listen"]["uiPort" if busy == "api" else "apiPort"] = free
    duplicate = lab.root / "duplicate.json"
    duplicate.write_text(json.dumps(config))
    # exec opens the script even if shutdown kills it before its first command.
    libc = ctypes.CDLL(None)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    assert fd >= 0
    try:
        assert libc.inotify_add_watch(fd, os.fsencode(lab.root / "job.sh"), 0x20) >= 0
        result = subprocess.run([binary, "--config", duplicate], capture_output=True, timeout=5)
        assert result.returncode == 2 and f"{busy}_bind_failed".encode() in result.stderr
        assert not select.select([fd], [], [], 0)[0], "failed start opened the recovery script"
    finally:
        os.close(fd)


def test_shutdown_keeps_listener_until_rollback_finishes(lab):
    lab.script("trap 'touch rolling; while [ ! -e release ]; do sleep 0.02; done; exit 130' TERM\n"
               "touch ready; while :; do sleep 0.02; done\n")
    lab.request(QML + "/actions/apply", {"confirm": "apply_qml_patch"})
    wait_until((lab.root / "ready").exists)
    lab.process.terminate()
    try:
        wait_until((lab.root / "rolling").exists)
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError) as err:
                probe.bind(("127.0.0.1", lab.port))
            assert err.value.errno == errno.EADDRINUSE
    finally:
        lab.release()
        assert lab.process.wait(timeout=3) == 0


@pytest.mark.parametrize("suffix,confirmation,action", [
    ("apply", "apply_qml_patch", "apply"),
    ("apply-core", "apply_qml_core_patch", "core-apply"),
    ("restore-core", "restore_qml_core_patch", "core-restore"),
    ("restore", "restore_qml_patch", "restore"),
])
def test_extracted_qml_routes_preserve_actions_and_confirmation(lab, suffix, confirmation, action):
    lab.script('printf \'{"action":"%s","changed_files":0,"dynamic":"%s","ui_port":%s}\' '
               '"$1" "$C300X_QML_DYNAMIC_HOME_PAGE" "$C300X_QML_UI_PORT"\n')
    path = QML + "/actions/" + suffix
    assert response(lab.request(path, {"confirm": "wrong"}), 400)["error"] == "maintenance_confirmation_required"
    assert not (lab.root / "started").exists()
    body = response(lab.request(path, {"confirm": confirmation,
                                      "dynamic_homepage": True, "dynamicHomepage": False}))
    assert body["action"] == action
    assert body["dynamic"] == "0"
    assert body["ui_port"] == lab.ui_port


@pytest.mark.parametrize("mode", ["qml", "app", "renderer", None])
def test_apply_passes_only_the_requested_display_mode(lab, mode):
    lab.script('printf \'{"display_mode":"%s","dynamic":"%s"}\' '
               '"${C300X_QML_DISPLAY_MODE-unset}" "$C300X_QML_DYNAMIC_HOME_PAGE"\n')
    payload = {"confirm": "apply_qml_patch"}
    if mode:
        payload.update(display_mode=mode, dynamic_homepage=True)
    assert response(lab.request(QML + "/actions/apply", payload)) == {
        "display_mode": mode or "unset", "dynamic": "1" if mode else "0",
    }
    assert response(lab.request())["display_mode"] == "unset"


@pytest.mark.parametrize("mode", [None, False, "", "QML", "app ", "rendererX", "qml\x00app"])
def test_invalid_display_mode_never_starts_the_patch(lab, mode):
    lab.script('printf "{}"\n')
    payload = {"confirm": "apply_qml_patch", "display_mode": mode}
    expected = "invalid_json" if mode == "qml\x00app" else "invalid_display_mode"
    assert response(lab.request(QML + "/actions/apply", payload), 400)["error"] == expected
    assert not (lab.root / "started").exists()


def test_duplicate_display_mode_never_starts_the_patch(lab):
    lab.script('printf "{}"\n')
    conn = HTTPConnection("127.0.0.1", lab.port, timeout=5)
    lab.connections.append(conn)
    conn.request("POST", QML + "/actions/apply", headers=HEADERS,
                 body='{"confirm":"apply_qml_patch","display_mode":"app","display_mode":"qml"}')
    assert response(conn, 400)["error"] == "invalid_display_mode"
    assert not (lab.root / "started").exists()


@pytest.mark.parametrize("agent_home_page_env", ["1"])
@pytest.mark.parametrize("payload,expected", [
    ({"dynamic_homepage": False}, "0"),
    ({"dynamicHomepage": False}, "0"),
    ({"dynamic_homepage": True}, "1"),
    ({}, "1"),
])
def test_apply_passes_the_home_page_layout_both_ways(
    agent_home_page_env, lab, payload, expected
):
    """Side by side (false) reaches the script too; without the field the
    script gets no setting from the request and keeps the device's layout."""

    lab.script('printf \'{"ok":true,"changed_files":0,"dynamic":"%s"}\' "$C300X_QML_DYNAMIC_HOME_PAGE"\n')
    body = response(lab.request(QML + "/actions/apply", {"confirm": "apply_qml_patch", **payload}))
    assert body["dynamic"] == expected


@pytest.mark.parametrize("path,payload", [
    (QML + "/", None), (QML, {}), (QML + "/actions/apply", None),
    (QML + "/actions/apply/extra", {"confirm": "apply_qml_patch"}), (GUI, None),
])
def test_extracted_routes_keep_exact_method_path_matching(lab, path, payload):
    lab.script('printf "{}"\n')
    assert response(lab.request(path, payload), 501)["error"] == "not_implemented"
    assert not (lab.root / "started").exists()

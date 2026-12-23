"""Exercise GUI-confirmed ringer control through the real native HTTP loop."""

from __future__ import annotations

import json
import socket
import socketserver
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import (
    TOKEN,
    CallbackServer,
    api_get,
    api_post,
    callback_url,
    free_tcp_ports,
    free_udp_port,
    managed_tcp_server,
    read_frame,
    send_udp_event,
    wait_for_health,
)

ROOT = Path(__file__).resolve().parents[1]
PATH = "/api/v1/ringer"
GUI_PATH = "/ui/ringer/next"


class DeviceHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        device = self.server
        assert isinstance(device, Device)
        self.request.settimeout(3)
        try:
            self.request.sendall(b"*#*1##")
            if read_frame(self.request) != "*99*0##":
                return
            self.request.sendall(b"*#*1##")
            while frame := read_frame(self.request):
                device.frames.append(frame)
                if frame == "*#8**33##":
                    if device.ringer_read_hook is not None:
                        device.ringer_read_hook()
                    reply = device.read_reply or f"*#8**33*{0 if device.muted else 1}##"
                elif frame.startswith("*#8**#33*"):
                    if device.write_reply != "*#*0##":
                        device.muted = frame == "*#8**#33*0##"
                    reply = device.write_reply
                elif frame == "*#8**41##":
                    reply = device.volume_read_reply or f"*#8**41*{device.volume * 10}##"
                elif frame.startswith("*#8**#41*"):
                    device.volume = int(frame.split("*")[-1][:-2]) // 10
                    reply = "*#*1##"
                else:
                    reply = "*#*0##"
                self.request.sendall(reply.encode())
        except OSError:
            return


class Device(socketserver.ThreadingTCPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), DeviceHandler)
        self.frames: list[str] = []
        self.muted = False
        self.volume = 3
        self.volume_read_reply: str | None = None
        self.write_reply = "*#*1##"
        self.read_reply: str | None = None
        self.ringer_read_hook: Callable[[], None] | None = None


@dataclass
class Lab:
    device: Device
    api_port: int
    ui_port: int
    udp_port: int
    connections: list[HTTPConnection] = field(default_factory=list)

    def request(
        self, port: int, path: str, *, payload: dict | None = None,
        headers: dict | None = None, method: str | None = None,
    ) -> HTTPConnection:
        conn = HTTPConnection("127.0.0.1", port, timeout=8)
        self.connections.append(conn)
        conn.request(method or ("POST" if payload is not None else "GET"), path,
                     body=json.dumps(payload) if payload is not None else None,
                     headers=headers or {})
        return conn

    def post(self, payload: dict) -> HTTPConnection:
        return self.request(self.api_port, PATH, payload=payload,
                            headers={"Authorization": "Bearer " + TOKEN})

    def next(self, completed: str = "", muted: bool | None = None, volume: int | None = None) -> HTTPConnection:
        path = GUI_PATH + "?volume_sync=1"
        if completed:
            path += f"&completed={completed}"
            if muted is not None:
                path += f"&muted={int(muted)}"
            if volume is not None:
                path += f"&volume={volume}"
        conn = self.request(self.ui_port, path, headers={"X-C300X-GUI": "ringer-v1"})
        # A later request on the same listener is a barrier, without sleeps.
        api_get(self.ui_port, "/ui/events/status", authorized=False)
        return conn


def response(conn: HTTPConnection, status: int = 200) -> dict:
    result = conn.getresponse()
    body = json.loads(result.read())
    assert result.status == status, body
    return body


@pytest.fixture(scope="module")
def ringer_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return default_host_agent(tmp_path_factory)


@pytest.fixture
def lab(ringer_binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Lab]:
    with managed_tcp_server(Device()) as device, managed_tcp_server(CallbackServer()) as callback:
        api, ui = free_tcp_ports(2)
        lab = Lab(device, api, ui, free_udp_port())
        config = {
            "listen": {"host": "127.0.0.1", "apiPort": lab.api_port, "uiPort": lab.ui_port},
            "api": {"token": TOKEN},
            "openwebnet": {"host": "127.0.0.1", "port": device.server_address[1], "timeoutMs": 300},
            "maintenance": {"enabled": False},
            "activations": {"enabled": False, "autoDiscover": False},
            "events": {"udp": {"enabled": True, "port": lab.udp_port}},
            "answeringMachine": {"messages": {"enabled": False}},
            "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
            "video": {"enabled": False}, "displayBridge": {"enabled": False},
            "mqtt": {"enabled": False}, "mdns": {"enabled": False},
        }
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config))
        with (tmp_path / "agent.log").open("w") as log:
            process = subprocess.Popen([str(ringer_binary), "--config", str(config_path)],
                                       stdout=log, stderr=log, cwd=tmp_path)
            try:
                wait_for_health(lab.api_port)
                if getattr(request, "param", True):
                    assert first_ringer_read(lab.api_port)["muted"] is False
                api_post(lab.api_port, "/api/v1/events/subscriptions", {
                    "callback_url": callback_url(callback), "token": "ringer-test-token",
                    "events": ["ringer.muted", "ringer.unmuted", "ringer.volume_changed"],
                }, expected_status=201)
                device.frames.clear()
                yield lab
            finally:
                for conn in lab.connections:
                    conn.close()
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def test_call_volumes_require_distinct_live_gui_readbacks(lab):
    outdoor, indoor = "outdoor_call_volume", "indoor_call_volume"

    def listen(levels, ack=""):
        conn = lab.request(lab.ui_port, GUI_PATH + "?" + levels + ack,
                           headers={"X-C300X-GUI": "ringer-v1"})
        api_get(lab.ui_port, "/ui/events/status", authorized=False)
        return conn

    gui = listen(f"{outdoor}=3&{indoor}=11")
    response(lab.post({indoor: 5}), 503)
    for bad in (True, 1.5, "2", -1, 11):
        response(lab.post({outdoor: bad}), 400)
    for mixed in ({indoor: 3}, {"muted": False}, {"volume": 4}):
        response(lab.post({outdoor: 2, **mixed}), 400)
    get = lab.request(lab.api_port, PATH, headers={"Authorization": "Bearer " + TOKEN})
    read = response(gui)
    assert read["call_volume"] == "read"
    gui = listen(f"{outdoor}=4&{indoor}=10", "&call_id=" + read["id"])
    result = response(get)
    assert result[outdoor] == 4 and result[indoor] == 10 and result["volume"] == 3
    get = lab.request(lab.api_port, PATH, headers={"Authorization": "Bearer " + TOKEN})
    read = response(gui)
    gui = listen(f"{outdoor}=10&{indoor}=10", "&call_id=" + read["id"])
    result = response(get)
    assert result[outdoor] == result[indoor] == 10 and result["volume"] == 3
    for key, value, status in ((outdoor, 0, 200), (indoor, 8, 502)):
        post = lab.post({key: value})
        command = response(gui)
        assert command["call_volume"] == key and command["value"] == value
        response(listen(f"{key}={value}", "&call_id=" + read["id"]), 409)
        gui = listen(f"{outdoor}=0&{indoor}=10", "&call_id=" + command["id"])
        reply = response(post, status)
        if status == 200:
            assert reply[key] == value
    get = lab.request(lab.api_port, PATH + "?call_volumes=1", headers={"Authorization": "Bearer " + TOKEN})
    read = response(gui)
    listen(f"{indoor}=6", "&call_id=" + read["id"])
    assert response(get) == {"ok": True, indoor: 6}
    assert lab.device.volume == 3 and not lab.device.muted


def first_ringer_read(api_port: int) -> dict[str, Any]:
    """The first read connects to the stand-in device within 300 ms; a busy machine may need another try."""

    deadline = time.monotonic() + 10
    while True:
        try:
            return api_get(api_port, PATH)
        except HTTPError as err:
            if err.code != 502 or time.monotonic() > deadline:
                raise
            time.sleep(0.2)


def test_no_gui_never_performs_half_a_write(lab: Lab) -> None:
    assert api_post(lab.api_port, PATH, {"muted": False}, expected_status=503)["error"] == "ringer_gui_unavailable"
    assert lab.device.frames == []


def test_picture_controls_use_gui_readback_without_affecting_mute(lab: Lab) -> None:
    path = "/api/v1/video/picture"
    headers = {"Authorization": "Bearer " + TOKEN}

    def listen(query: str = "") -> HTTPConnection:
        conn = lab.request(lab.ui_port, GUI_PATH + "?picture=1" + query, headers={"X-C300X-GUI": "ringer-v1"})
        api_get(lab.ui_port, "/ui/events/status", authorized=False)
        return conn

    response(lab.request(lab.api_port, path), 401)
    response(lab.request(lab.api_port, path, headers=headers), 503)
    gui = listen()
    for name in ("read", "brightness", "contrast", "saturation"):
        payload = None if name == "read" else {"control": name, "value": 60}
        pending = lab.request(lab.api_port, path, headers=headers, payload=payload)
        command = response(gui)
        assert command["picture"] == name and "muted" not in command
        gui = listen("&picture_id=" + command["id"] + "&brightness=60&contrast=60&saturation=60")
        assert response(pending) == {"ok": True, "brightness": 60, "contrast": 60, "saturation": 60}
    response(lab.request(lab.api_port, path, headers=headers, payload={"control": "brightness", "value": True}), 400)
    pending = lab.request(lab.api_port, path, headers=headers, payload={"control": "contrast", "value": 40})
    command = response(gui)
    listen("&picture_id=" + command["id"] + "&brightness=60&contrast=60&saturation=60")
    assert response(pending, 409)["error"] == "picture_not_applied"
    assert lab.device.frames == []


def test_picture_support_tracks_gui_protocol_not_call_state(lab: Lab) -> None:
    def assert_support(expected: bool) -> None:
        caps = api_get(lab.api_port, "/api/v1/capabilities")["capabilities"]
        status = api_get(lab.api_port, "/api/v1/video/doorbell/status")
        assert caps["camera_picture"]["supported"] is expected
        assert status["bridge"]["picture_controls_supported"] is expected
        assert status["window_available"] is False

    assert_support(False)
    gui = lab.request(lab.ui_port, GUI_PATH + "?picture=1", headers={"X-C300X-GUI": "ringer-v1"})
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    assert_support(True)
    # Even with no call, a read goes to the patched GUI. Its negative call-state
    # reply must not turn off the capability or require another capability probe.
    path = "/api/v1/video/picture"
    headers = {"Authorization": "Bearer " + TOKEN}
    pending = lab.request(lab.api_port, path, headers=headers)
    command = response(gui)
    assert_support(True)
    gui = lab.request(lab.ui_port, GUI_PATH + "?picture=1&picture_id=" + command["id"],
                      headers={"X-C300X-GUI": "ringer-v1"})
    assert response(pending, 409)["error"] == "picture_controls_unavailable"
    assert_support(True)
    gui.close()
    deadline = time.monotonic() + 2
    while api_get(lab.api_port, "/api/v1/diagnostics")["ringer_gui_ready"]:
        assert time.monotonic() < deadline
    assert_support(False)
    lab.next()  # Old core GUI reconnects without picture=1.
    assert_support(False)
    assert response(lab.request(lab.api_port, path, headers=headers), 503)["error"] == "picture_gui_unavailable"


def test_idle_gui_does_not_poll_write_or_wake_the_agent(lab: Lab) -> None:
    lab.next()
    before = api_get(lab.api_port, "/api/v1/diagnostics")
    assert before["ringer_gui_ready"] is True
    assert before["ringer_command_pending"] is False
    # The diagnostic request itself uses the bounded HTTP receive slot.
    assert 0 <= before["last_poll_timeout_ms"] <= 500
    # Well past the 500 ms receive deadline of the request above.
    time.sleep(1.0)
    after = api_get(lab.api_port, "/api/v1/diagnostics")
    turns = after["loop_iterations"] - before["loop_iterations"]
    events = after["poll_wakeups"] - before["poll_wakeups"]
    # Only this request may wake the loop, not the expired receive deadline:
    # every turn ended with an event, and the only new client is this request.
    # At least its accept and receive; a request split over two reads may add one.
    assert turns == events
    assert after["accepted_clients"] == before["accepted_clients"] + 1
    assert 2 <= turns <= 3
    assert after["agent_write_count"] == before["agent_write_count"]
    assert lab.device.frames == []


def test_mute_unmute_repeat_and_publish_confirmed_changes(lab: Lab) -> None:
    gui = lab.next()
    for muted in (True, False, True, False):
        post = lab.post({"muted": muted})
        command = response(gui)
        assert command["muted"] is muted
        assert len(command["id"]) == 32
        assert lab.device.frames == []
        # Model the device write made by the existing GUI state transition.
        lab.device.muted = muted
        gui = lab.next(command["id"], muted)
        send_udp_event(lab.udp_port, f"*#8**33*{0 if muted else 1}##")
        assert response(post)["muted"] is muted
        assert lab.device.frames == ["*#8**33##"]
        lab.device.frames.clear()
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["type"] for event in events] == ["ringer.muted", "ringer.unmuted"] * 2
    send_udp_event(lab.udp_port, "*#8**33*1##")
    assert api_get(lab.api_port, PATH)["muted"] is False
    assert len(api_get(lab.api_port, "/api/v1/events/recent")["events"]) == 4


def test_audio_state_priorities_are_not_overridden_by_raw_write(lab: Lab) -> None:
    gui = lab.next()
    lab.device.muted = True
    post = lab.post({"enabled": True})
    command = response(gui)
    lab.next(command["id"], False)
    assert response(post, 409)["error"] == "ringer_not_applied"
    assert lab.device.frames == ["*#8**33##"]
    assert lab.device.muted is True


@pytest.mark.parametrize("muted", [True, False])
def test_queued_gui_write_waits_for_device_event_then_readback(lab: Lab, muted: bool) -> None:
    lab.device.muted = not muted
    gui = lab.next()
    post = lab.post({"muted": muted})
    command = response(gui)
    next_gui = lab.next(command["id"], muted)
    assert lab.device.frames == []
    assert api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"] is True

    lab.device.muted = muted
    send_udp_event(lab.udp_port, f"*#8**33*{0 if muted else 1}##")
    assert response(post)["muted"] is muted
    assert lab.device.frames == ["*#8**33##"]
    assert api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"] is False
    assert next_gui.sock is not None


def test_device_event_before_gui_ack_does_not_complete_request(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    lab.device.muted = True
    send_udp_event(lab.udp_port, "*#8**33*0##")
    assert api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"] is True
    lab.next(command["id"], True)
    assert response(post)["muted"] is True
    assert lab.device.frames == ["*#8**33##"]


def test_matching_event_still_requires_confirmed_device_readback(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    lab.next(command["id"], True)
    # A stale notification is not proof of the current device value.
    send_udp_event(lab.udp_port, "*#8**33*0##")
    deadline = time.monotonic() + 2
    while not lab.device.frames and time.monotonic() < deadline:
        time.sleep(0.01)
    assert lab.device.frames == ["*#8**33##"]
    assert api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"] is True
    assert api_get(lab.api_port, "/api/v1/events/recent")["events"] == []
    lab.device.muted = True
    send_udp_event(lab.udp_port, "*#8**33*0##")
    assert response(post)["muted"] is True
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["type"] for event in events] == ["ringer.muted"]


@pytest.mark.parametrize("bad_ack", ["missing", "malformed", "wrong_id", "missing_muted", "invalid_muted", "long_id"])
def test_invalid_ack_cannot_complete_pending_command(lab: Lab, bad_ack: str) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    query = {
        "missing": "",
        "malformed": "?completed=x&muted=1",
        "wrong_id": "?completed=" + "0" * 32 + "&muted=1",
        "missing_muted": f"?completed={command['id']}",
        "invalid_muted": f"?completed={command['id']}&muted=true",
        "long_id": f"?completed={command['id']}extra&muted=1",
    }[bad_ack]
    conn = lab.request(lab.ui_port, GUI_PATH + query, headers={"X-C300X-GUI": "ringer-v1"})
    response(conn, 409 if bad_ack in {"missing", "wrong_id"} else 400)
    assert lab.device.frames == []
    lab.device.muted = True
    lab.next(command["id"], True)
    send_udp_event(lab.udp_port, "*#8**33*0##")
    assert response(post)["muted"] is True


@pytest.mark.parametrize("replayed_muted", [True, False])
def test_gui_ack_is_single_use_while_device_confirmation_is_pending(
    lab: Lab, replayed_muted: bool,
) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    next_gui = lab.next(command["id"], True)
    replay = response(lab.next(command["id"], replayed_muted), 409)
    assert lab.device.frames == []
    assert api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"] is True
    assert replay["error"] == "ringer_gui_stale_ack"

    lab.device.muted = True
    send_udp_event(lab.udp_port, "*#8**33*0##")
    assert response(post)["muted"] is True
    second_post = lab.post({"muted": False})
    second_command = response(next_gui)
    assert second_command["id"] != command["id"]
    lab.device.muted = False
    lab.next(second_command["id"], False)
    send_udp_event(lab.udp_port, "*#8**33*1##")
    assert response(second_post)["muted"] is False


def test_gui_mismatch_fails_without_device_write(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    lab.next(command["id"], False)
    assert response(post, 502)["error"] == "ringer_gui_not_applied"
    assert lab.device.frames == []


def test_timeout_and_late_ack_do_not_replay_command(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    assert response(post, 504)["error"] == "ringer_gui_timeout"
    assert response(lab.next(command["id"], True), 409)["error"] == "ringer_gui_stale_ack"
    assert lab.device.frames == []
    assert api_post(lab.api_port, PATH, {"muted": False}, expected_status=503)["error"] == "ringer_gui_unavailable"


def test_device_confirmation_timeout_preserves_next_gui_waiter(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    next_gui = lab.next(command["id"], True)
    assert response(post, 409)["error"] == "ringer_not_applied"
    assert response(lab.next(command["id"], True), 409)["error"] == "ringer_gui_stale_ack"
    assert lab.device.frames == ["*#8**33##"]

    next_post = lab.post({"muted": False})
    next_command = response(next_gui)
    lab.next(next_command["id"], False)
    assert response(next_post)["muted"] is False


def test_client_disconnect_after_gui_ack_preserves_next_gui_waiter(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    next_gui = lab.next(command["id"], True)
    assert post.sock is not None
    post.sock.shutdown(socket.SHUT_RDWR)
    post.close()
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    assert api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"] is False
    assert lab.device.frames == []

    next_post = lab.post({"muted": False})
    next_command = response(next_gui)
    lab.next(next_command["id"], False)
    assert response(next_post)["muted"] is False
    assert lab.device.frames == ["*#8**33##"]


def test_concurrent_write_cannot_replace_pending_request(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    assert api_post(lab.api_port, PATH, {"muted": False}, expected_status=409)["error"] == "ringer_gui_busy"
    lab.device.muted = True
    lab.next(command["id"], True)
    send_udp_event(lab.udp_port, "*#8**33*0##")
    assert response(post)["muted"] is True


@pytest.mark.parametrize("disconnected", ["gui", "client"])
def test_disconnect_discards_connection_and_pending_work(lab: Lab, disconnected: str) -> None:
    gui = lab.next()
    if disconnected == "gui":
        assert gui.sock is not None
        gui.sock.shutdown(socket.SHUT_RDWR)
        gui.close()
    else:
        post = lab.post({"muted": True})
        command = response(gui)
        assert post.sock is not None
        post.sock.shutdown(socket.SHUT_RDWR)
        post.close()
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    if disconnected == "client":
        response(lab.next(command["id"], True), 409)
    assert api_post(lab.api_port, PATH, {"muted": False}, expected_status=503)["error"] == "ringer_gui_unavailable"
    assert lab.device.frames == []


def test_duplicate_gui_waiter_cannot_steal_first_connection(lab: Lab) -> None:
    gui = lab.next()
    assert response(lab.next(), 409)["error"] == "ringer_gui_busy"
    post = lab.post({"muted": False})
    command = response(gui)
    lab.next(command["id"], False)
    assert response(post)["muted"] is False


def test_security_boundaries_and_validation(lab: Lab) -> None:
    response(lab.request(lab.api_port, PATH, payload={"muted": False}), 401)
    response(lab.request(lab.ui_port, GUI_PATH), 403)
    response(lab.request(lab.ui_port, GUI_PATH, method="OPTIONS"), 405)
    response(lab.request(lab.ui_port, GUI_PATH, payload={"muted": False}), 405)
    assert api_post(lab.api_port, PATH, {"muted": True, "volume": 11}, expected_status=400)["error"] == "invalid_ringer_volume"
    assert lab.device.frames == []


@pytest.mark.parametrize("reply", ["*#*0##", "*#*1##", "*#8**33*2##"])
def test_unconfirmed_hardware_does_not_report_success(lab: Lab, reply: str) -> None:
    gui = lab.next()
    post = lab.post({"muted": False})
    command = response(gui)
    lab.device.read_reply = reply
    lab.next(command["id"], False)
    assert response(post, 502)["error"] == "ringer_readback_failed"
    assert lab.device.frames == ["*#8**33##"]


def test_dim41_alone_cannot_confirm_stored_volume(lab: Lab) -> None:
    assert api_post(lab.api_port, PATH, {"volume": 4}, expected_status=503)["error"] == "ringer_gui_unavailable"
    lab.request(lab.ui_port, GUI_PATH, headers={"X-C300X-GUI": "ringer-v1"})
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    assert api_post(lab.api_port, PATH, {"volume": 4}, expected_status=503)["error"] == "ringer_gui_unavailable"
    assert not lab.device.frames


def test_volume_only_requires_matching_gui_volume(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"volume": 4})
    command = response(gui)
    assert command["volume"] == 4 and "muted" not in command
    lab.next(command["id"], volume=4)
    assert response(post)["volume"] == 4
    assert lab.device.frames == ["*#8**#41*40##", "*#8**41##"]
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert len(events) == 1 and events[0]["snapshot"] is False
    assert events[0]["data"]["volume"] == 4
    assert events[0]["data"]["raw"] == "*#8**41*40##"


def test_volume_gui_cannot_confirm_with_wrong_slot_or_mute_ack(lab: Lab) -> None:
    gui = lab.next()
    for wrong in ({"volume": 3}, {"muted": False}):
        post = lab.post({"volume": 0})
        command = response(gui)
        assert command["volume"] == 0
        gui = lab.next(command["id"], **wrong)
        assert response(post, 502)["error"] == "ringer_gui_not_applied"
    assert all("33" not in frame for frame in lab.device.frames)


def test_volume_read_ack_is_not_a_value(lab: Lab) -> None:
    lab.next()
    lab.device.volume_read_reply = "*#*1##"
    result = api_post(lab.api_port, PATH, {"volume": 4}, expected_status=502)
    assert result["error"] == "openwebnet_readback_response_timeout"
    assert not api_get(lab.api_port, "/api/v1/diagnostics")["ringer_command_pending"]
    assert lab.device.frames == ["*#8**#41*40##", "*#8**41##"]


def test_combined_volume_waits_for_gui_confirmation(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True, "volume": 4})
    command = response(gui)
    assert lab.device.frames == []
    assert command["volume"] == 4
    lab.device.muted = True
    lab.next(command["id"], True, 4)
    send_udp_event(lab.udp_port, "*#8**33*0##")
    data = response(post)
    assert data["muted"] is True and data["volume"] == 4


def test_refused_combined_mute_never_writes_bus_volume(lab: Lab) -> None:
    gui = lab.next()
    post = lab.post({"muted": True, "volume": 4})
    command = response(gui)
    lab.next(command["id"], False)
    assert response(post, 502)["error"] == "ringer_gui_not_applied"
    assert lab.device.frames == []


def test_ringer_changed_get_before_queued_udp_publishes_once_per_value(lab):
    lab.device.muted, lab.device.volume = True, 4
    assert api_get(lab.api_port, PATH)["muted"] is True
    send_udp_event(lab.udp_port, "*#8**33*0##")
    send_udp_event(lab.udp_port, "*#8**41*40##")
    send_udp_event(lab.udp_port, "*#8**41*50##")
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
        if len(events) >= 3:
            break
        time.sleep(0.01)
    assert [event["type"] for event in events] == ["ringer.muted", "ringer.volume_changed", "ringer.volume_changed"]
    assert all(not event["snapshot"] for event in events)
    assert [event["data"]["raw"] for event in events] == ["*#8**33*0##", "*#8**41*40##", "*#8**41*50##"]
    assert lab.device.frames == ["*#8**33##", "*#8**41##"]


@pytest.mark.parametrize("changed", [False, True])
def test_ringer_availability_recovery_compares_last_confirmed_value(lab, changed):
    lab.device.read_reply = "*#8**33*invalid##"
    assert api_get(lab.api_port, PATH)["muted"] is None
    lab.device.read_reply = None
    lab.device.muted = changed
    assert api_get(lab.api_port, PATH)["muted"] is changed
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["snapshot"] for event in events] == [True, not changed]
    assert events[0]["data"]["available"] is False
    assert events[1]["data"]["available"] is True
    assert all(frame in {"*#8**33##", "*#8**41##"} for frame in lab.device.frames)


@pytest.mark.parametrize("lab", [False], indirect=True)
def test_first_ringer_read_is_snapshot_and_same_read_is_quiet(lab):
    api_get(lab.api_port, PATH)
    api_get(lab.api_port, PATH)
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["snapshot"] for event in events] == [True, True]
    assert [event["type"] for event in events] == ["ringer.unmuted", "ringer.volume_changed"]
    assert lab.device.frames == ["*#8**33##", "*#8**41##"] * 2


@pytest.mark.parametrize("lab", [False], indirect=True)
def test_first_explicit_volume_write_reads_baseline_before_mutation(lab):
    gui = lab.next()
    post = lab.post({"volume": 4})
    lab.next(response(gui)["id"], volume=4)
    assert response(post)["volume"] == 4
    assert lab.device.frames == ["*#8**33##", "*#8**41##", "*#8**#41*40##", "*#8**41##"]
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["snapshot"] for event in events] == [True, True, False]


@pytest.mark.parametrize("lab", [False], indirect=True)
def test_first_explicit_mute_reads_baseline_before_gui_command(lab):
    gui = lab.next()
    post = lab.post({"muted": True})
    command = response(gui)
    assert lab.device.frames == ["*#8**33##", "*#8**41##"]
    lab.device.muted = True
    lab.next(command["id"], True)
    assert response(post)["muted"] is True
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["snapshot"] for event in events] == [True, True, False]

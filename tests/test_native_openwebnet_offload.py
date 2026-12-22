"""OpenWebNet exchanges of API requests run beside the HTTP loop, exactly once."""

from __future__ import annotations

import json
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.client import HTTPConnection
from pathlib import Path

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import (
    TOKEN,
    api_get,
    free_tcp_ports,
    free_udp_port,
    managed_tcp_server,
    read_frame,
    send_udp_event,
    wait_for_health,
)

ROOT = Path(__file__).resolve().parents[1]
UNLOCK = "/api/v1/locks/default/actions/unlock"
PRESS = "*8*19*20##"
RELEASE = "*8*20*20##"
STATE_QUERY = "*#8**35##"


class BusHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        bus = self.server
        assert isinstance(bus, Bus)
        self.request.settimeout(10)
        asked = False
        try:
            self.request.sendall(b"*#*1##")
            if read_frame(self.request) != "*99*0##":
                return
            self.request.sendall(b"*#*1##")
            while frame := read_frame(self.request):
                bus.frames.append(frame)
                bus.seen.set()
                if frame in bus.held:
                    assert bus.gate.wait(8)
                if frame == "*#8**33##":
                    reply = "*#8**33*1##"
                elif frame == "*#8**41##":
                    reply = "*#8**41*30##"
                elif frame == "*#8**40##":
                    reply = "*#8**40*0*0##"
                elif frame == "*#8**35##":
                    asked = True
                    bus.state_queries += 1
                    if bus.state_queries <= bus.refused_state_queries:
                        reply = "*#*0##"
                    else:
                        # As the station: the answer on the monitor and on
                        # the session, there followed by an ACK.
                        send_udp_event(bus.monitor_port, "*#8**35*0*0*0##")
                        if bus.monitor_only:
                            continue
                        reply = "*#8**35*0*0*0##*#*1##"
                else:
                    reply = "*#*1##"
                self.request.sendall(reply.encode())
        except OSError:
            return
        finally:
            if asked:
                bus.state_session_ended.set()


class Bus(socketserver.ThreadingTCPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), BusHandler)
        self.frames: list[str] = []
        # Every call state question since the start; the first ones are
        # refused, as by a station that does not answer.
        self.state_queries = 0
        self.refused_state_queries = 0
        # The agent's UDP event port, where the station's monitor frames go.
        self.monitor_port = 0
        # The station answers the question on the monitor only.
        self.monitor_only = False
        self.state_session_ended = threading.Event()
        self.held: set[str] = set()
        self.gate = threading.Event()
        self.seen = threading.Event()

    def hold(self, *frames: str) -> None:
        self.held = set(frames)
        self.gate.clear()
        self.seen.clear()


@dataclass
class Lab:
    bus: Bus
    api_port: int
    process: subprocess.Popen[bytes]
    ui_port: int
    connections: list[HTTPConnection] = field(default_factory=list)

    def start(self, path: str, *, post: bool = False, body: dict | None = None,
              headers: dict | None = None) -> HTTPConnection:
        conn = HTTPConnection("127.0.0.1", self.api_port, timeout=10)
        self.connections.append(conn)
        post = post or body is not None
        conn.request("POST" if post else "GET", path, body=json.dumps(body or {}) if post else None,
                     headers={"Authorization": "Bearer " + TOKEN, **(headers or {})})
        return conn

    def health_ms(self) -> float:
        started = time.monotonic()
        assert api_get(self.api_port, "/api/v1/health", authorized=False)["ok"] is True
        return (time.monotonic() - started) * 1000


def known_state(lab: Lab) -> None:
    """Wait until the agent has the answer to its call state question after the start.

    The first calls request while the state is unknown asks the station
    itself, so the answer is waited for before any calls request: the agent
    has taken it from the monitor once it closed the question's session.
    """

    assert lab.bus.state_session_ended.wait(5)
    if lab.bus.refused_state_queries:
        return
    assert api_get(lab.api_port, "/api/v1/calls")["station_state"] is not None


def finish(conn: HTTPConnection, status: int = 200) -> dict:
    result = conn.getresponse()
    body = json.loads(result.read())
    assert result.status == status, body
    return body


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return default_host_agent(tmp_path_factory)


@pytest.fixture
def lab(binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Lab]:
    with managed_tcp_server(Bus()) as bus:
        api, ui = free_tcp_ports(2)
        config = {
            "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
            "api": {"token": TOKEN},
            "openwebnet": {"host": "127.0.0.1", "port": bus.server_address[1], "timeoutMs": 9000},
            "locks": {"releaseDelayMs": 1, "items": {"default": {"name": "Door"}}},
            "device": {"stairLightDefaultAddress": "10"},
            "maintenance": {"enabled": False},
            "activations": {"enabled": False, "autoDiscover": False},
            "events": {"udp": {"enabled": True, "group": "239.255.76.67", "port": free_udp_port()}},
            "answeringMachine": {"messages": {"enabled": False}},
            "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
            "video": {"enabled": False}, "displayBridge": {"enabled": False},
            "mqtt": {"enabled": False}, "mdns": {"enabled": False},
        }
        param = dict(getattr(request, "param", {}))
        bus.refused_state_queries = param.pop("refusedStateQueries", 0)
        bus.monitor_only = param.pop("monitorOnly", False)
        held = param.pop("holdStateQuery", False)
        if held:
            bus.hold(STATE_QUERY)
        config.update(param)
        bus.monitor_port = config["events"]["udp"]["port"]
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps(config))
        with (tmp_path / "agent.log").open("w") as log:
            process = subprocess.Popen([str(binary), "--config", str(config_path)],
                                       stdout=log, stderr=log, cwd=tmp_path)
            lab = Lab(bus, api, process, ui)
            try:
                if not held:
                    wait_for_health(api)
                    bus.gate.set()
                    known_state(lab)
                    bus.frames.clear()
                yield lab
            finally:
                bus.gate.set()
                for conn in lab.connections:
                    conn.close()
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def test_a_held_door_command_leaves_the_api_answering(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)

    assert max(lab.health_ms() for _ in range(5)) < 500
    assert lab.bus.frames == [PRESS]

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    assert lab.bus.frames == [PRESS, RELEASE]


def test_requests_for_the_bus_run_one_after_the_other_and_once_each(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    ringer = lab.start("/api/v1/ringer")
    answering = lab.start("/api/v1/answering-machine")
    lab.health_ms()
    assert lab.bus.frames == [PRESS]

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    status = finish(ringer)
    assert (status["muted"], status["volume"]) == (False, 3)
    assert finish(answering)["ok"] is True
    assert sorted(lab.bus.frames) == sorted(
        [PRESS, RELEASE, "*#8**33##", "*#8**41##", "*#8**40##"])
    assert lab.bus.frames[:2] == [PRESS, RELEASE]


def test_a_request_with_two_exchanges_sends_each_once(lab: Lab) -> None:
    lab.bus.hold("*#8**33##", "*#8**41##")
    ringer = lab.start("/api/v1/ringer")
    assert lab.bus.seen.wait(5)
    lab.health_ms()
    lab.bus.gate.set()

    assert finish(ringer)["volume"] == 3
    assert lab.bus.frames == ["*#8**33##", "*#8**41##"]


def test_a_caller_that_left_does_not_repeat_or_block_the_command(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    unlock.close()
    lab.health_ms()
    lab.bus.gate.set()

    assert finish(lab.start("/api/v1/answering-machine"))["ok"] is True
    assert lab.bus.frames == [PRESS, RELEASE, "*#8**40##"]


def test_a_bus_error_is_reported_as_before(lab: Lab) -> None:
    lab.bus.shutdown()
    lab.bus.server_close()

    body = finish(lab.start(UNLOCK, post=True), 502)
    assert body == {"ok": False, "error": "openwebnet_connect_failed"}
    assert lab.health_ms() < 500


def test_shutdown_lets_a_pressed_lock_be_released(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)

    lab.process.send_signal(signal.SIGTERM)
    time.sleep(0.2)
    lab.bus.gate.set()

    assert lab.process.wait(timeout=5) == 0
    assert lab.bus.frames == [PRESS, RELEASE]


def test_more_waiting_requests_than_allowed_are_answered_busy(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    waiting = [lab.start("/api/v1/answering-machine") for _ in range(3)]
    lab.health_ms()

    # One more would start to use up the client slots of the API.
    assert finish(lab.start("/api/v1/answering-machine"), 502) == {
        "ok": False, "error": "openwebnet_busy"}
    assert lab.health_ms() < 500
    assert lab.bus.frames == [PRESS]

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    for conn in waiting:
        assert finish(conn)["ok"] is True
    assert lab.bus.frames == [PRESS, RELEASE, *["*#8**40##"] * 3]


def test_a_waiting_request_whose_caller_left_is_not_run(lab: Lab) -> None:
    lab.bus.hold("*#8**40##")
    first = lab.start("/api/v1/answering-machine")
    assert lab.bus.seen.wait(5)
    late = lab.start(UNLOCK, post=True)
    lab.health_ms()
    late.close()
    lab.health_ms()

    lab.bus.gate.set()
    assert finish(first)["ok"] is True
    assert finish(lab.start("/api/v1/answering-machine"))["ok"] is True
    # The door of a caller who gave up does not open afterwards.
    assert lab.bus.frames == ["*#8**40##", "*#8**40##"]


def test_a_refused_read_does_not_report_the_setting_as_unavailable(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    waiting = [lab.start("/api/v1/answering-machine") for _ in range(3)]
    lab.health_ms()

    assert finish(lab.start("/api/v1/ringer"), 502) == {"ok": False, "error": "openwebnet_busy"}
    assert finish(lab.start("/api/v1/smartphone-forwarding"), 502)["error"] == "openwebnet_busy"

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    for conn in waiting:
        finish(conn)
    events = api_get(lab.api_port, "/api/v1/events/recent")["events"]
    assert [event["type"] for event in events
            if "ringer" in event["type"] or "forwarding" in event["type"]] == []


def test_waiting_requests_get_the_bus_in_the_order_they_arrived(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    # A connection that only holds the client slot in front of the next request.
    idle = socket.create_connection(("127.0.0.1", lab.api_port), timeout=5)
    lab.health_ms()
    ringer = lab.start("/api/v1/ringer")
    lab.health_ms()
    idle.close()
    lab.health_ms()
    answering = lab.start("/api/v1/answering-machine")
    lab.health_ms()

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    finish(ringer)
    finish(answering)
    assert lab.bus.frames == [PRESS, RELEASE, "*#8**33##", "*#8**41##", "*#8**40##"]


def test_waiting_requests_whose_callers_left_give_their_places_to_new_ones(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    gone = [lab.start("/api/v1/answering-machine") for _ in range(3)]
    lab.health_ms()
    for conn in gone:
        conn.close()
    lab.health_ms()
    ringer = lab.start("/api/v1/ringer")
    lab.health_ms()

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    assert finish(ringer)["volume"] == 3
    lab.health_ms()
    # None of the requests nobody waits for was sent.
    assert "*#8**40##" not in lab.bus.frames


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / 100


def test_a_request_waiting_for_the_bus_leaves_the_agent_idle(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    waiting = lab.start("/api/v1/answering-machine")
    lab.health_ms()
    before = cpu_seconds(lab.process.pid)
    time.sleep(1)
    assert cpu_seconds(lab.process.pid) - before < 0.2

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    assert finish(waiting)["ok"] is True


def test_more_departed_callers_than_places_leave_the_agent_idle_and_its_slots_free(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    for _ in range(4):
        conn = lab.start("/api/v1/answering-machine")
        lab.health_ms()
        conn.close()
        lab.health_ms()

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    lab.health_ms()
    before = cpu_seconds(lab.process.pid)
    time.sleep(1)
    assert cpu_seconds(lab.process.pid) - before < 0.2
    assert "*#8**40##" not in lab.bus.frames
    # All six client slots of the API are free again.
    waiting = [lab.start("/api/v1/answering-machine") for _ in range(4)]
    for conn in waiting:
        assert finish(conn)["ok"] is True


def test_volume_does_not_write_after_gui_leaves_during_baseline(lab: Lab) -> None:
    gui = HTTPConnection("127.0.0.1", lab.ui_port, timeout=5)
    gui.request("GET", "/ui/ringer/next?volume_sync=1", headers={"X-C300X-GUI": "ringer-v1"})
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    lab.bus.hold("*#8**33##")
    volume = lab.start("/api/v1/ringer", body={"volume": 3})
    assert lab.bus.seen.wait(5)
    gui.close()
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    lab.bus.gate.set()
    assert finish(volume, 503)["error"] == "ringer_gui_unavailable"
    assert not any("#41*" in frame for frame in lab.bus.frames)


def test_volume_write_keeps_its_gui_waiter(lab: Lab) -> None:
    gui = HTTPConnection("127.0.0.1", lab.ui_port, timeout=5)
    lab.connections.append(gui)
    gui.request("GET", "/ui/ringer/next?volume_sync=1", headers={"X-C300X-GUI": "ringer-v1"})
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    assert finish(lab.start("/api/v1/ringer"))["volume"] == 3
    lab.bus.hold("*#8**#41*30##")
    volume = lab.start("/api/v1/ringer", body={"volume": 3})
    assert lab.bus.seen.wait(5)
    mute = lab.start("/api/v1/ringer", body={"muted": True})
    lab.health_ms()
    lab.bus.gate.set()
    command = finish(gui)
    assert command.get("volume") == 3 and "muted" not in command
    assert finish(mute, 409)["error"] == "ringer_gui_busy"
    ack = HTTPConnection("127.0.0.1", lab.ui_port, timeout=5)
    lab.connections.append(ack)
    ack.request("GET", "/ui/ringer/next?volume_sync=1&volume=3&completed=" + command["id"],
                headers={"X-C300X-GUI": "ringer-v1"})
    assert finish(volume)["volume"] == 3


def test_a_request_with_its_command_out_is_answered_for_that_command(lab: Lab) -> None:
    write = "*#8**#41*40##"
    gui = HTTPConnection("127.0.0.1", lab.ui_port, timeout=5)
    lab.connections.append(gui)
    gui.request("GET", "/ui/ringer/next?volume_sync=1", headers={"X-C300X-GUI": "ringer-v1"})
    api_get(lab.ui_port, "/ui/events/status", authorized=False)
    assert finish(lab.start("/api/v1/ringer"))["volume"] == 3
    lab.bus.hold(write)
    volume = lab.start("/api/v1/ringer", body={"volume": 4})
    assert lab.bus.seen.wait(5)
    # The mute cannot take the GUI waiter needed to finish the volume request.
    assert finish(lab.start("/api/v1/ringer", body={"muted": True}), 409)["error"] == "ringer_gui_busy"

    lab.bus.gate.set()
    # This bus always reads back volume 3: the answer is the one for the write,
    # not "the display is busy" from a check made again after the write.
    assert finish(volume, 409)["error"] == "ringer_volume_not_applied"
    assert lab.bus.frames.count(write) == 1


def test_a_maintenance_write_that_is_not_admitted_is_answered_at_once(lab: Lab) -> None:
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    refused = [lab.start("/api/v1/maintenance/auth", body={}) for _ in range(5)]
    for conn in refused:
        assert conn.getresponse().status in (403, 404)
    assert lab.health_ms() < 500

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True


@pytest.mark.parametrize(
    "lab", [{"maintenance": {"enabled": True, "adminToken": "maintenance-token"}}], indirect=True)
def test_an_admitted_maintenance_write_waits_for_the_request_on_the_bus(lab: Lab) -> None:
    admin = {"X-Bticino-C300X-Maintenance-Token": "maintenance-token"}
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    write = lab.start("/api/v1/maintenance/auth", body={}, headers=admin)
    lab.health_ms()
    assert select.select([write.sock], [], [], 0.3)[0] == []
    assert lab.bus.frames == [PRESS]

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    # Answered after the door command, whatever it says to an empty change.
    assert write.getresponse().status in (200, 400)
    assert lab.bus.frames == [PRESS, RELEASE]


STAIR = "/api/v1/stair-light/actions/activate"


@pytest.mark.parametrize(
    "lab", [{"maintenance": {"enabled": True, "adminToken": "maintenance-token"}}], indirect=True)
def test_a_configuration_write_admitted_by_the_admin_token_alone_waits_too(lab: Lab) -> None:
    lab.bus.hold("*8*21*10##")
    stair = lab.start(STAIR, post=True)
    assert lab.bus.seen.wait(5)
    write = lab.start("/api/v1/maintenance/auth", body={"stairLightDefaultAddress": "11"},
                      headers={"X-Bticino-C300X-Maintenance-Token": "maintenance-token",
                               "Authorization": "Bearer wrong"})
    lab.health_ms()
    assert select.select([write.sock], [], [], 0.3)[0] == []

    lab.bus.gate.set()
    assert finish(stair)["address"] == "10"
    assert write.getresponse().status == 200
    lab.health_ms()
    # The request on the bus sent one command, for the address it started with.
    assert [frame for frame in lab.bus.frames if frame.startswith("*8*21*")] == ["*8*21*10##"]


STORES = {
    "memos": {"enabled": True, "textRoot": "memos_text", "voiceRoot": "memos_voice", "watch": True},
    "answeringMachine": {"messages": {"enabled": True, "root": "messages", "watch": True}},
}
DELETES = [
    ("/api/v1/memos/actions/delete", "text/memo_1", "memos_text/memo_1", "*8*94#1#3##"),
    ("/api/v1/answering-machine/messages/actions/delete", "message_1", "messages/message_1",
     "*8*94#1#0##"),
]


@pytest.fixture
def stores(tmp_path: Path) -> Path:
    for entry in ("memos_text/memo_1", "memos_voice", "messages/message_1"):
        (tmp_path / entry).mkdir(parents=True)
    (tmp_path / "memos_text/memo_1/message.txt").write_text("memo\n")
    (tmp_path / "messages/message_1/msg_info.ini").write_text("[Message Information]\nRead=0\n")
    return tmp_path


@pytest.mark.parametrize("lab", [STORES], indirect=True)
@pytest.mark.parametrize(("path", "entry_id", "entry", "command"), DELETES)
def test_delete_waits_without_blocking_http(
    stores: Path, lab: Lab, path: str, entry_id: str, entry: str, command: str,
) -> None:
    lab.bus.hold(command)
    delete = lab.start(path, body={"id": entry_id})
    assert lab.bus.seen.wait(5)
    lab.bus.gate.set()
    # Leave the directory present after the ACK while other clients make requests.
    for _ in range(5):
        time.sleep(0.05)
        assert lab.health_ms() < 500
    assert not select.select([delete.sock], [], [], 0)[0]
    shutil.rmtree(stores / entry)
    expected = {"ok": True, "deleted": True, "id": entry_id}
    if entry_id.startswith("text/"):
        expected["kind"] = "text"
    assert finish(delete) == expected
    if "kind" in expected:
        assert entry_id in api_get(lab.ui_port, "/ui/memos", authorized=False)["deleted"]
    assert lab.bus.frames.count(command) == 1


@pytest.mark.parametrize("lab", [STORES], indirect=True)
@pytest.mark.parametrize(("path", "entry_id", "entry", "command"), DELETES)
def test_delete_timeout_does_not_hold_the_bus_or_mark_a_memo_deleted(
    stores: Path, lab: Lab, path: str, entry_id: str, entry: str, command: str,
) -> None:
    lab.bus.hold(command)
    delete = lab.start(path, body={"id": entry_id})
    assert lab.bus.seen.wait(5)
    lab.bus.gate.set()
    other_path, other_id, other_entry, other_command = next(item for item in DELETES if item[0] != path)
    other = lab.start(other_path, body={"id": other_id})
    shutil.rmtree(stores / other_entry)
    assert finish(other)["deleted"] is True
    assert not select.select([delete.sock], [], [], 0)[0]
    error = "memo_delete_timeout" if entry_id.startswith("text/") else "video_message_delete_timeout"
    assert finish(delete, 502) == {"ok": False, "error": error}
    assert (stores / entry).is_dir()
    assert lab.bus.frames.count(command) == lab.bus.frames.count(other_command) == 1
    assert entry_id not in api_get(lab.ui_port, "/ui/memos", authorized=False)["deleted"]


@pytest.mark.parametrize("lab", [STORES], indirect=True)
@pytest.mark.parametrize(("path", "entry_id", "entry", "command"), DELETES)
def test_a_delete_with_its_command_out_is_answered_for_that_command(
    stores: Path, lab: Lab, path: str, entry_id: str, entry: str, command: str,
) -> None:
    lab.bus.hold(command)
    delete = lab.start(path, body={"id": entry_id})
    assert lab.bus.seen.wait(5)
    # The device removes the entry while the command is out; a pass of the
    # request meanwhile finds it no longer a directory it can open.
    shutil.rmtree(stores / entry)
    (stores / entry).write_text("")
    lab.health_ms()
    (stores / entry).unlink()

    lab.bus.gate.set()
    assert finish(delete)["deleted"] is True
    assert lab.bus.frames.count(command) == 1


@pytest.mark.parametrize("lab", [{"events": {"udp": {"enabled": True, "group": "239.255.76.67",
                                                     "port": free_tcp_ports(1)[0]}}}], indirect=True)
def test_an_unlock_of_the_current_unit_keeps_its_unit_while_it_waits(lab: Lab, tmp_path: Path) -> None:
    # The unit of "current" and the call are resolved once: a caller frame
    # of another unit while the press is out must not move the door.
    from native_agent.test.smoke import send_udp_event

    udp_port = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    send_udp_event(udp_port, "*#8**35*1*0*0##")
    time.sleep(0.1)
    send_udp_event(udp_port, "*8*9#1#4*21##")
    time.sleep(0.3)
    calls = api_get(lab.api_port, "/api/v1/calls")
    first = calls["current_call_id"]
    assert [call["unit"] for call in calls["calls"]] == ["21"]

    lab.bus.hold("*8*19*21##")
    unlock = lab.start("/api/v1/outdoor-units/current/actions/unlock", body={"call_id": first})
    assert lab.bus.seen.wait(5)
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    time.sleep(1.1)
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    time.sleep(0.1)
    send_udp_event(udp_port, "*8*9#1#4*22##")
    time.sleep(0.3)
    calls = api_get(lab.api_port, "/api/v1/calls")
    assert calls["current_call_id"] == first
    assert [call["unit"] for call in calls["calls"]] == ["22"]

    lab.bus.gate.set()
    body = finish(unlock)
    assert (body["unit"], body["call_id"]) == ("21", first)
    assert lab.bus.frames == ["*8*19*21##", "*8*20*21##"]


UDP_EVENTS = {"events": {"udp": {"enabled": True, "group": "239.255.76.67", "port": free_tcp_ports(1)[0]}}}


@pytest.mark.parametrize("lab", [UDP_EVENTS], indirect=True)
def test_strict_unlock_only_dispatches_for_the_live_identified_ring(lab: Lab, tmp_path: Path) -> None:
    from native_agent.test.smoke import send_udp_event

    udp = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    path = "/api/v1/outdoor-units/{}/actions/unlock-call"
    send_udp_event(udp, "*8*1#1#4#21*11##")
    send_udp_event(udp, "*#8**35*1*0*0##")
    time.sleep(1.2)
    calls = api_get(lab.api_port, "/api/v1/calls")
    current = calls["current_call_id"]
    assert current and calls["calls"][0]["attribution"] == "default_fallback"
    data = {"call_id": current}
    assert finish(lab.start(path.format("20"), body=data), 409)["error"] == "call_not_current"
    send_udp_event(udp, "*8*9#1#4*21##")
    time.sleep(0.3)
    for invalid in ({}, {"call_id": ""}, {"call_id": 1}):
        assert finish(lab.start(path.format("21"), body=invalid), 400)["error"] == "invalid_call_id"
    assert finish(lab.start(path.format("current"), body=data), 404)["error"] == "unknown_unit"
    for unit, call_id in (("20", current), ("21", "deadbeef-123")):
        assert finish(lab.start(path.format(unit), body={"call_id": call_id}), 409)["error"] == "call_not_current"
    assert not lab.bus.frames
    assert finish(lab.start(path.format("21"), body=data))["call_id"] == current
    assert lab.bus.frames == ["*8*19*21##", "*8*20*21##"]

    # Queue a valid request, end its ring before the bus is free.
    lab.bus.hold("*#8**40##")
    first = lab.start("/api/v1/answering-machine")
    assert lab.bus.seen.wait(5)
    queued = lab.start(path.format("21"), body=data)
    lab.health_ms()
    assert select.select([queued.sock], [], [], 0.1)[0] == []
    send_udp_event(udp, "*#8**35*0*0*0##")
    time.sleep(0.3)
    assert api_get(lab.api_port, "/api/v1/calls")["station_state"]["code"] == 0
    lab.bus.gate.set()
    assert finish(first)["ok"] is True
    assert finish(queued, 409)["error"] == "call_not_current"
    assert lab.bus.frames == ["*8*19*21##", "*8*20*21##", "*#8**40##"]


@pytest.mark.parametrize("lab", [UDP_EVENTS], indirect=True)
def test_recorded_ring_unlock_is_bound_to_one_press(lab: Lab, tmp_path: Path) -> None:
    from native_agent.test.smoke import send_udp_event

    udp = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    path = "/api/v1/outdoor-units/21/actions/unlock-recorded-ring"
    send_udp_event(udp, "*8*1#1#4#21*11##")
    send_udp_event(udp, "*#8**35*1*0*0##")
    send_udp_event(udp, "*8*9#1#4*21##")
    time.sleep(1.2)
    calls = api_get(lab.api_port, "/api/v1/calls")
    current = calls["current_call_id"]
    assert current and calls["calls"][0]["unit"] == "21"
    assert finish(lab.start(path, body={"call_id": current}), 400)["error"] == "invalid_press_seq"
    assert calls["calls"][0]["press_seq"] == 1

    send_udp_event(udp, "*8*1#1#4#21*11##")
    send_udp_event(udp, "*8*9#1#4*21##")
    time.sleep(0.3)
    calls = api_get(lab.api_port, "/api/v1/calls")
    assert calls["current_call_id"] == current
    assert (calls["calls"][0]["unit"], calls["calls"][0]["press_seq"]) == ("21", 2)
    assert finish(lab.start(path, body={"call_id": current, "press_seq": 1}), 409)["error"] == "call_not_current"
    assert not lab.bus.frames
    assert finish(lab.start(path, body={"call_id": current, "press_seq": 2}))["call_id"] == current
    assert lab.bus.frames == ["*8*19*21##", "*8*20*21##"]


@pytest.mark.parametrize("lab", [UDP_EVENTS], indirect=True)
def test_an_unlock_of_the_current_unit_waits_for_the_caller_frame(lab: Lab, tmp_path: Path) -> None:
    # Until the caller frame (~300 ms after the ring) names the unit,
    # "current" is no unit: the door of the default unit stays shut.
    from native_agent.test.smoke import send_udp_event

    udp_port = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    send_udp_event(udp_port, "*#8**35*1*0*0##")
    time.sleep(0.1)
    call = api_get(lab.api_port, "/api/v1/calls")["current_call_id"]
    pending = finish(lab.start("/api/v1/outdoor-units/current/actions/unlock", post=True), 409)
    assert (pending["error"], pending["call_id"]) == ("call_unit_pending", call)
    assert 0 < pending["retry_after_ms"] <= 1000
    assert lab.bus.frames == []

    send_udp_event(udp_port, "*8*9#1#4*21##")
    time.sleep(0.3)
    body = finish(lab.start("/api/v1/outdoor-units/current/actions/unlock", post=True))
    assert body["unit"] == "21"
    assert lab.bus.frames == ["*8*19*21##", "*8*20*21##"]


@pytest.mark.parametrize("lab", [UDP_EVENTS], indirect=True)
def test_an_unlock_of_the_current_unit_takes_the_default_once_no_caller_frame_came(
    lab: Lab, tmp_path: Path,
) -> None:
    from native_agent.test.smoke import send_udp_event

    udp_port = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    time.sleep(1.2)
    assert finish(lab.start("/api/v1/outdoor-units/current/actions/unlock", post=True))["unit"] == "20"
    assert lab.bus.frames == [PRESS, RELEASE]


def test_the_station_is_asked_for_its_call_state_once(lab: Lab) -> None:
    # The station sends its call state only on a change: the agent asks it
    # once after its start; the calls requests then find the state known.
    assert lab.bus.state_queries == 1
    first = api_get(lab.api_port, "/api/v1/calls")
    assert first["station_state"]["code"] == 0 and first["station_state"]["state"] == "idle"
    assert api_get(lab.api_port, "/api/v1/calls")["station_state"]["state"] == "idle"
    assert lab.bus.frames == []
    assert lab.bus.state_queries == 1


@pytest.mark.parametrize("lab", [{"holdStateQuery": True}], indirect=True)
def test_a_station_that_does_not_answer_its_call_state_leaves_the_api_answering(lab: Lab) -> None:
    # The station takes the call state question after the start and does not
    # answer it: the agent serves on while it waits, far below the OpenWebNet
    # timeout (9 s), and asks no second time meanwhile.
    started = time.monotonic()
    wait_for_health(lab.api_port)
    assert time.monotonic() - started < 3
    assert lab.bus.seen.wait(5)
    assert lab.health_ms() < 1000
    assert finish(lab.start("/api/v1/calls"))["station_state"] is None
    assert lab.bus.frames == [STATE_QUERY]

    lab.bus.gate.set()
    deadline = time.monotonic() + 5
    while (state := api_get(lab.api_port, "/api/v1/calls")["station_state"]) is None:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert state["state"] == "idle"
    assert lab.bus.frames == [STATE_QUERY]


def wait_for_idle(lab: Lab) -> None:
    deadline = time.monotonic() + 5
    while (state := api_get(lab.api_port, "/api/v1/calls")["station_state"]) is None:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert state["state"] == "idle"


@pytest.mark.parametrize("lab", [{"refusedStateQueries": 1, "monitorOnly": True}], indirect=True)
def test_the_call_state_comes_from_the_monitor(lab: Lab) -> None:
    # The station refused the question after the start. The first calls
    # request asks again and is answered at once, without the state; the
    # station answers on the monitor only, and that frame sets the state.
    started = time.monotonic()
    assert finish(lab.start("/api/v1/calls"))["station_state"] is None
    assert time.monotonic() - started < 1
    wait_for_idle(lab)
    assert lab.bus.frames == [STATE_QUERY]


@pytest.mark.parametrize("lab", [{"refusedStateQueries": 1}], indirect=True)
def test_the_calls_are_listed_while_the_bus_queue_is_full(lab: Lab) -> None:
    # The station refused the question after the start. With every waiting
    # place taken the list still comes at once without the state; its
    # question waits for no queue, and the answer comes on the monitor.
    assert lab.bus.state_queries == 1
    lab.bus.hold(PRESS)
    unlock = lab.start(UNLOCK, post=True)
    assert lab.bus.seen.wait(5)
    waiting = [lab.start("/api/v1/answering-machine") for _ in range(3)]
    lab.health_ms()

    calls = finish(lab.start("/api/v1/calls"))
    assert (calls["ok"], calls["station_state"], calls["calls"]) == (True, None, [])
    wait_for_idle(lab)
    assert lab.bus.frames == [PRESS, STATE_QUERY]

    lab.bus.gate.set()
    assert finish(unlock)["ok"] is True
    for conn in waiting:
        assert finish(conn)["ok"] is True
    assert lab.bus.frames == [PRESS, STATE_QUERY, RELEASE, *["*#8**40##"] * 3]


def test_a_refused_unit_unlock_leaves_the_running_one_alone(lab: Lab) -> None:
    # Another unlock while the press is out is refused for its unknown unit:
    # the running one still releases its own door and names its unit.
    lab.bus.hold(PRESS)
    unlock = lab.start("/api/v1/outdoor-units/20/actions/unlock", post=True)
    assert lab.bus.seen.wait(5)
    assert finish(lab.start("/api/v1/outdoor-units/99/actions/unlock", post=True), 404)["error"] == "unknown_unit"
    lab.health_ms()

    lab.bus.gate.set()
    body = finish(unlock)
    assert (body["unit"], body["lock_where"]) == ("20", "20")
    assert lab.bus.frames == [PRESS, RELEASE]


@pytest.mark.parametrize("lab", [{"events": {"udp": {"enabled": True, "group": "239.255.76.67",
                                                     "port": free_tcp_ports(1)[0]}}}], indirect=True)
def test_a_waiting_unit_unlock_does_not_move_the_running_one(lab: Lab, tmp_path: Path) -> None:
    from native_agent.test.smoke import send_udp_event

    udp_port = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    send_udp_event(udp_port, "*#8**35*1*0*0##")
    time.sleep(0.1)
    send_udp_event(udp_port, "*8*9#1#4*21##")
    time.sleep(0.3)
    assert [call["unit"] for call in api_get(lab.api_port, "/api/v1/calls")["calls"]] == ["21"]

    lab.bus.hold("*8*19*21##")
    first = lab.start("/api/v1/outdoor-units/21/actions/unlock", post=True)
    assert lab.bus.seen.wait(5)
    second = lab.start("/api/v1/outdoor-units/20/actions/unlock", post=True)
    lab.health_ms()

    lab.bus.gate.set()
    assert finish(first)["unit"] == "21"
    assert finish(second)["unit"] == "20"
    assert lab.bus.frames == ["*8*19*21##", "*8*20*21##", PRESS, RELEASE]


@pytest.mark.parametrize("lab", [{"events": {"udp": {"enabled": True, "group": "239.255.76.67",
                                                     "port": free_tcp_ports(1)[0]}}}], indirect=True)
def test_a_unit_the_station_names_is_kept_next_to_the_configuration(lab: Lab, tmp_path: Path) -> None:
    from native_agent.test.smoke import send_udp_event

    udp_port = json.loads((tmp_path / "config.json").read_text())["events"]["udp"]["port"]
    send_udp_event(udp_port, "*8*1#1#4#21*11##")
    time.sleep(0.1)
    send_udp_event(udp_port, "*8*9#1#4*23##")
    time.sleep(0.3)
    units = api_get(lab.api_port, "/api/v1/outdoor-units")["units"]
    assert [(unit["id"], unit["source"]) for unit in units] == [("20", "default"), ("23", "seen")]
    assert (tmp_path / "outdoor-units-seen").read_text() == "23 23\n"

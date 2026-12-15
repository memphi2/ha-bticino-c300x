"""Activations and the stair light against a recording OpenWebNet bus."""

from __future__ import annotations

import json
import socket
import socketserver
import struct
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest
from native_build import custom_host_agent, default_host_agent

from native_agent.test.smoke import (
    TOKEN,
    CallbackServer,
    callback_url,
    free_tcp_ports,
    free_udp_port,
    managed_tcp_server,
    read_frame,
    send_udp_event,
    wait_for_callback_type,
    wait_for_health,
)

ADMIN_TOKEN = "test-admin"
ITEMS = [
    {"id": "stairs", "name": "Stairs", "type": "stair_light", "addressMode": "manual", "address": "11"},
]


class BusHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        bus = self.server
        assert isinstance(bus, Bus)
        self.request.settimeout(10)
        try:
            self.request.sendall(b"*#*1##")
            if read_frame(self.request) != "*99*0##":
                return
            self.request.sendall(b"*#*1##")
            while frame := read_frame(self.request):
                bus.frames.append((time.monotonic(), frame))
                self.request.sendall(b"*#*1##")
        except OSError:
            return


class Bus(socketserver.ThreadingTCPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), BusHandler)
        self.frames: list[tuple[float, str]] = []

    def sent(self) -> list[str]:
        return [frame for _, frame in self.frames]


@dataclass
class Lab:
    bus: Bus
    api_port: int
    config_path: Path

    def request(self, method: str, path: str, body: dict[str, Any] | None = None,
                *, admin: bool = False) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": "Bearer " + TOKEN}
        if admin:
            headers["X-Bticino-C300X-Maintenance-Token"] = ADMIN_TOKEN
        conn = HTTPConnection("127.0.0.1", self.api_port, timeout=10)
        try:
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return default_host_agent(tmp_path_factory)


def agent_config(bus_port: int, api: int, ui: int, items: list[dict[str, Any]],
                 stair_light: str = "15", discovery_roots: list[str] | None = None) -> dict[str, Any]:
    config = {
        "device": {"stairLightDefaultAddress": stair_light},
        "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
        "api": {"token": TOKEN},
        "openwebnet": {"host": "127.0.0.1", "port": bus_port, "timeoutMs": 5000},
        "locks": {"releaseDelayMs": 50, "items": {"default": {"name": "Door"}}},
        "maintenance": {"enabled": False, "adminToken": ADMIN_TOKEN},
        "activations": {"enabled": True, "autoDiscover": False, "items": items},
        "events": {"udp": {"enabled": False}},
        "answeringMachine": {"messages": {"enabled": False}},
        "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
        "video": {"enabled": False}, "displayBridge": {"enabled": False},
        "mqtt": {"enabled": False}, "mdns": {"enabled": False},
    }
    if discovery_roots is not None:
        # Every file written before 3.1 has them; 3.1 writes none.
        config["activations"]["discoveryRoots"] = discovery_roots
    return config


@contextmanager
def running(binary: Path, tmp_path: Path, items: list[dict[str, Any]], stair_light: str,
            discovery_roots: list[str] | None = None, *, udp_port: int | None = None) -> Iterator[Lab]:
    with managed_tcp_server(Bus()) as bus:
        api, ui = free_tcp_ports(2)
        config_path = tmp_path / "config.json"
        config = agent_config(bus.server_address[1], api, ui, items, stair_light, discovery_roots)
        if udp_port is not None:
            config["events"]["udp"] = {"enabled": True, "port": udp_port}
        config_path.write_text(json.dumps(config))
        with (tmp_path / "agent.log").open("w") as log:
            process = subprocess.Popen([str(binary), "--config", str(config_path)],
                                       stdout=log, stderr=log, cwd=tmp_path)
            try:
                wait_for_health(api)
                bus.frames.clear()
                yield Lab(bus, api, config_path)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


@pytest.fixture
def lab(binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Lab]:
    items = getattr(request, "param", ITEMS)
    with running(binary, tmp_path, items, "" if items == [] else "15") as lab:
        yield lab


def assert_released_after_display_delay(bus: Bus, where: str) -> None:
    assert bus.sent() == [f"*8*21*{where}##", f"*8*22*{where}##"]
    gap = bus.frames[1][0] - bus.frames[0][0]
    assert 0.09 <= gap < 1.0


@pytest.mark.parametrize("timed", [False, True])
def test_fast_stair_light_presses_are_delivered_when_subscribed(
    binary: Path, tmp_path: Path, timed: bool,
) -> None:
    udp_port = free_udp_port()
    activated, retriggered = "stair_light.activated", "stair_light.retriggered"
    events = [activated, "stair_light.released"]
    if timed:
        events.append(retriggered)
    with (
        managed_tcp_server(CallbackServer()) as callback,
        running(binary, tmp_path, ITEMS, "15", udp_port=udp_port) as lab,
    ):
        status, _ = lab.request("POST", "/api/v1/events/subscriptions", {
            "callback_url": callback_url(callback), "token": TOKEN, "events": events,
        })
        assert status == 201
        for frame in ("*8*21*15##", "*8*22*15##", "*8*21*15##", "*8*21*11##"):
            send_udp_event(udp_port, frame)
        first = wait_for_callback_type(callback, activated, 0)
        assert first["body"]["data"] == {"address": "15", "raw": "*8*21*15##"}
        release = wait_for_callback_type(callback, "stair_light.released", 0)
        assert release["body"]["data"] == {"address": "15", "raw": "*8*22*15##"}
        if timed:
            retrigger = wait_for_callback_type(callback, retriggered, 1)
            assert retrigger["body"]["data"]["address"] == "15"
        wait_for_callback_type(callback, activated, 1)
        _, recent = lab.request("GET", "/api/v1/events/recent")
        presses = [(event["type"], event["data"]["address"]) for event in recent["events"]
                   if event["type"] in {activated, retriggered}]
        assert presses == [(activated, "15"), *([(retriggered, "15")] if timed else []), (activated, "11")]


@pytest.mark.parametrize("extended", [False, True])
def test_action_origin_correlates_each_command_once(binary: Path, tmp_path: Path, extended: bool) -> None:
    port = free_udp_port()
    observed = (1001, 4, 2, 4, 2)
    station = (10000, 3, 1, 4, 1)
    app = (1001, 4, 1, 2, 1)
    with (
        managed_tcp_server(CallbackServer()) as callback,
        running(binary, tmp_path, ITEMS, "15", udp_port=port) as lab,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
    ):
        events = ["door_unlock.started", "door_unlock.ended", "stair_light.activated",
                  "stair_light.released", "stair_light.retriggered"]
        status, _ = lab.request("POST", "/api/v1/events/subscriptions", {
            "callback_url": callback_url(callback), "token": TOKEN, "events": events,
        })
        assert status == 201

        def send(frame, route=observed, *, truncate=False):
            channel = b"OPEN" if route == observed else b"aswm"
            body = frame.encode() + b"\0"
            peer, *flags = route
            schema = 0x17AB6B3E55ADDCED if extended else 0x047436DD7C4167AF
            words = [1, 0, 8, peer, 42, peer, *flags, 0, 0, 0]
            if extended:
                words.insert(1, 0)
                words.append(0)
            packet = (b"LC02\0\0\0\1" + channel + b"\0"
                      + struct.pack(">QI", schema, len(body)) + body
                      + struct.pack(f">Q{len(words)}I", 1, *words))
            sock.sendto(packet[:-1] if truncate else packet, ("127.0.0.1", port))

        def source(event, offset):
            return wait_for_callback_type(callback, event, offset)["body"]["data"]["source"]

        press, release = "*8*19*20##", "*8*20*20##"
        send(press, app)
        send(release, app)
        send(press, (10000, 2, 2, 4, 1))
        send(press, (1001, 2, 2, 3, 2))
        send(press)
        send(release)
        assert source(events[0], 0) == "service"
        assert source(events[1], 0) == "service"
        light = "*8*21*15##"
        send(light, station)
        send(light, (1001, 3, 1, 2, 1))
        send("*8*22*15##")
        send(light)
        send(light)
        assert source(events[3], 0) == "bus"
        assert source(events[2], 0) == "station"
        assert source(events[4], 0) == "bus"
        send("*8*19*21##", station)
        send("*8*19*22##", app, truncate=True)
        send("*8*19*22##")
        assert source(events[0], 5) == "bus"
        time.sleep(0.3)
        send("*8*19*21##")
        assert source(events[0], 6) == "bus"
        send("*8*19*23##", station)
        send("*8*19*23##", app)
        send("*8*19*23##")
        assert source(events[0], 7) == "unknown"


def test_the_stair_light_route_releases_the_light_as_the_display_does(lab: Lab) -> None:
    status, body = lab.request("POST", "/api/v1/stair-light/actions/activate", {"address": "11"})

    assert (status, body) == (200, {"ok": True, "address": "11"})
    assert_released_after_display_delay(lab.bus, "11")


def test_the_stair_light_route_uses_the_configured_address(lab: Lab) -> None:
    status, body = lab.request("POST", "/api/v1/stair-light/actions/activate", {})

    assert (status, body) == (200, {"ok": True, "address": "15"})
    assert_released_after_display_delay(lab.bus, "15")
    assert reported_stair_light_address(lab) == "15"


def reported_stair_light_address(lab: Lab) -> str:
    status, body = lab.request("GET", "/api/v1/capabilities")
    assert status == 200
    return body["capabilities"]["stair_light"]["default_address"]


@pytest.mark.parametrize("lab", [[]], indirect=True)
def test_without_a_configured_address_the_stair_light_is_not_at_a_fixed_one(lab: Lab) -> None:
    # The light is at the station's own address from /var/tmp/conf.xml; a
    # host has none, so there is no address, and never a made-up "10".
    if Path("/var/tmp/conf.xml").exists():
        pytest.skip("this host has a station conf.xml")
    status, body = lab.request("POST", "/api/v1/stair-light/actions/activate", {})

    assert (status, body) == (503, {"ok": False, "error": "stair_light_address_unknown"})
    assert lab.bus.sent() == []
    assert reported_stair_light_address(lab) == ""


@pytest.fixture(scope="module")
def station_binary() -> Path:
    """The agent reading the station's conf.xml from its working directory."""

    return custom_host_agent(('C300X_CONF_XML_PATH="./conf.xml"',))


# The station at 1, 1 (address 11), its default outdoor unit at 2, 0.
CONF_XML = ("<setup><vdes><communication><vde_enabled>1</vde_enabled><dev>1</dev><address>1</address>"
            "<p_default><dev>2</dev><address>0</address></p_default></communication></vdes></setup>")
ROOTS_3_0 = ["/home/bticino/cfg/extra/47", "/home/bticino/cfg/extra", "/home/bticino/cfg"]


@pytest.mark.parametrize(("roots", "address"), [(ROOTS_3_0, "11"), (None, "10")])
def test_the_fixed_stair_light_address_of_a_3_0_file_gives_way_to_the_station_s(
    station_binary: Path, tmp_path: Path, roots: list[str] | None, address: str,
) -> None:
    # The 3.0 installer always wrote "10"; a "10" set since 3.1 stays.
    (tmp_path / "conf.xml").write_text(CONF_XML)
    with running(station_binary, tmp_path, [], "10", roots) as lab:
        stored = json.loads(lab.config_path.read_text())
        reported = reported_stair_light_address(lab)
        status, body = lab.request("POST", "/api/v1/stair-light/actions/activate", {})

        assert (status, body) == (200, {"ok": True, "address": address})
        assert_released_after_display_delay(lab.bus, address)
        # Home Assistant tracks the light at the address the agent reports;
        # it is the WHERE of the frames the agent sends.
        assert reported == address
    assert stored["device"]["stairLightDefaultAddress"] == ("" if roots else "10")
    assert "discoveryRoots" not in stored["activations"]


def test_a_cleared_stair_light_address_gives_way_to_the_station_s(station_binary: Path, tmp_path: Path) -> None:
    # Manual wrote its address at install; Automatic clears it without a reinstall.
    (tmp_path / "conf.xml").write_text(CONF_XML)
    with running(station_binary, tmp_path, [], "21") as lab:
        assert reported_stair_light_address(lab) == "21"
        auth = "/api/v1/maintenance/auth"
        assert lab.request("POST", auth, {"stairLightDefaultAddress": ""}, admin=True)[0] == 200
        assert reported_stair_light_address(lab) == "11"
        assert lab.request("POST", "/api/v1/stair-light/actions/activate", {}) == (200, {"ok": True, "address": "11"})
        assert_released_after_display_delay(lab.bus, "11")
        assert json.loads(lab.config_path.read_text())["device"]["stairLightDefaultAddress"] == ""
        # A save without the field keeps it; a new one replaces it.
        assert lab.request("POST", auth, {"mdnsEnabled": False}, admin=True)[0] == 200
        assert reported_stair_light_address(lab) == "11"
        assert lab.request("POST", auth, {"stairLightDefaultAddress": "21"}, admin=True)[0] == 200
        assert reported_stair_light_address(lab) == "21"


def test_a_stair_light_activation_releases_the_light_as_the_display_does(lab: Lab) -> None:
    status, body = lab.request("POST", "/api/v1/activations/stairs/actions/run", {})

    assert status == 200 and body["type"] == "stair_light"
    assert_released_after_display_delay(lab.bus, "11")


STORED_LIGHT = [
    {"id": "lamp", "name": "Lamp", "type": "light", "addressMode": "manual", "address": "20"},
    {"id": "front", "name": "Front", "type": "lock", "addressMode": "manual", "address": "21"},
]
ACTUATOR = [
    {"id": "gate", "name": "Gate opener", "type": "actuator", "addressMode": "manual", "address": "25"},
]


@pytest.mark.parametrize("lab", [STORED_LIGHT], indirect=True)
def test_a_stored_light_item_is_left_out_and_the_file_saved_without_it(lab: Lab) -> None:
    # "light" sent the stair-light frame; the lock frames at its address
    # (here outdoor unit 20) would open a door, so the item goes.
    text = lab.config_path.read_text()
    stored = json.loads(text)["activations"]["items"]
    status, body = lab.request("GET", "/api/v1/activations")
    run_status, _ = lab.request("POST", "/api/v1/activations/lamp/actions/run", {})

    assert [item["id"] for item in stored] == ["front"]
    assert '"light"' not in text and '"lamp"' not in text
    assert status == 200
    assert [(item["id"], item["type"]) for item in body["items"]] == [("front", "lock")]
    assert run_status == 404
    assert lab.bus.sent() == []


@pytest.mark.parametrize("lab", [ACTUATOR], indirect=True)
def test_an_actuator_is_pressed_and_released_with_the_lock_frames(lab: Lab) -> None:
    status, body = lab.request("POST", "/api/v1/activations/gate/actions/run", {})

    assert (status, body["type"]) == (200, "actuator")
    assert lab.bus.sent() == ["*8*19*25##", "*8*20*25##"]
    assert lab.bus.frames[1][0] - lab.bus.frames[0][0] >= 0.045


LOCK = [{"id": "gate_lock", "name": "Gate", "type": "lock", "addressMode": "manual", "address": "20"}]


@pytest.mark.parametrize("lab", [LOCK], indirect=True)
def test_a_lock_names_its_outdoor_unit_on_the_first_request(lab: Lab) -> None:
    # Nothing read the outdoor units before: the first answer names the unit
    # whose lock it is, as every later one does.
    first = lab.request("GET", "/api/v1/activations")
    assert lab.request("GET", "/api/v1/outdoor-units")[0] == 200
    later = lab.request("GET", "/api/v1/activations")

    assert first[0] == 200
    assert [(item["id"], item["unit"]) for item in first[1]["items"]] == [("gate_lock", "20")]
    assert first == later

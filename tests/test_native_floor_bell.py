"""Physical GPIO floor bell: exercise the real native loop with an evdev stand-in."""

import json
import os
import struct
import subprocess
import time
from pathlib import Path

import pytest

from native_agent.test.smoke import (
    TOKEN,
    CallbackServer,
    api_get,
    api_post,
    callback_url,
    free_tcp_ports,
    managed_tcp_server,
    wait_for_health,
)

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
TOPIC = "floor_bell.pressed"


@pytest.fixture(scope="module")
def binary(tmp_path_factory):
    build = tmp_path_factory.mktemp("floor-build")
    paths = {"C300X_DEVICE_INFO_XML": "identity", "C300X_FIRMWARE_INFO_XML": "identity",
             "C300X_QT5_DISPLAY_MARKER": "qt5", "C300X_C100X_DISPLAY_MARKER": "c100x",
             "C300X_FLOOR_INPUT_DIR": "input"}
    defs = " ".join(f'-D{k}=\\"{v}\\"' for k, v in paths.items())
    subprocess.run(["make", "-C", NATIVE, "-j2", f"BUILD_DIR={build}",
                    "--eval", f"{build}/host/%.o: CFLAGS += {defs}",
                    "--eval", f"{build}/host/floor_bell.o: CFLAGS += -Dioctl=floor_test_ioctl",
                    "LDFLAGS=-pthread -ldl test/floor_bell_evdev.c", "all"],
                   check=True, capture_output=True, timeout=180)
    return build / "host/c300x-agent-native"


@pytest.mark.parametrize("model,version,nodes,code,fault,available", [
    ("C300X", "1.7.19", [2], 6, "", True),
    ("C300X", "2.0.2", [2], 6, "held", True),
    ("C300X", "3.0.6", [2], 6, "", True),
    ("C100X", "1.5.8", [1], 213, "", True),
    ("C100X", "1.5.8", [0], 213, "", True),
    ("C100X", "1.5.8", [0, 1], 213, "", False),
    ("C100X", "1.5.8", [0], 6, "", False),
    ("C300X", "1.7.19", [2], 6, "foreign", False),
    ("C300X", "1.7.19", [2], 6, "mismatch", False),
    ("C300X", "1.7.18", [2], 6, "", False),
    ("C300X", "1.7.19", [], 6, "", False),
])
def test_floor_input(binary, tmp_path, model, version, nodes, code, fault, available):
    (tmp_path / "identity").write_text(
        f"<webserver_type>{model}</webserver_type><ver_webserver>{version}</ver_webserver>")
    if model == "C100X" or fault == "mismatch":
        (tmp_path / "c100x").touch()
    if version == "3.0.6" or model == "C100X":
        (tmp_path / "qt5").touch()
    api, ui, own = free_tcp_ports(3)
    config = tmp_path / "config"
    config.write_text(json.dumps({
        "api": {"token": TOKEN}, "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
        "video": {"enabled": False}, "systemMetrics": {"enabled": False},
        "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
        "mqtt": {"enabled": False}, "mdns": {"enabled": False}, "events": {"udp": {"enabled": False}},
        "memos": {"enabled": False}, "answeringMachine": {"messages": {"enabled": False}},
    }))
    (tmp_path / "input").mkdir()
    fds = []
    for idx in nodes:
        path = tmp_path / "input" / f"event{idx}"
        os.mkfifo(path)
        fds.append(os.open(path, os.O_RDWR | os.O_NONBLOCK))
    env = {**os.environ, "FLOOR_TEST_CODE": str(code)}
    if fault:
        env[f"FLOOR_TEST_{fault.upper()}"] = "1"
    proc = subprocess.Popen([binary, "--config", config], cwd=tmp_path, env=env)
    try:
        wait_for_health(api)
        def caps():
            return api_get(api, "/api/v1/capabilities")["capabilities"]["floor_bell"]
        assert caps() is available
        if not available:
            return
        with managed_tcp_server(CallbackServer()) as server:
            api_post(api, "/api/v1/events/subscriptions", {
                "callback_url": callback_url(server), "token": "floor", "events": [TOPIC, "doorbell.pressed"],
            }, expected_status=201)
            def event(kind, key, value):
                return struct.pack("@llHHi", 0, 0, kind, key, value)
            def key(value):
                return event(1, code, value)
            # Baseline may already be down. Resync does not synthesize a press.
            held_duplicate = key(1) if fault == "held" else b""
            os.write(fds[0], held_duplicate + event(0, 3, 0) + key(1) + event(0, 0, 0)
                     + key(0) + event(1, code + 1, 1) + key(1) + key(1) + key(2)
                     + key(0) + key(0) + key(1) + key(0))
            deadline = time.monotonic() + 4
            while len(server.requests) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            events = api_get(api, "/api/v1/events/recent")["events"]
            assert [e["type"] for e in events] == [TOPIC, TOPIC]
            assert all(e["data"] == {} and not e["snapshot"] for e in events)
            assert len(server.requests) == 2
            calls = api_get(api, "/api/v1/calls")
            assert calls["current_call_id"] is None and calls["calls"] == []
            os.close(fds.pop())
            deadline = time.monotonic() + 3
            while caps() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert not caps()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        for fd in fds:
            os.close(fd)

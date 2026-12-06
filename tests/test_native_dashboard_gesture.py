"""Use the native UI route with a stand-in player and a paired loopback renderer."""

import hmac
import json
import os
import secrets
import signal
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from test_native_livecam import RING, UI_HEADERS, send_udp_event, start_lab, stop_lab
from test_native_livecam import binary as binary
from test_native_livecam import preload as preload

STATION = "c300x-000000000001"
SECRET = "local-renderer-fixture-" * 2
CAMERA = "ha_dashboard"


@pytest.fixture
def station(binary, preload, tmp_path):
    lab = start_lab(binary, preload, tmp_path, extra_config={
        "device": {"stationId": STATION}, "maintenance": {"enabled": False, "adminToken": SECRET},
    })
    try:
        yield lab
    finally:
        stop_lab(lab)


class Renderer:
    def __init__(self):
        self.events = []
        self.peers = []
        self.idle_timeout = None
        self.received = threading.Event()
        self.end = threading.Event()
        self.ack = threading.Event()
        self.ack.set()
        self.status = 204
        renderer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                self.connection.settimeout(renderer.idle_timeout)

            def do_POST(self):
                assert self.path == "/touch"
                event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                renderer.events.append(event)
                renderer.peers.append(self.client_address)
                renderer.received.set()
                if event["type"] == "up":
                    renderer.end.set()
                assert renderer.ack.wait(4)
                self.send_response(renderer.status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"https://127.0.0.1:{self.server.server_port}/touch"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
        context.set_ciphers("PSK-AES128-GCM-SHA256")
        key = hmac.digest(SECRET.encode(), f"c300x-dashboard-touch-psk-v1\n{STATION}\n{self.url}".encode(), "sha256")
        context.set_psk_server_callback(lambda who: key if who == STATION else b"")
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()

    def close(self):
        self.ack.set()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()


@pytest.fixture
def renderer():
    peer = Renderer()
    try:
        yield peer
    finally:
        peer.close()


def start(station):
    if not station.cameras:
        station.camera(CAMERA)
    view = secrets.token_hex(16)
    station.ui("start", {"id": CAMERA, "plane": "page"}, headers=view_headers(view))
    station.wait_state("playing")
    return view


def view_headers(view):
    return {**UI_HEADERS, "X-C300X-Touch-View": view}


def touch(station, renderer, view, phase, x=10, y=20, finger=1, **headers):
    conn = HTTPConnection("127.0.0.1", station.ui_port, timeout=5)
    try:
        body = {"type": phase} if phase == "hold" else {"type": phase, "x": x, "y": y}
        conn.request("POST", "/ui/dashboard-touch", json.dumps(body), {
            "X-C300X-UI": "1", "X-C300X-Touch-URL": renderer.url, "X-C300X-Gesture": f"{view}/{finger}",
            **headers,
        })
        reply = conn.getresponse()
        reply.read()
        return reply.status
    finally:
        conn.close()


@pytest.mark.parametrize("displace", ["ring", "page", "player"])
def test_stopping_the_view_ends_only_its_confirmed_gesture(station, renderer, displace):
    view = start(station)
    assert touch(station, renderer, view, "down") == 204
    assert touch(station, renderer, view, "move", 30, 40) == 204
    if displace == "ring":
        send_udp_event(station.udp_port, RING)
    elif displace == "page":
        station.ui("stop", headers=view_headers(view))
    else:
        os.kill(int((station.dir / "player.pid").read_text()), signal.SIGTERM)
    station.wait_state("idle")
    assert renderer.end.wait(1), "the paired renderer still holds the finger"
    for phase in ("up", "move", "down"):
        assert touch(station, renderer, view, phase) == 403
    station.ui("stop")
    assert renderer.events == [
        {"type": "down", "x": 10, "y": 20}, {"type": "move", "x": 30, "y": 40}, {"type": "up", "x": 30, "y": 40},
    ]


@pytest.mark.parametrize("ack", [204, 400])
def test_stop_during_a_down_waits_for_the_renderer_ack(station, renderer, ack):
    view = start(station)
    renderer.status = ack
    renderer.ack.clear()
    with ThreadPoolExecutor(1) as pool:
        down = pool.submit(touch, station, renderer, view, "down")
        assert renderer.received.wait(1)
        station.ui("stop", headers=view_headers(view))
        assert not renderer.end.is_set()
        if ack == 204:
            replacement = start(station)
            assert touch(station, renderer, replacement, "down") == 409
            assert touch(station, renderer, view, "up") == 403
        renderer.ack.set()
        assert down.result() == (204 if ack == 204 else 502)
    assert renderer.end.wait(0.5) == (ack == 204)
    assert [event["type"] for event in renderer.events] == (["down", "up"] if ack == 204 else ["down"])


def test_only_the_original_view_finger_and_renderer_can_continue(station, renderer):
    a = start(station)
    assert touch(station, renderer, a, "up") == 409
    assert touch(station, renderer, a, "down") == 204
    other = Renderer()
    try:
        assert touch(station, other, a, "up") == 409
        assert touch(station, other, a, "hold") == 409
        assert touch(station, renderer, a, "hold", finger=2) == 409
        assert touch(station, renderer, a, "up", finger=2) == 409
        assert touch(station, renderer, a, "down", finger=2) == 409
        # Replace the *same* dashboard camera and touch URL. Finger numbers restart per view.
        b = start(station)
        assert b != a and renderer.end.wait(1)
        assert touch(station, renderer, a, "down") == 403
        assert touch(station, renderer, a, "hold") == 403
        assert touch(station, renderer, b, "down", Origin="http://localhost") == 403
        assert touch(station, renderer, b, "down", **{"X-C300X-Gesture": ""}) == 403
        assert touch(station, renderer, b, "down") == 204
        for action in ("stop", "keepalive"):
            station.ui(action, headers=view_headers(a), status=409)
            station.ui(action, status=409)
        assert touch(station, renderer, a, "up") == 403
        assert touch(station, renderer, b, "up", 50, 60) == 204
        assert touch(station, renderer, b, "down") == 409
        assert touch(station, renderer, b, "down", finger=3) == 204
        assert touch(station, renderer, b, "up", finger=3) == 204
        assert touch(station, renderer, b, "down", finger=2) == 409
        station.ui("stop", headers=view_headers(b))
        assert [e["type"] for e in renderer.events] == ["down", "up", "down", "up", "down", "up"]
        assert renderer.events[3] == {"type": "up", "x": 50, "y": 60}
        assert other.events == []
    finally:
        other.close()


@pytest.mark.parametrize("phase", ["move", "up", "hold"])
def test_stop_while_the_last_event_is_in_flight(station, renderer, phase):
    view = start(station)
    assert touch(station, renderer, view, "down") == 204
    renderer.received.clear()
    renderer.ack.clear()
    with ThreadPoolExecutor(1) as pool:
        last = pool.submit(touch, station, renderer, view, phase, 35, 45)
        assert renderer.received.wait(1)
        station.ui("stop", headers=view_headers(view))
        renderer.ack.set()
        assert last.result() == 204
    assert renderer.end.wait(1)
    x, y = (10, 20) if phase == "hold" else (35, 45)
    assert renderer.events[-1] == {"type": "up", "x": x, "y": y}
    middle = {"move": ["move"], "up": [], "hold": ["pair_check"]}[phase]
    assert [e["type"] for e in renderer.events] == ["down", *middle, "up"]


def test_stationary_press_releases_on_its_original_tls_connection(station, renderer):
    renderer.idle_timeout = 5.0
    view = start(station)
    assert touch(station, renderer, view, "down") == 204
    replies = []
    for _ in range(3):
        time.sleep(2.1)
        station.ui("keepalive", headers=view_headers(view))
        replies.append(touch(station, renderer, view, "hold"))
    assert touch(station, renderer, view, "up") == 204, "the original connection expired during a stationary press"
    assert replies == [204, 204, 204]
    assert len(set(renderer.peers)) == 1
    assert renderer.events == [
        {"type": "down", "x": 10, "y": 20}, *[{"type": "pair_check"}] * 3, {"type": "up", "x": 10, "y": 20},
    ]
    assert touch(station, renderer, view, "hold") == 409


def test_a_lost_peer_is_not_replaced_for_the_final_release(station, renderer):
    view = start(station)
    assert touch(station, renderer, view, "down") == 204
    renderer.status = 400
    assert touch(station, renderer, view, "move") == 502
    renderer.status = 204
    assert touch(station, renderer, view, "hold") == 502
    station.ui("stop", headers=view_headers(view))
    assert not renderer.end.wait(0.3)
    assert [e["type"] for e in renderer.events] == ["down", "move"]

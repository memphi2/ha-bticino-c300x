"""The Page 0 back button asks the paired renderer to step back one page."""

import json
from http.client import HTTPConnection

from test_native_dashboard_gesture import renderer as renderer
from test_native_dashboard_gesture import start, touch
from test_native_dashboard_gesture import station as station
from test_native_livecam import binary as binary
from test_native_livecam import preload as preload


def back(station, renderer, view, finger=1):
    conn = HTTPConnection("127.0.0.1", station.ui_port, timeout=5)
    try:
        conn.request("POST", "/ui/dashboard-touch", json.dumps({"type": "back"}), {
            "X-C300X-UI": "1", "X-C300X-Touch-URL": renderer.url, "X-C300X-Gesture": f"{view}/{finger}",
        })
        reply = conn.getresponse()
        body = reply.read()
        return reply.status, (json.loads(body) if reply.status == 200 else None)
    finally:
        conn.close()


def test_back_reports_that_the_renderer_went_back(station, renderer):
    view = start(station)
    assert back(station, renderer, view) == (200, {"ok": True, "back": True})
    assert renderer.events == [{"type": "back"}]


def test_back_reports_nowhere_to_go_and_keeps_the_connection(station, renderer):
    view = start(station)
    renderer.status = 409
    assert back(station, renderer, view) == (200, {"ok": True, "back": False})
    renderer.status = 204
    assert touch(station, renderer, view, "down", finger=2) == 204
    assert touch(station, renderer, view, "up", finger=2) == 204
    assert renderer.events == [{"type": "back"}, {"type": "down", "x": 10, "y": 20}, {"type": "up", "x": 10, "y": 20}]
    assert len(set(renderer.peers)) == 1, "the empty 409 closed the renderer connection"


def test_back_relay_failure_is_a_bad_gateway(station, renderer):
    view = start(station)
    renderer.status = 400
    assert back(station, renderer, view) == (502, None)
    assert renderer.events == [{"type": "back"}]


def test_back_is_refused_while_a_finger_is_held(station, renderer):
    view = start(station)
    assert touch(station, renderer, view, "down") == 204
    assert back(station, renderer, view) == (409, None)
    assert touch(station, renderer, view, "up") == 204
    assert back(station, renderer, view) == (200, {"ok": True, "back": True})
    assert [event["type"] for event in renderer.events] == ["down", "up", "back"]


def test_a_finger_input_still_fails_on_a_refusal(station, renderer):
    view = start(station)
    renderer.status = 409
    assert touch(station, renderer, view, "down") == 502
    renderer.status = 204
    assert touch(station, renderer, view, "down", finger=2) == 204
    assert touch(station, renderer, view, "up", finger=2) == 204
    assert [event["type"] for event in renderer.events] == ["down", "down", "up"]
    assert len(set(renderer.peers)) == 2, "a refused finger must drop the renderer connection"

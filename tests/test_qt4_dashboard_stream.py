"""The HA dashboard page shown on the station's own Qt 4.8, with a stand-in agent and still picture server.

Optional and local (see tests/qt4_render.py); run it once with the 1.7.19 and once with the 2.0.2
system image. The video itself is not there: the station's colour key function is a stand-in that
reports what it was asked to key and writes key pixels into the framebuffer file, where Qt can paint
over them as it does on the station. C300X_LIVE_SHOTS names a folder for pictures of the screen as
the station shows it, the stand-in video being the still picture itself, and of the keyed pixels
(light blue, "-key").
"""

from __future__ import annotations

import itertools
import json
import os
import threading
from pathlib import Path

import pytest
import qt4_render
from test_qt4_live_camera import KEY, SCREEN_STATE, notice, png, unkeyed, warnings

ROOT = Path(__file__).resolve().parents[1]
CAMERA = "ha_dashboard.0123456789abcdef"
WIDTH, HEIGHT = 800, 480


def still_pixel(column: int, row: int) -> bytes:
    """The renderer's picture: red grows to the right, green downwards, so each place can be told apart."""
    return bytes((column * 255 // (WIDTH - 1), row * 255 // (HEIGHT - 1), 0x90))


STILL = b"".join(still_pixel(column, row) for row in range(HEIGHT) for column in range(WIDTH))


@pytest.fixture(scope="module")
def station():
    paths = qt4_render.environment()
    if paths is None:
        pytest.skip("Optional Qt 4 render: needs C300X_QT4_" + "/".join(qt4_render.NAMES) + " and an ARM compiler")
    station = qt4_render.Station(paths)
    yield station
    station.close()


def status(state: str, result: str = "") -> dict[str, object]:
    viewing = state != "idle"
    return {"ok": True, "supported": True, "state": state, "camera": CAMERA if viewing else None,
            "plane": "page" if viewing else None, "result": result, "max_cameras": 8, "cameras": [CAMERA]}


def view(station, name: str, *, navigation: str = "tabs", play: int = 10, shot: int = 18, tap: int = 0, next_page: int = 0,
         alert: int = 0, off: int = 0, last: int = 24) -> dict[str, object]:
    """Open the page on the HA dashboard page and tell what it showed and asked for.

    The stream plays from step ``play`` on (each step is 250 ms); before that the agent answers "starting".
    """
    asked: list[str] = []
    playing = threading.Event()
    frame = station.work / "frame.fb"
    keys: list[tuple[int, int, int, int]] = []
    lost: list[list[int]] = []
    frames: dict[str, bytes] = {}
    lock = threading.Lock()
    shots = os.environ.get("C300X_LIVE_SHOTS")
    ended = threading.Event()
    alerted = threading.Event()
    polls = itertools.count(1)
    latest = [0]
    tile = {"kind": "image", "source": "images/homepage_bar.svg", "caption": "Flur", "width": 380, "height": 120}

    def screen(data: bytes) -> bytes:
        """What the station shows: the video, here the still picture, where the key is."""
        return b"".join(STILL[at // 4 * 3:at // 4 * 3 + 3] if data[at:at + 4] == KEY else data[at:at + 3][::-1]
                        for at in range(0, len(data), 4))

    class Recorded(dict):
        def get(self, key, default=None):  # type: ignore[no-untyped-def]
            asked.append(key)
            if key == "/ui/events/next":
                ended.wait(60)
                return 200, {"ok": True, "changed": False, "revision": 0}
            if key == "/probe/play":
                playing.set()
                return 200, {"ok": True}
            if key == "/ui/livecam/keepalive":
                return 200, status("playing" if playing.is_set() else "starting")
            if key.startswith("/probe/frame/"):
                with lock:
                    data = frame.read_bytes()[:WIDTH * HEIGHT * 4]
                    frames[key.rsplit("/", 1)[1]] = data
                    if shots:
                        stage = key.rsplit("/", 1)[1]
                        (Path(shots) / f"{name}-{stage}.png").write_bytes(png(WIDTH, HEIGHT, screen(data)))
                        mask = b"".join(b"\x60\xb0\xe0" if data[at:at + 4] == KEY else data[at:at + 3][::-1]
                                        for at in range(0, len(data), 4))
                        (Path(shots) / f"{name}-{stage}-key.png").write_bytes(png(WIDTH, HEIGHT, mask))
                return 200, {"ok": True}
            if key.startswith("/probe/key/"):
                with lock, frame.open("r+b") as fb:
                    if len(keys) == 1:
                        lost.append(unkeyed(fb.read(WIDTH * HEIGHT * 4), keys))
                    left, top, wide, high = (int(float(value)) for value in key.rsplit("/", 1)[1].split(","))
                    keys.append((left, top, wide, high))
                    for row in range(top, top + high):
                        fb.seek((row * WIDTH + left) * 4)
                        fb.write(KEY * wide)
                return 200, {"ok": True}
            if key == "/probe/alert":
                alerted.set()
                return 200, {"ok": True}
            if key == "/ui/alerts/next":
                poll = latest[0] = next(polls)
                while not ended.is_set() and latest[0] == poll:
                    if alerted.wait(0.05) and latest[0] == poll:
                        alerted.clear()
                        return 200, notice()
                return 404, {"ok": False}
            return super().get(key, default)

    answers: dict[str, tuple[int, dict[str, object] | bytes]] = {
        "/ui/events/status": (200, {"ok": True, "revision": 0}),
        "/ui/livecam/start": (200, status("starting")),
        "/ui/livecam/stop": (200, status("idle", "stopped")),
        "/dashboard.png": (200, png(WIDTH, HEIGHT, STILL)),
    }
    recorded = Recorded(answers)
    agent = qt4_render.Agent(recorded)
    still = agent.url + "/dashboard.png"
    recorded["/homeassistant"] = (200, {"revision": "r1", "navigation": navigation, "data": {"pages": [
        {"title": "Garten", "stream": {"camera": CAMERA, "still": still}},
        {"title": "Flur", "items": [tile]},
    ]}})
    try:
        source = (ROOT / "tests/qml/dashboard_stream_qt4.qml").read_text()
        values = {"LANGUAGE": "de", "BASE": agent.url, "PLAY": str(play), "SHOT": str(shot), "TAP": str(tap),
                  "NEXT": str(next_page), "ALERT": str(alert), "OFF": str(off), "LAST": str(last)}
        for key, value in values.items():
            source = source.replace(f"@{key}@", value)
        picture = Path(shots) / f"{name}-qt.png" if shots else None
        output = station.show("ProbeDashboardStream", source, 250 * last + 400, picture, SCREEN_STATE)
    finally:
        ended.set()
        agent.close()
    assert "C300X_STREAM_QT4_DONE" in output, output[-1500:]
    reports = [json.loads(line.split("C300X_STREAM_QT4 ", 1)[1]) for line in output.splitlines() if "C300X_STREAM_QT4 " in line]
    keyed = [json.loads(line.split("C300X_STREAM_QT4_KEY ", 1)[1]) for line in output.splitlines()
             if "C300X_STREAM_QT4_KEY " in line]
    held = [line for line in output.splitlines() if "C300X_STREAM_QT4_SCREEN " in line]
    return {"stages": {report["stage"]: report for report in reports}, "keyed": keyed, "held": held, "output": output,
            "asked": [path for path in asked if path.startswith("/ui/livecam/")], "stills": asked.count("/dashboard.png"),
            "frames": frames, "lost": lost}


def pixel(data: bytes, column: int, row: int) -> bytes:
    at = (row * WIDTH + column) * 4
    return data[at:at + 3][::-1]


def close_to(seen: bytes, wanted: bytes) -> bool:
    return all(abs(a - b) <= 8 for a, b in zip(seen, wanted, strict=True))


def overlaps(a: list[float], b: list[float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


@pytest.mark.parametrize("navigation", ["tabs", "pager"])
def test_the_still_shows_at_once_in_the_content_area_on_qt4(station, navigation):
    shown = view(station, f"{navigation}-still", navigation=navigation, play=0, last=12)
    page = shown["stages"]["page"]
    assert page["shown"] and page["visible"] and not page["playing"] and page["camera"] == CAMERA
    assert page["picture"] == 1 and page["pictureShown"] is True, "the still is loaded and shown while the stream starts"
    assert shown["stills"] == 1
    assert shown["asked"][0] == "/ui/livecam/start" and set(shown["asked"][1:]) == {"/ui/livecam/keepalive"}
    assert shown["keyed"] == [], "nothing is keyed before the stream plays"
    left, top, width, height = page["area"]
    assert left == 0 and width == WIDTH and height > 200
    data = shown["frames"]["page"]
    for column, row in ((5, top + 3), (400, top + height // 2), (795, top + height - 3)):
        assert close_to(pixel(data, column, row), still_pixel(column, row)), (column, row)
    assert not close_to(pixel(data, 400, top - 30), still_pixel(400, top - 30)), "the heading is the page's own"
    assert page["title"] == "Garten" and page["active"] is True and page["online"] is True
    assert shown["held"] == [], "the screen is not held on"
    assert warnings(shown["output"]) == []


@pytest.mark.parametrize("navigation", ["tabs", "pager"])
def test_the_stream_is_keyed_in_the_content_area_and_the_navigation_stays_on_qt4(station, navigation):
    shown = view(station, f"{navigation}-playing", navigation=navigation, tap=20, last=32)
    stages = shown["stages"]
    playing = stages["playing"]
    assert playing["shown"] and playing["playing"] and playing["pictureShown"] is False
    area = playing["area"]
    assert len(shown["keyed"]) >= 2, "keyed at the first picture and again with a keepalive"
    assert all(key == [area[0], area[1], area[2], area[3]] for key in shown["keyed"]), shown["keyed"]
    assert shown["lost"] == [[]], "nothing painted over the video between two keys"
    navigation_box = playing["tabs"] if navigation == "tabs" else playing["pager"]
    assert navigation_box, "the page's own navigation is shown"
    assert not overlaps(area, navigation_box) and not overlaps(area, playing["button"])
    assert area[1] + area[3] <= navigation_box[1]
    data = shown["frames"]["playing"]
    centre = (400, area[1] + area[3] // 2)
    assert data[(centre[1] * WIDTH + centre[0]) * 4:(centre[1] * WIDTH + centre[0] + 1) * 4] == KEY
    assert pixel(data, 400, navigation_box[1] + navigation_box[3] // 2) != KEY[:3][::-1]
    assert stages["tap"]["shown"] and stages["tap"]["playing"], "a tap on the stream does nothing"
    assert shown["asked"].count("/ui/livecam/start") == 1 and "/ui/livecam/stop" not in shown["asked"]
    assert shown["held"] == []
    assert warnings(shown["output"]) == []


@pytest.mark.parametrize("navigation", ["tabs", "pager"])
def test_leaving_the_page_stops_the_stream_and_coming_back_starts_it_with_a_fresh_still_on_qt4(station, navigation):
    shown = view(station, f"{navigation}-leave", navigation=navigation, next_page=20, last=36)
    stages = shown["stages"]
    assert stages["before next"]["playing"] is True
    following = stages["next"]
    assert following["index"] == 1 and following["title"] == "Flur", "the navigation reached the next page"
    assert following["shown"] is False and following["visible"] is False and following["camera"] == ""
    assert shown["asked"].count("/ui/livecam/stop") == 1
    data = shown["frames"]["next"]
    assert KEY not in [data[at:at + 4] for at in range(0, len(data), 4 * 997)], "no key left on the next page"
    back = stages["back again"]
    assert back["index"] == 0 and back["shown"] is True and back["picture"] == 1
    assert shown["stills"] == 2, "the still is fetched again"
    assert shown["asked"].count("/ui/livecam/start") == 2
    stop = shown["asked"].index("/ui/livecam/stop")
    assert "/ui/livecam/start" in shown["asked"][stop:]
    assert warnings(shown["output"]) == []


def test_an_alert_stops_the_stream_on_qt4(station):
    shown = view(station, "alert", alert=20, last=40)
    stages = shown["stages"]
    assert stages["before alert"]["playing"] is True
    alerted = stages["alert"]
    assert alerted["alert"] == "Wasser im Keller"
    assert alerted["shown"] is False and alerted["playing"] is False and alerted["pictureShown"] is True
    assert shown["asked"].count("/ui/livecam/stop") == 1
    lines = shown["output"].splitlines()
    at = next(index for index, line in enumerate(lines) if '"stage":"alert"' in line)
    assert not any("C300X_STREAM_QT4_KEY " in line for line in lines[at:]), "nothing is keyed over the alert"
    assert warnings(shown["output"]) == []


def test_standby_stops_the_stream_on_qt4(station):
    shown = view(station, "standby", off=20, last=30)
    stages = shown["stages"]
    assert stages["before off"]["playing"] is True
    assert stages["off"]["shown"] is False and stages["off"]["active"] is False
    assert stages["last"]["shown"] is False
    assert shown["asked"][-1] == "/ui/livecam/stop" and shown["asked"].count("/ui/livecam/stop") == 1
    count = len(shown["keyed"])
    lines = shown["output"].splitlines()
    at = next(index for index, line in enumerate(lines) if '"stage":"off"' in line)
    assert sum("C300X_STREAM_QT4_KEY " in line for line in lines[:at]) == count, "no key after standby"
    assert shown["held"] == []
    assert warnings(shown["output"]) == []


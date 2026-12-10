"""The HA dashboard page shown on the station's own Qt 4.8, with stand-ins for the agent and the renderer.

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
import time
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


class Touches:
    """Observe the gesture at the station agent's loopback boundary."""

    url = "https://192.0.2.10:8566/touch"

    def __init__(self, delay):
        self.delay = delay
        self.posted = []
        self.times = []
        self.current = threading.local()

    def post(self, path, headers, body):
        if path != "/ui/dashboard-touch":
            return
        assert headers["X-C300X-Touch-URL"] == self.url and headers["X-C300X-UI"] == "1"
        came = time.monotonic()
        self.posted.append((path, headers.get("Content-Type"), json.loads(body)))
        self.current.kind = json.loads(body).get("type")
        time.sleep(self.delay)
        self.times.append((came, time.monotonic()))


# Where the handover is watched: the middle, the heading, the tab bar and a corner of the screen. The
# emulator draws its mouse pointer at (400, 240), so the middle is read beside it.
SAMPLES = ((300, 200), (400, 40), (400, 450), (790, 10))


def view(station, name: str, *, play: int = 10, shot: int = 18, touch: bool = True, gestures: int = 0, end: str = "",
         end_at: int = 0, alert: int = 0, off: int = 0, last: int = 24, touch_delay: float = 0.0, back: int = 0,
         held: int = 0, swipe: int = 0, swipe_points: str = "", stationary: int = 0, long: int = 0,
         went_back: dict[str, object] | None = None) -> dict[str, object]:
    """Open the page on the HA dashboard page and tell what it showed, asked for and sent.

    The stream plays from step ``play`` on (each step is 250 ms); before that the agent answers "starting".
    From the first "playing" answer until 400 ms after the first key the screen is read every 10 ms.
    """
    asked: list[str] = []
    playing = threading.Event()
    ended = threading.Event()
    frame = station.work / "frame.fb"
    keys: list[tuple[int, int, int, int]] = []
    keyed_at: list[float] = []
    lost: list[list[int]] = []
    frames: dict[str, bytes] = {}
    handover: list[list[bytes]] = []
    lock = threading.Lock()
    shots = os.environ.get("C300X_LIVE_SHOTS")
    done = threading.Event()
    alerted = threading.Event()
    polls = itertools.count(1)
    latest = [0]
    tile = {"kind": "image", "source": "images/homepage_bar.svg", "caption": "Flur", "width": 380, "height": 120}

    def screen(data: bytes) -> bytes:
        """What the station shows: the video, here the still picture, where the key is."""
        return b"".join(STILL[at // 4 * 3:at // 4 * 3 + 3] if data[at:at + 4] == KEY else data[at:at + 3][::-1]
                        for at in range(0, len(data), 4))

    def watch() -> None:
        while not done.is_set():
            data = frame.read_bytes()
            handover.append([data[(row * WIDTH + column) * 4:(row * WIDTH + column + 1) * 4] for column, row in SAMPLES])
            if keyed_at and time.monotonic() > keyed_at[0] + 0.4:
                return
            time.sleep(0.01)

    class Recorded(dict):
        def get(self, key, default=None):  # type: ignore[no-untyped-def]
            asked.append(key)
            if key == "/ui/events/next":
                done.wait(60)
                return 200, {"ok": True, "changed": False, "revision": 0}
            if key == "/probe/play":
                playing.set()
                return 200, {"ok": True}
            if key == "/probe/end":
                ended.set()
                return 200, {"ok": True}
            if key == "/ui/livecam/keepalive":
                if ended.is_set():
                    ended.clear()
                    # The station keys the screen before this request; the stand-in gets the key
                    # request in parallel, so it lets that one land first.
                    time.sleep(0.2)
                    with lock:
                        return 200, status("idle", end)
                if playing.is_set() and not handover:
                    handover.append([])
                    threading.Thread(target=watch, daemon=True).start()
                return 200, status("playing" if playing.is_set() else "starting")
            if key.startswith("/probe/frame/"):
                with lock:
                    data = frame.read_bytes()[:WIDTH * HEIGHT * 4]
                    stage = key.rsplit("/", 1)[1]
                    frames[stage] = data
                    if shots:
                        (Path(shots) / f"{name}-{stage}.png").write_bytes(png(WIDTH, HEIGHT, screen(data)))
                        mask = b"".join(b"\x60\xb0\xe0" if data[at:at + 4] == KEY else data[at:at + 3][::-1]
                                        for at in range(0, len(data), 4))
                        (Path(shots) / f"{name}-{stage}-key.png").write_bytes(png(WIDTH, HEIGHT, mask))
                return 200, {"ok": True}
            if key.startswith("/probe/key/"):
                with lock, frame.open("r+b") as fb:
                    left, top, wide, high = (int(float(value)) for value in key.rsplit("/", 1)[1].split(","))
                    if [left, top, wide, high] == FULL and keys and not lost:
                        lost.append(unkeyed(fb.read(WIDTH * HEIGHT * 4), keys))
                    keys.append((left, top, wide, high))
                    for row in range(top, top + high):
                        fb.seek((row * WIDTH + left) * 4)
                        fb.write(KEY * wide)
                    keyed_at.append(time.monotonic())
                return 200, {"ok": True}
            if key.startswith("/probe/mouse/"):
                values = [int(value) for value in key.rsplit("/", 1)[1].split(",")]
                station.touch(*zip(values[0::3], values[1::3], values[2::3], strict=True))
                return 200, {"ok": True}
            if key == "/ui/dashboard-touch" and getattr(touches.current, "kind", "") == "back":
                touches.current.kind = ""
                if went_back is None:
                    time.sleep(3)
                    return 200, {"ok": True, "back": False}
                return 200, went_back
            if key == "/probe/alert":
                alerted.set()
                return 200, {"ok": True}
            if key == "/ui/alerts/next":
                poll = latest[0] = next(polls)
                while not done.is_set() and latest[0] == poll:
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
    touches = Touches(touch_delay)
    recorded["/ui/dashboard-touch"] = (204, {})
    agent = qt4_render.Agent(recorded, on_post=touches.post)
    stream = {"camera": CAMERA, "still": agent.url + "/dashboard.png"}
    if touch:
        stream["touch"] = touches.url
    recorded["/homeassistant"] = (200, {"revision": "r1", "navigation": "tabs", "data": {"pages": [
        {"title": "Garten", "stream": stream},
        {"title": "Flur", "items": [tile]},
    ]}})
    try:
        source = (ROOT / "tests/qml/dashboard_stream_qt4.qml").read_text()
        values = {"LANGUAGE": "de", "BASE": agent.url, "PLAY": str(play), "SHOT": str(shot), "TOUCH": str(gestures),
                  "END": str(end_at), "ALERT": str(alert), "OFF": str(off), "LAST": str(last), "BACK": str(back),
                  "HELD": str(held), "LONG": str(long), "SWIPE": str(swipe), "SWIPE_POINTS": swipe_points, "STATIONARY": str(stationary)}
        for key, value in values.items():
            source = source.replace(f"@{key}@", value)
        picture = Path(shots) / f"{name}-qt.png" if shots else None
        output = station.show("ProbeDashboardStream", source, 250 * last + 400, picture, SCREEN_STATE)
    finally:
        done.set()
        agent.close()
    assert "C300X_STREAM_QT4_DONE" in output, output[-1500:]
    reports = [json.loads(line.split("C300X_STREAM_QT4 ", 1)[1]) for line in output.splitlines() if "C300X_STREAM_QT4 " in line]
    keyed = [json.loads(line.split("C300X_STREAM_QT4_KEY ", 1)[1]) for line in output.splitlines()
             if "C300X_STREAM_QT4_KEY " in line]
    held = [line for line in output.splitlines() if "C300X_STREAM_QT4_SCREEN " in line]
    tabs = [line.split("C300X_STREAM_QT4_TAB ", 1)[1] for line in output.splitlines() if "C300X_STREAM_QT4_TAB " in line]
    return {"stages": {report["stage"]: report for report in reports}, "keyed": keyed, "held": held, "tabs": tabs, "output": output,
            "asked": [path for path in asked if path.startswith("/ui/livecam/")], "stills": asked.count("/dashboard.png"),
            "frames": frames, "lost": lost, "touches": touches.posted, "touch_times": touches.times, "handover": [row for row in handover if row]}


def pixel(data: bytes, column: int, row: int) -> bytes:
    at = (row * WIDTH + column) * 4
    return data[at:at + 3][::-1]


def close_to(seen: bytes, wanted: bytes) -> bool:
    return all(abs(a - b) <= 8 for a, b in zip(seen, wanted, strict=True))


def full_still(data: bytes) -> bool:
    return all(close_to(pixel(data, column, row), still_pixel(column, row))
               for column, row in ((5, 3), (400, 40), (300, 200), (400, 450), (795, 476)))


def keyed_count(data: bytes) -> int:
    return sum(data[at:at + 4] == KEY for at in range(0, len(data), 4))


CIRCLE = [12, HEIGHT - 12 - 44, 44, 44]
FULL = [0, 0, WIDTH, HEIGHT]


def on_circle(column: int, row: int) -> bool:
    """The pixel is touched by the round back button's circle."""
    radius = CIRCLE[2] / 2
    middle_x, middle_y = CIRCLE[0] + radius, CIRCLE[1] + radius
    dx = max(0.0, column - middle_x, middle_x - column - 1)
    dy = max(0.0, row - middle_y, middle_y - row - 1)
    return dx * dx + dy * dy < radius * radius


CORNER = [(column, row) for row in range(HEIGHT - 100, HEIGHT) for column in range(100)]
DISC = {point for point in CORNER if on_circle(*point)}


def round_cut(keys: list[list[int]]) -> bool:
    """The keys cover every pixel but the circle's, once each."""
    covered = [0] * (WIDTH * HEIGHT)
    for left, top, wide, high in keys:
        for row in range(top, top + high):
            for column in range(left, left + wide):
                covered[row * WIDTH + column] += 1
    return all(covered[row * WIDTH + column] == (0 if (column, row) in DISC else 1)
               for row in range(HEIGHT) for column in range(WIDTH))


def circle_drawn(data: bytes) -> bool:
    """The round back button is on screen: its middle is neither the video nor the still, and the
    corners of its square show the video (the key)."""
    column, row = CIRCLE[0] + CIRCLE[2] // 2, CIRCLE[1] + CIRCLE[3] // 2
    at = (row * WIDTH + column) * 4
    corners = [(CIRCLE[0] + x, CIRCLE[1] + y) for x in (0, 2, CIRCLE[2] - 3, CIRCLE[2] - 1) for y in (0, 2, CIRCLE[3] - 3, CIRCLE[3] - 1)]
    return data[at:at + 4] != KEY and not close_to(pixel(data, column, row), still_pixel(column, row)) and \
        all(data[(y * WIDTH + x) * 4:(y * WIDTH + x + 1) * 4] == KEY for x, y in corners)


def only_circle(data: bytes) -> bool:
    """In the corner of the screen nothing but the circle is left out of the key."""
    return {(x, y) for x, y in CORNER if data[(y * WIDTH + x) * 4:(y * WIDTH + x + 1) * 4] != KEY} == DISC


def test_the_still_fills_the_screen_at_once_on_qt4(station):
    shown = view(station, "still", play=0, last=20)
    page = shown["stages"]["page"]
    assert page["shown"] and page["visible"] and not page["playing"] and page["camera"] == CAMERA
    assert page["area"] == [0, 0, WIDTH, HEIGHT] and page["pictures"] == 1 and page["picture"] == 1
    assert shown["stills"] == 1
    assert full_still(shown["frames"]["page"]), "the still covers the heading and the tab bar too"
    assert page["backShown"] and page["circleVisible"] and page["circle"] == CIRCLE, "the round back button when the page opens"
    assert page["vendorZ"] < page["z"], "the vendor's back button stays under the stream"
    middle = (CIRCLE[0] + CIRCLE[2] // 2, CIRCLE[1] + CIRCLE[3] // 2)
    assert not close_to(pixel(shown["frames"]["page"], *middle), still_pixel(*middle)), "drawn over the still"
    last = shown["stages"]["last"]
    assert last["backShown"] is False and last["circleVisible"] is False, "hidden 3 s later"
    assert full_still(shown["frames"]["last"]) and close_to(pixel(shown["frames"]["last"], *middle), still_pixel(*middle))
    assert shown["asked"][0] == "/ui/livecam/start" and set(shown["asked"][1:]) == {"/ui/livecam/keepalive"}
    assert shown["keyed"] == [], "nothing is keyed before the stream plays"
    assert shown["held"] == [], "the screen is not held on"
    assert warnings(shown["output"]) == []


def test_the_stream_is_keyed_around_the_round_back_button_then_on_the_whole_screen_on_qt4(station):
    shown = view(station, "playing", last=26)
    playing = shown["stages"]["playing"]
    assert playing["shown"] and playing["playing"]
    assert playing["backShown"] is False, "hidden 3 s after the page opened"
    keys = shown["keyed"]
    first = keys.index(FULL)
    assert round_cut(keys[:first]), "while the button is shown, everything but the round button is keyed"
    assert len(keys) >= first + 2 and all(key == FULL for key in keys[first:]), keys
    assert keyed_count(shown["frames"]["playing"]) == WIDTH * HEIGHT, "hidden: every pixel shows the video"
    lost = shown["lost"][0]
    assert lost == [] or (lost[0] >= CIRCLE[0] - 3 and lost[1] >= CIRCLE[1] - 3 and lost[2] <= CIRCLE[0] + CIRCLE[2] + 3
                          and lost[3] <= CIRCLE[1] + CIRCLE[3] + 3), \
        "between two keys only Qt's repaint of the hidden button's square touches the video"
    assert playing["pictures"] == 1, "the still stays painted under the key"
    assert shown["held"] == []
    assert warnings(shown["output"]) == []


def test_no_black_between_the_still_and_the_video_on_qt4(station):
    shown = view(station, "handover", last=22)
    rows = shown["handover"]
    assert len(rows) >= 10, "the screen was read during the handover"
    black = [row for row in rows if any(all(value < 8 for value in sample[:3]) and sample != KEY for sample in row)]
    assert black == [], f"{len(black)} of {len(rows)} reads show black"
    assert any(all(sample == KEY for sample in row) for row in rows), "the video was keyed in the end"
    assert any(all(sample != KEY for sample in row) for row in rows), "the still was there before"


def moving_finger(shown: dict) -> tuple[list[dict], list[float]]:
    """The finger as the renderer got it: pressed, moved up for a second, lifted; and when each move came."""

    touches = shown["touches"]
    assert {(path, kind.split(";")[0]) for path, kind, _ in touches} == {("/ui/dashboard-touch", "application/json")}
    bodies = [body for _, _, body in touches]
    assert bodies[0] == {"type": "down", "x": 100, "y": 301}
    assert [body["type"] for body in bodies] == ["down"] + ["move"] * (len(bodies) - 2) + ["up"]
    ys = [body["y"] for body in bodies]
    assert all(body["x"] == 100 for body in bodies)
    assert ys == sorted(ys, reverse=True) and len(set(ys[1:-1])) == len(ys) - 2, ys
    came = [at for at, _ in shown["touch_times"]]
    return bodies, came[1:-1]


def test_a_finger_goes_to_the_touch_address_as_it_moves_on_qt4(station):
    shown = view(station, "touch", gestures=20, last=30)
    bodies, moves = moving_finger(shown)
    assert len(moves) >= 8, bodies
    # The lift can flush the last drag early. During the drag, moves are paced
    # on the display's clock; the stand-in sees the emulated network's jitter.
    gaps = [later - earlier for earlier, later in itertools.pairwise(moves[:-1])]
    assert min(gaps) >= 0.015 and sorted(gaps)[len(gaps) // 2] >= 0.04, gaps
    assert sum(gaps) / len(gaps) >= 0.04, gaps
    touched = shown["stages"]["touched"]
    assert touched["shown"] and touched["playing"] and shown["asked"].count("/ui/livecam/start") == 1
    assert circle_drawn(shown["frames"]["touched"]), "the touch brought the round back button back"
    assert warnings(shown["output"]) == []


def test_a_slow_renderer_gets_one_request_at_a_time_and_the_newest_position_on_qt4(station):
    shown = view(station, "touch-slow", gestures=20, last=30, touch_delay=0.3)
    bodies, moves = moving_finger(shown)
    times = shown["touch_times"]
    assert all(later[0] >= earlier[1] - 0.005 for earlier, later in itertools.pairwise(times)), times
    assert 1 <= len(moves) <= 4, bodies
    assert bodies[-2] == {**bodies[-1], "type": "move"}
    assert warnings(shown["output"]) == []


def test_a_touch_shows_the_round_back_button_and_a_press_with_nothing_to_go_back_to_leaves_the_page_on_qt4(station):
    shown = view(station, "back", back=20, last=34, went_back={"ok": True, "back": False})
    stages = shown["stages"]
    hidden = stages["hidden"]
    assert hidden["playing"] is True and hidden["backShown"] is False and hidden["circleVisible"] is False
    assert keyed_count(shown["frames"]["hidden"]) == WIDTH * HEIGHT, "hidden: the whole screen is the dashboard"
    again = stages["shown again"]
    assert again["backShown"] is True and again["circleVisible"] is True and again["index"] == 0
    assert circle_drawn(shown["frames"]["shown"]), "a touch on the stream brings the button back"
    assert only_circle(shown["frames"]["shown"]), "the corners of its square are cut out of the picture"
    assert [body for _, _, body in shown["touches"]] == [
        {"type": "down", "x": 400, "y": 300}, {"type": "up", "x": 400, "y": 300}, {"type": "back"}], \
        "the touch that brings it back goes to the renderer; the press on the button asks it to go back"
    assert shown["tabs"] == ["home"], "nothing to go back to: back goes to the station's home page, as on any page"
    left = stages["back"]
    assert left["shown"] is False and left["playing"] is False and left["pageVisible"] is False and left["active"] is False
    assert shown["asked"].count("/ui/livecam/stop") == 1 and shown["asked"].count("/ui/livecam/start") == 1
    lines = shown["output"].splitlines()
    at = next(index for index, line in enumerate(lines) if '"stage":"back"' in line)
    assert not any("C300X_STREAM_QT4_KEY " in line for line in lines[at:]), "nothing is keyed after the page was left"
    assert warnings(shown["output"]) == []


def test_a_press_on_the_round_back_button_goes_back_in_the_dashboard_and_stays_on_qt4(station):
    shown = view(station, "went-back", back=20, last=34, went_back={"ok": True, "back": True})
    stayed = shown["stages"]["back"]
    assert [body for _, _, body in shown["touches"]][-1] == {"type": "back"}
    assert shown["tabs"] == [], "the renderer went back: the station stays on the page"
    assert stayed["shown"] is True and stayed["playing"] is True and stayed["backShown"] is True and stayed["pageVisible"] is True
    assert circle_drawn(shown["frames"]["back"]) and only_circle(shown["frames"]["back"])
    assert "/ui/livecam/stop" not in shown["asked"]
    assert warnings(shown["output"]) == []


def test_a_renderer_that_does_not_answer_the_back_leaves_the_page_on_qt4(station):
    shown = view(station, "back-silent", back=20, last=34, went_back=None)
    assert [body for _, _, body in shown["touches"]][-1] == {"type": "back"}
    assert shown["stages"]["back"]["shown"] is True, "waits for the answer"
    assert shown["tabs"] == ["home"] and shown["stages"]["last"]["shown"] is False, "given up after 2 s"
    assert warnings(shown["output"]) == []


def test_a_long_press_on_the_round_back_button_leaves_the_page_at_once_on_qt4(station):
    shown = view(station, "long", long=20, last=34, went_back={"ok": True, "back": True})
    pressing = shown["stages"]["pressing"]
    assert pressing["shown"] is True and pressing["pageVisible"] is True, "half a second is not yet a long press"
    assert circle_drawn(shown["frames"]["pressing"]) and only_circle(shown["frames"]["pressing"]), \
        "the pressed arrow repaints nothing outside the circle"
    pressed = shown["stages"]["pressed long"]
    assert pressed["shown"] is False and pressed["pageVisible"] is False, "left while the finger is still on the button"
    assert shown["tabs"] == ["home"]
    assert [body for _, _, body in shown["touches"]] == [{"type": "down", "x": 400, "y": 300}, {"type": "up", "x": 400, "y": 300}], \
        "the long press asks the renderer nothing"
    assert shown["stages"]["long"]["shown"] is False and shown["asked"].count("/ui/livecam/stop") == 1
    assert warnings(shown["output"]) == []


def test_leaving_a_held_finger_to_the_native_view_stop_on_qt4(station):
    shown = view(station, "held", held=20, last=32)
    assert [body for _, _, body in shown["touches"]] == [
        {"type": "down", "x": 100, "y": 300}, {"type": "move", "x": 100, "y": 250}]
    assert shown["tabs"] == ["home"]
    assert shown["stages"]["held"]["playing"] is True and shown["stages"]["left"]["shown"] is False
    assert shown["asked"].count("/ui/livecam/stop") == 1
    assert warnings(shown["output"]) == []


def test_stationary_finger_keeps_the_connection_until_physical_lift_on_qt4(station):
    shown = view(station, "stationary", stationary=20, last=60)
    bodies = [body for _, _, body in shown["touches"]]
    assert bodies[0] == {"type": "down", "x": 100, "y": 300}
    assert bodies[-1] == {"type": "up", "x": 100, "y": 300}
    assert 2 <= len(bodies[1:-1]) <= 3 and all(body == {"type": "hold"} for body in bodies[1:-1]), bodies
    assert warnings(shown["output"]) == []


@pytest.mark.parametrize(("name", "points"), [
    ("right-to-left", "600,240,500,245,400,250"),
    ("left-to-right", "200,240,300,245,400,250"),
    ("scroll", "400,400,420,250,440,100"),
])
def test_a_sideways_swipe_or_a_scroll_goes_whole_to_the_renderer_and_the_page_stays_on_qt4(station, name, points):
    shown = view(station, f"swipe-{name}", swipe=20, swipe_points=points, last=32)
    x1, y1, _, _, x2, y2 = (int(value) for value in points.split(","))
    stages = shown["stages"]
    assert stages["before swipe"]["playing"] is True and stages["before swipe"]["index"] == 0
    swiped = stages["swiped"]
    assert swiped["index"] == 0 and swiped["title"] == "Garten", "the station's page stays"
    assert swiped["shown"] is True and swiped["playing"] is True and swiped["camera"] == CAMERA
    bodies = [body for _, _, body in shown["touches"]]
    assert [body["type"] for body in bodies] == ["down"] + ["move"] * (len(bodies) - 2) + ["up"], bodies
    assert len(bodies) >= 3, bodies
    assert bodies[0] == {"type": "down", "x": x1, "y": y1} and bodies[-1] == {"type": "up", "x": x2, "y": y2}, bodies
    assert "/ui/livecam/stop" not in shown["asked"] and shown["asked"].count("/ui/livecam/start") == 1
    assert shown["tabs"] == []
    assert warnings(shown["output"]) == []


def test_without_a_touch_address_gestures_send_nothing_on_qt4(station):
    shown = view(station, "no-touch", touch=False, gestures=20, last=30)
    assert shown["touches"] == []
    assert shown["stages"]["touched"]["touch"] == "" and shown["stages"]["touched"]["playing"] is True
    assert shown["asked"].count("/ui/livecam/start") == 1 and "/ui/livecam/stop" not in shown["asked"]
    assert warnings(shown["output"]) == []


def test_a_ring_leaves_the_still_and_a_touch_starts_again_on_qt4(station):
    shown = view(station, "preempted", end="preempted", end_at=20, last=40)
    stages = shown["stages"]
    assert stages["ended"]["shown"] is False and stages["ended"]["pictures"] == 1
    assert keyed_count(shown["frames"]["ended"]) == 0, "the screen is painted again over the key"
    assert full_still(shown["frames"]["ended"])
    assert "/ui/livecam/stop" not in shown["asked"], "the agent ended it"
    assert stages["restarted"]["shown"] is True and shown["asked"].count("/ui/livecam/start") == 2
    assert shown["touches"] == [], "the touch that starts the stream again is not sent"
    assert warnings(shown["output"]) == []


def test_an_alert_stops_the_stream_on_qt4(station):
    shown = view(station, "alert", alert=20, last=40)
    stages = shown["stages"]
    assert stages["before alert"]["playing"] is True
    alerted = stages["alert"]
    assert alerted["alert"] == "Wasser im Keller"
    assert alerted["shown"] is False and alerted["playing"] is False and alerted["pictures"] == 1
    assert shown["asked"].count("/ui/livecam/stop") == 1
    assert keyed_count(shown["frames"]["alert"]) == 0
    lines = shown["output"].splitlines()
    at = next(index for index, line in enumerate(lines) if '"stage":"alert"' in line)
    assert not any("C300X_STREAM_QT4_KEY " in line for line in lines[at:]), "nothing is keyed over the alert"
    assert warnings(shown["output"]) == []


def test_standby_stops_the_stream_and_waking_shows_the_still_and_starts_again_on_qt4(station):
    shown = view(station, "standby", off=20, last=34)
    stages = shown["stages"]
    assert stages["before off"]["playing"] is True
    assert stages["off"]["shown"] is False and stages["off"]["active"] is False
    assert shown["asked"].count("/ui/livecam/stop") == 1
    wake = stages["wake"]
    assert wake["active"] is True and wake["shown"] is True and wake["pictures"] == 1, "the last still at once"
    assert full_still(shown["frames"]["wake"]), "never black on waking"
    assert shown["stills"] == 2 and shown["asked"].count("/ui/livecam/start") == 2
    assert stages["last"]["playing"] is True
    assert shown["held"] == []
    assert warnings(shown["output"]) == []

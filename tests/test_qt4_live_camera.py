"""The live camera view shown on the station's own Qt 4.8, with a stand-in agent.

Optional and local (see tests/qt4_render.py). The video itself is not there:
the station's colour key function is a stand-in that reports what it was asked
to key and writes key pixels into the framebuffer file, where Qt can paint over
them as it does on the station. C300X_LIVE_SHOTS names a folder for the pictures
of each state and of the screen as the station shows it before the second key.
"""

from __future__ import annotations

import itertools
import json
import os
import struct
import threading
import time
import zlib
from pathlib import Path

import pytest
import qt4_render

ROOT = Path(__file__).resolve().parents[1]
CAMERA = "camera.front_door"
# The vendor's own waiting icon turns by a rotation animation that names no
# property; Qt says so once on every vendor page that shows it.
VENDOR_SPINNER = 'Page.qml:94:9: QML RotationAnimation: Cannot animate non-existent property "angle"'
# The states of the vendor's ScreenState as libbtobjects.so of 1.7.19 and 2.0.2 numbers them. The
# emulator cannot load that plugin, so they stand in under the same name.
SCREEN_STATE = ("ScreenState", "(function() { var s = {}; s.Invalid = -1; s.ScreenOff = 0; s.Screensaver = 1; s.Normal = 2;"
                " s.Freeze = 3; s.ForcedNormal = 4; s.PasswordCheck = 5; s.Calibration = 6; return s })()")


# What the stand-in for the station's colour key writes into the framebuffer file: a pixel Qt never paints.
KEY = b"\x11\x22\x33\x44"


def png(width: int, height: int, rgb: bytes = b"") -> bytes:
    """A picture of these RGB pixels; without any, a plain one as a camera tile gets it."""
    rgb = rgb or b"\x40\x80\x40" * width * height
    rows = b"".join(b"\x00" + rgb[row * width * 3:(row + 1) * width * 3] for row in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def warnings(output: str) -> list[str]:
    return [line for line in qt4_render.warnings(output) if line != VENDOR_SPINNER]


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


def notice() -> dict[str, object]:
    """A display alert as the agent hands it to the overlay: no wake, no sound, ten minutes to read."""
    now = int(time.time() * 1000)
    return {"id": "a" * 32, "notification_id": "water_leak", "revision": "b" * 32, "severity": "warning",
            "title": "Wasser im Keller", "message": "Der Sensor im Heizungsraum meldet Wasser.", "wake_duration": 0,
            "sound_duration": 0, "expires_in": 600, "remaining_ms": 5000, "expires": now + 600000,
            "message_expires": now + 600000}


def view(station, name: str, *, live: bool = True, start: tuple[int, dict[str, object]] | None = None,
         keepalive: dict[str, object] | None = None, language: str = "de", tap: bool = True, back: int = 0, off: int = 0,
         close: int = 0, hold: int = 0, alert: int = 0, retap: int = 0, last: int = 14,
         picture: str = "") -> dict[str, object]:
    """Open the page, tap the camera tile and tell what the page showed and asked for.

    picture "loaded" gives the camera tile a picture from the agent before the tap, "late" one that
    arrives only after the view was keyed. The key stand-in writes its pixels into the framebuffer
    file; "lost" tells which of them Qt painted over before the view keyed again.
    """
    tile: dict[str, object] = {"kind": "image", "source": "images/homepage_bar.svg", "caption": "Haustür",
                               "width": 380, "height": 120}
    if live:
        tile["live_camera"] = CAMERA
    other = {"kind": "image", "source": "images/homepage_bar.svg", "caption": "Garten", "width": 380, "height": 120}
    asked: list[str] = []
    answers = {
        "/homeassistant": (200, {"revision": "r1", "navigation": "pager",
                                 "data": {"pages": [{"title": "Start", "items": [tile, other]}]}}),
        # The page's event watch starts with the agent's revision, then reads the dashboard.
        "/ui/events/status": (200, {"ok": True, "revision": 0}),
        "/ui/livecam/start": start or (200, status("starting")),
        "/ui/livecam/keepalive": (200, keepalive or status("starting")),
        "/ui/livecam/stop": (200, status("idle", "stopped")),
    }

    if picture:
        answers["/tile.png"] = (200, png(380, 120))
    frame = station.work / "frame.fb"
    keys: list[tuple[int, int, int, int]] = []
    lost: list[list[int]] = []
    key_lock = threading.Lock()
    shots = os.environ.get("C300X_LIVE_SHOTS")
    ended = threading.Event()
    alerted = threading.Event()
    keyed_once = threading.Event()
    polls = itertools.count(1)
    latest = [0]

    class Recorded(dict):
        def get(self, key, default=None):  # type: ignore[no-untyped-def]
            asked.append(key)
            if key == "/ui/events/next":
                # The agent's event watch sleeps until something changes.
                ended.wait(60)
                return 200, {"ok": True, "changed": False, "revision": 0}
            if key == "/tile.png" and picture == "late":
                keyed_once.wait(30)
                time.sleep(0.3)
            if key.startswith("/probe/key/"):
                with key_lock, frame.open("r+b") as screen:
                    if len(keys) == 4:
                        data = screen.read(800 * 480 * 4)
                        lost.append(unkeyed(data, keys))
                        if shots:
                            # What the station shows: the video (light blue) where the key still is.
                            pixels = b"".join(b"\x60\xb0\xe0" if data[at:at + 4] == KEY else data[at:at + 3][::-1]
                                              for at in range(0, len(data), 4))
                            (Path(shots) / f"{name}-screen.png").write_bytes(png(800, 480, pixels))
                    left, top, wide, high = (int(float(value)) for value in key.rsplit("/", 1)[1].split(","))
                    keys.append((left, top, wide, high))
                    for row in range(top, top + high):
                        screen.seek((row * 800 + left) * 4)
                        screen.write(KEY * wide)
                    if len(keys) == 4:
                        keyed_once.set()
                return 200, {"ok": True}
            if key == "/probe/alert":
                alerted.set()
                return 200, {"ok": True}
            if key == "/ui/alerts/next":
                # The alert overlay's long poll: one alert, when the probe asks for it, to the poll the
                # overlay still waits on (it drops an earlier one when it reconnects).
                poll = latest[0] = next(polls)
                while not ended.is_set() and latest[0] == poll:
                    if alerted.wait(0.05) and latest[0] == poll:
                        alerted.clear()
                        return 200, notice()
                return 404, {"ok": False}
            return super().get(key, default)

    agent = qt4_render.Agent(Recorded(answers))
    if picture:
        tile["source"] = agent.url + "/tile.png"
    try:
        source = (ROOT / "tests/qml/live_camera_qt4.qml").read_text()
        values = {"LANGUAGE": language, "BASE": agent.url, "TAP": json.dumps(tap), "BACK": str(back), "OFF": str(off),
                  "CLOSE": str(close), "HOLD": str(hold), "ALERT": str(alert), "RETAP": str(retap), "LAST": str(last)}
        for key, value in values.items():
            source = source.replace(f"@{key}@", value)
        shot = Path(shots) / f"{name}.png" if shots else None
        output = station.show("ProbeLiveCamera", source, 250 * last + 400, shot, SCREEN_STATE)
    finally:
        ended.set()
        agent.close()
    assert "C300X_LIVE_QT4_DONE" in output, output[-1500:]
    reports = [json.loads(line.split("C300X_LIVE_QT4 ", 1)[1]) for line in output.splitlines() if "C300X_LIVE_QT4 " in line]
    keyed = [json.loads(line.split("C300X_LIVE_QT4_KEY ", 1)[1]) for line in output.splitlines() if "C300X_LIVE_QT4_KEY " in line]
    screen = [json.loads(line.split("C300X_LIVE_QT4_SCREEN ", 1)[1]) for line in output.splitlines()
              if "C300X_LIVE_QT4_SCREEN " in line]
    if shot is not None:
        (shot.with_suffix(".json")).write_text(json.dumps(keyed))
    return {"stages": {report["stage"]: report for report in reports}, "keyed": keyed, "screen": screen, "output": output,
            "asked": [path for path in asked if path.startswith("/ui/livecam/")], "lost": lost,
            "tap": "C300X_LIVE_QT4_TAP true" in output}


def unkeyed(data: bytes, keys: list[tuple[int, int, int, int]]) -> list[int]:
    """The bounds and number of the keyed pixels that no longer hold the key, or [] when all do."""
    points = [(column, row) for left, top, wide, high in keys for row in range(top, top + high)
              for column in range(left, left + wide) if data[(row * 800 + column) * 4:(row * 800 + column + 1) * 4] != KEY]
    if not points:
        return []
    columns, rows = [point[0] for point in points], [point[1] for point in points]
    return [min(columns), min(rows), max(columns) + 1, max(rows) + 1, len(points)]


def test_a_picture_tile_without_a_camera_takes_no_tap_on_qt4(station):
    shown = view(station, "tile-without-camera", live=False)
    assert shown["tap"] is False
    assert shown["stages"]["last"]["shown"] is False and shown["asked"] == []
    assert shown["stages"]["last"]["spinner"] is False and shown["stages"]["last"]["buttonZ"] == 0
    assert shown["stages"]["last"]["tiles"] == 2 and shown["stages"]["last"]["online"] is True
    assert warnings(shown["output"]) == []


def test_the_view_waits_with_the_vendor_spinner_and_back_button_on_qt4(station):
    shown = view(station, "starting")
    last = shown["stages"]["last"]
    assert shown["tap"] is True
    assert last["shown"] and last["visible"] and not last["playing"] and last["reason"] == ""
    assert last["spinner"] is True and last["spinnerZ"] > last["z"] and last["buttonZ"] > last["z"]
    assert last["active"] is False, "the dashboard reads nothing behind the view"
    assert shown["keyed"] == [], "nothing is keyed without a picture"
    assert shown["asked"][0] == "/ui/livecam/start" and set(shown["asked"][1:]) == {"/ui/livecam/keepalive"}
    assert len(shown["asked"]) >= 3
    assert warnings(shown["output"]) == []


def test_the_video_is_keyed_around_the_back_button_on_qt4(station):
    shown = view(station, "playing", keepalive=status("playing"), last=22)
    last = shown["stages"]["last"]
    assert last["shown"] and last["playing"] and last["spinner"] is False and last["textShown"] is False
    x, y, width, height = last["button"]
    assert width > 100 and height > 30, "the vendor back button is there"
    assert len(shown["keyed"]) >= 8 and len(shown["keyed"]) % 4 == 0, "keyed at the first picture and again with a keepalive"
    covered = [[False] * 800 for _ in range(480)]
    for left, top, wide, high in shown["keyed"][:4]:
        assert all(float(value).is_integer() for value in (left, top, wide, high))
        assert left >= 0 and top >= 0 and left + wide <= 800 and top + high <= 480
        for row in range(int(top), int(top + high)):
            covered[row][int(left):int(left + wide)] = [True] * int(wide)
    for row in range(480):
        for column in range(800):
            button = x - 3 <= column < x + width + 3 and y - 3 <= row < y + height + 3
            near = x - 4 <= column < x + width + 4 and y - 4 <= row < y + height + 4
            assert covered[row][column] is not button or near, (column, row)
    assert shown["keyed"][:4] == shown["keyed"][4:8]
    assert "/ui/livecam/stop" not in shown["asked"]
    assert warnings(shown["output"]) == []


@pytest.mark.parametrize("language", ["de", "en", "it", "fr", "es"])
@pytest.mark.parametrize("result", ["unreachable", "no_picture"])
def test_an_ended_view_says_why_in_one_line_on_qt4(station, language, result):
    shown = view(station, f"{result}-{language}", keepalive=status("idle", result), language=language)
    last = shown["stages"]["last"]
    assert last["shown"] and not last["playing"] and last["reason"] == "live_camera_" + result
    assert last["textShown"] is True and last["textLines"] == 1 and 0 < last["textWidth"] <= 640, last
    assert last["spinner"] is False and shown["keyed"] == []
    assert "/ui/livecam/stop" not in shown["asked"]
    assert warnings(shown["output"]) == []


def test_the_line_leaves_by_itself_on_qt4(station):
    shown = view(station, "unreachable-gone", keepalive=status("idle", "unreachable"), last=34)
    last = shown["stages"]["last"]
    assert last["shown"] is False and last["visible"] is False and last["active"] is True and last["online"] is True
    assert last["buttonZ"] == 0 and last["spinner"] is False


@pytest.mark.parametrize("result", ["preempted", "abandoned"])
def test_a_view_the_station_took_returns_to_the_page_on_qt4(station, result):
    shown = view(station, result, keepalive=status("idle", result))
    last = shown["stages"]["last"]
    assert last["shown"] is False and last["reason"] == "" and last["active"] is True and last["online"] is True
    assert last["buttonZ"] == 0 and last["spinner"] is False and shown["keyed"] == []
    assert "/ui/livecam/stop" not in shown["asked"]
    assert warnings(shown["output"]) == []


def test_back_stops_the_view_on_qt4(station):
    shown = view(station, "back", keepalive=status("playing"), back=14, last=20)
    stages = shown["stages"]
    assert stages["before back"]["playing"] is True
    assert stages["back"]["shown"] is False and stages["back"]["visible"] is False and stages["back"]["active"] is True
    assert shown["asked"][-1] == "/ui/livecam/stop" and shown["asked"].count("/ui/livecam/stop") == 1
    keyed_before = len(shown["keyed"])
    assert keyed_before >= 4 and stages["last"]["online"] is True
    assert warnings(shown["output"]) == []


def test_standby_stops_the_view_and_the_page_on_qt4(station):
    shown = view(station, "standby", keepalive=status("playing"), off=14, last=28)
    stages = shown["stages"]
    assert stages["before off"]["playing"] is True
    assert stages["off"]["shown"] is False and stages["off"]["active"] is False
    assert shown["asked"][-1] == "/ui/livecam/stop" and shown["asked"].count("/ui/livecam/stop") == 1
    assert stages["last"]["active"] is False, "nothing reads while the screen is off"
    assert len(shown["keyed"]) == 4, "no key after standby"
    assert warnings(shown["output"]) == []


FORCED_NORMAL = 4
HELD = [["enable", FORCED_NORMAL]]
RELEASED = [["enable", FORCED_NORMAL], ["disable", FORCED_NORMAL]]


def test_the_view_holds_the_screen_on_with_the_vendor_state_on_qt4(station):
    shown = view(station, "screen-held", keepalive=status("playing"), last=22)
    stages = shown["stages"]
    assert stages["page"]["holding"] is False and stages["tapped"]["holding"] is True
    assert stages["tapped"]["holdInterval"] == 180000
    assert stages["last"]["playing"] is True and stages["last"]["holding"] is True
    assert shown["screen"] == HELD
    assert warnings(shown["output"]) == []


def test_the_hold_ends_by_itself_and_the_view_goes_on_on_qt4(station):
    shown = view(station, "screen-released", keepalive=status("playing"), hold=2000, last=22)
    stages = shown["stages"]
    assert stages["tapped"]["holding"] is True
    assert stages["last"]["shown"] is True and stages["last"]["playing"] is True and stages["last"]["holding"] is False
    assert shown["screen"] == RELEASED
    assert "/ui/livecam/stop" not in shown["asked"]
    assert warnings(shown["output"]) == []


@pytest.mark.parametrize("end", ["back", "touch", "off", "preempted", "unreachable"])
def test_every_end_of_the_view_releases_the_screen_on_qt4(station, end):
    steps = {"back": {"back": 14}, "touch": {"close": 14}, "off": {"off": 14}}.get(end, {})
    keepalive = status("playing") if steps else status("idle", end)
    shown = view(station, f"screen-{end}", keepalive=keepalive, last=20, **steps)
    stages = shown["stages"]
    assert stages["tapped"]["holding"] is True
    assert stages["last"]["holding"] is False
    if steps:
        before, after = {"back": ("before back", "back"), "touch": ("before touch", "touch"), "off": ("before off", "off")}[end]
        assert stages[before]["holding"] is True and stages[after]["holding"] is False
    assert shown["screen"] == RELEASED
    assert warnings(shown["output"]) == []


def test_an_alert_ends_the_view_and_stays_readable_on_qt4(station):
    shown = view(station, "alert", keepalive=status("playing"), alert=20, retap=4, last=48)
    stages = shown["stages"]
    assert "alert" in stages, "the overlay showed no alert within seven seconds"
    before, alerted, retapped, last = stages["before alert"], stages["alert"], stages["tap during alert"], stages["last"]
    assert before["shown"] and before["playing"] and before["holding"] and before["alert"] == ""
    assert alerted["alert"] == "Wasser im Keller", "the station's own overlay shows the alert"
    assert alerted["shown"] is False and alerted["visible"] is False and alerted["holding"] is False
    assert alerted["active"] is True and alerted["buttonZ"] == 0 and alerted["spinner"] is False
    assert shown["asked"].count("/ui/livecam/stop") == 1, shown["asked"]
    assert retapped["shown"] is False and last["shown"] is False and last["alert"] == "Wasser im Keller"
    assert shown["asked"][-1] == "/ui/livecam/stop", "a tap during the alert starts no view"
    assert shown["screen"] == RELEASED
    assert last["active"] is True and last["online"] is True
    lines = shown["output"].splitlines()
    ended = next(index for index, line in enumerate(lines) if '"stage":"alert"' in line)
    assert any("C300X_LIVE_QT4_KEY " in line for line in lines[:ended]), "the view was keyed before the alert"
    assert not any("C300X_LIVE_QT4_KEY " in line for line in lines[ended:]), "nothing is keyed over the alert"
    assert warnings(shown["output"]) == []


@pytest.mark.parametrize("picture", ["loaded", "late"])
def test_a_tile_picture_that_arrives_under_the_view_leaves_the_video_keyed_on_qt4(station, picture):
    shown = view(station, f"picture-{picture}", keepalive=status("playing"), picture=picture, last=26)
    last = shown["stages"]["last"]
    assert last["shown"] and last["playing"] and last["picture"] == 1, "the tile picture is there"
    assert len(shown["keyed"]) >= 8, "keyed at the first picture and again with a keepalive"
    assert shown["lost"] == [[]], "nothing painted over the video between two keys"
    assert warnings(shown["output"]) == []

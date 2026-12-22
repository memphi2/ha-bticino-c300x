"""Live camera view on the station display: the agent's routes and fail-safes."""

from __future__ import annotations

import json
import os
import secrets
import signal
import ssl
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from livecam_lab import PICTURE, SLICE, Camera, interleaved, picture_packets, rtp
from native_build import default_host_agent, station_agent

from native_agent.test.smoke import (
    HEALTH_READY_TIMEOUT,
    free_tcp_ports,
    free_udp_port,
    send_udp_event,
)

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"
API = "/api/v1/display/live-cameras"
SCREEN = 800 * 480 * 4
RING = "*8*1#1#4#21*10##"
ANSWER = "*8*2#4#21*10##"
LIGHT = "*8*21*10##"
UI_HEADERS = {"X-C300X-UI": "1"}
# The station's decoder: draws once the video starts, then takes it to its end.
PLAYER = """#!/bin/sh
echo $$ > "$LAB/player.pid"
dd bs=1 count=16 of="$LAB/played" 2>/dev/null
[ -e "$LAB/draws-nothing" ] || printf picture | dd of="$1" bs=1 seek=768000 conv=notrunc 2>/dev/null
cat >> "$LAB/played"
echo end > "$LAB/player.end"
"""
IDLE_PLAYER = {"queued": 0, "queued_max": 0, "lag_ms": 0, "lag_max_ms": 0, "dropped": 0, "skips": 0,
               "key_frames": 0}
ALPHA_TOOL = """#!/bin/sh
# Takes as long as $LAB/tool.waits exists.
while [ -e "$LAB/tool.waits" ]; do sleep 0.01; done
echo "tool $*" >> "$LAB/plane.log"
"""


def build_for(model: str, firmware: str) -> Path:
    """The agent as it finds itself on a station of this model and firmware."""

    return station_agent(model, firmware)


@pytest.fixture(scope="module")
def binary() -> Path:
    return build_for("C300X", "1.7.19")


@pytest.fixture(scope="module")
def preload(tmp_path_factory: pytest.TempPathFactory) -> Path:
    library = tmp_path_factory.mktemp("livecam-preload") / "fake_livecam_fb.so"
    subprocess.run(["cc", "-shared", "-fPIC", str(NATIVE / "test/fake_livecam_fb.c"), "-o", str(library), "-ldl"],
                   check=True, capture_output=True, text=True, timeout=60)
    return library


@dataclass
class Lab:
    dir: Path
    token: str
    port: int = 0
    ui_port: int = 0
    udp_port: int = 0
    process: subprocess.Popen[bytes] | None = None
    start: Callable[[], None] | None = None
    cameras: list[Camera] = field(default_factory=list)

    def _request(self, port: int, method: str, path: str, payload: dict | None,
                 headers: dict[str, str]) -> tuple[int, dict, str]:
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request(method, path, body=None if payload is None else json.dumps(payload), headers=headers)
            result = conn.getresponse()
            text = result.read().decode()
            return result.status, json.loads(text), text
        finally:
            conn.close()

    def api(self, action: str = "", payload: dict | None = None, *, status: int = 200) -> dict:
        code, body, _ = self._request(self.port, "GET" if payload is None else "POST", API + action, payload,
                                      {"Authorization": "Bearer " + self.token})
        assert code == status, body
        return body

    def ui(self, action: str, payload: dict | None = None, *, status: int = 200,
           headers: dict[str, str] | None = None) -> dict:
        method = "GET" if action == "status" else "POST"
        code, body, _ = self._request(self.ui_port, method, "/ui/livecam/" + action,
                                      payload if method == "GET" else payload or {},
                                      UI_HEADERS if headers is None else headers)
        assert code == status, body
        return body

    def camera(self, name: str = "camera.front", **settings: object) -> Camera:
        """A camera that keeps sending pictures, named to the agent."""

        camera = Camera(**settings)  # type: ignore[arg-type]
        if "repeat" not in settings:
            camera.repeat = interleaved(0, rtp(100, SLICE))
        self.cameras.append(camera)
        self.api("", {"id": name, "url": camera.url()})
        return camera

    def view(self, name: str = "camera.front", plane: str | None = None) -> dict:
        """Start a view and wait until the display shows it."""

        self.ui("start", {"id": name} if plane is None else {"id": name, "plane": plane})
        return self.wait_state("playing")

    def wait_state(self, state: str, seconds: float = 8) -> dict:
        deadline = time.monotonic() + seconds
        while True:
            body = self.ui("status")
            if body["state"] == state:
                return body
            assert time.monotonic() < deadline, body
            time.sleep(0.02)

    def plane_log(self) -> list[str]:
        path = self.dir / "plane.log"
        return path.read_text().splitlines() if path.exists() else []

    def wait_plane_log(self, expected: list[str], seconds: float = 5) -> None:
        deadline = time.monotonic() + seconds
        while self.plane_log() != expected:
            assert time.monotonic() < deadline, self.plane_log()
            time.sleep(0.01)

    def wait_played(self, start: bytes, seconds: float = 5) -> None:
        """The stand-in player draws after 16 bytes and writes the rest down only then."""
        deadline = time.monotonic() + seconds
        while not (self.dir / "played").read_bytes().startswith(start):
            assert time.monotonic() < deadline, (self.dir / "played").read_bytes()
            time.sleep(0.02)

    def gui_hidden(self) -> bool:
        """What the plane was last set to, by whoever set it."""

        log = self.plane_log()
        return bool(log) and log[-1] == "alpha 1 0"

    def player_alive(self) -> bool:
        try:
            pid = int((self.dir / "player.pid").read_text())
            return Path(f"/proc/{pid}/status").read_text().split("State:")[1].split()[0] != "Z"
        except (FileNotFoundError, ValueError):
            return False


def start_lab(binary: Path, preload: Path, tmp_path: Path, *, events: bool = True, extra_config: dict | None = None) -> Lab:
    lab = Lab(tmp_path, secrets.token_hex(16))
    for name, text in (("c300x-livecam-test-player", PLAYER), ("c300x-livecam-test-alpha", ALPHA_TOOL)):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o700)
    (tmp_path / "fb1").write_bytes(b"")
    (tmp_path / "fb0").write_bytes(b"\x7f" * SCREEN)
    (tmp_path / "lcdsink").write_text("0")
    env = {**os.environ, "LAB": str(tmp_path), "LD_PRELOAD": str(preload),
           "C300X_LIVECAM_PLAYER": str(tmp_path / "c300x-livecam-test-player"),
           "C300X_LIVECAM_ALPHA_TOOL": str(tmp_path / "c300x-livecam-test-alpha"),
           "C300X_LIVECAM_FIFO": str(tmp_path / "video.fifo"),
           "C300X_LIVECAM_GUARD_FIFO": str(tmp_path / "guard.fifo"),
           "C300X_LIVECAM_HIDDEN_FILE": str(tmp_path / "gui-hidden"),
           "C300X_LIVECAM_GUI_FB": str(tmp_path / "fb1"), "C300X_LIVECAM_VIDEO_FB": str(tmp_path / "fb0"),
           "C300X_LIVECAM_LCDSINK": str(tmp_path / "lcdsink")}
    log = (tmp_path / "agent.log").open("a")

    def start() -> None:
        for _ in range(5):
            lab.port, lab.ui_port, own = free_tcp_ports(3)
            lab.udp_port = free_udp_port()
            (tmp_path / "config.json").write_text(json.dumps({
                "listen": {"host": "127.0.0.1", "apiPort": lab.port, "uiPort": lab.ui_port},
                "api": {"token": lab.token},
                "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
                "activations": {"enabled": False, "autoDiscover": False},
                "events": {"udp": {"enabled": events, "group": "239.255.76.67", "port": lab.udp_port}},
                "answeringMachine": {"messages": {"enabled": False}},
                "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
                "video": {"enabled": False}, "displayBridge": {"enabled": False},
                "mqtt": {"enabled": False}, "mdns": {"enabled": False},
                **(extra_config or {}),
            }))
            lab.process = subprocess.Popen([str(binary), "--config", str(tmp_path / "config.json")],
                                           cwd=tmp_path, stdout=log, stderr=log, env=env)
            deadline = time.monotonic() + HEALTH_READY_TIMEOUT
            while lab.process.poll() is None:
                try:
                    lab.api()
                    return
                except (OSError, ValueError, AssertionError):
                    assert time.monotonic() < deadline, "the agent did not answer"
                    time.sleep(0.05)
        raise AssertionError("no free ports for the agent after five tries")

    lab.start = start
    start()
    return lab


def stop_lab(lab: Lab) -> None:
    for camera in lab.cameras:
        camera.stop()
    if lab.process is not None and lab.process.poll() is None:
        lab.process.terminate()
        lab.process.wait(timeout=10)


@pytest.fixture
def lab(binary: Path, preload: Path, tmp_path: Path) -> Iterator[Lab]:
    lab = start_lab(binary, preload, tmp_path)
    try:
        yield lab
    finally:
        stop_lab(lab)


def capability(lab: Lab) -> object:
    conn = HTTPConnection("127.0.0.1", lab.port, timeout=10)
    try:
        conn.request("GET", "/api/v1/capabilities", headers={"Authorization": "Bearer " + lab.token})
        return json.loads(conn.getresponse().read())["capabilities"]["display"]
    finally:
        conn.close()


def test_the_station_offers_the_view_and_shows_nothing_at_first(lab: Lab) -> None:
    assert capability(lab) == {"live_camera": True}
    assert lab.api() == {"ok": True, "supported": True, "state": "idle", "camera": None, "plane": None,
                         "result": "", "paired_media": True, "player": IDLE_PLAYER, "max_cameras": 8, "cameras": []}
    assert lab.ui("status") == lab.api()
    assert lab.plane_log() == []


def test_gui_reads_only_its_registered_paired_picture(binary, preload, tmp_path):
    from custom_components.bticino_c300x.dashboard_pairing import media_psk

    identity, admin = "c300x-000000000001", "0123456789abcdef" * 2
    lab = start_lab(binary, preload, tmp_path, extra_config={"device": {"stationId": identity},
                    "maintenance": {"adminToken": admin}})
    stream = "rtsps://127.0.0.1:8564/dash"
    key = bytes.fromhex(media_psk(admin, identity, stream))
    data = bytes(range(256)) * 550

    class Still(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            assert self.path == "/still"
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), Still) as server:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
            ctx.set_ciphers("PSK-AES128-GCM-SHA256")
            ctx.set_psk_server_callback(lambda who: key if who == identity else b"")
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                page = {"id": "ha_dashboard", "url": stream, "media_still": f"https://127.0.0.1:{server.server_port}/still"}
                lab.api("", {**page, "id": "camera.other"}, status=400)
                lab.api("", {**page, "media_still": "https://127.0.0.2:8567/still"}, status=400)
                assert lab.api("", page)["cameras"] == ["ha_dashboard"]
                code, _, _ = lab._request(lab.ui_port, "GET", "/ui/livecam/dashboard-still", None, {"Host": "foreign.local"})
                assert code == 403
                conn = HTTPConnection("127.0.0.1", lab.ui_port, timeout=7)
                try:
                    conn.request("GET", "/ui/livecam/dashboard-still")
                    res = conn.getresponse()
                    assert res.status == 200 and res.getheader("Cache-Control") == "no-store"
                    assert res.read() == data
                finally:
                    conn.close()
                lab.api("", {"id": "ha_dashboard", "url": ""})
                code, _, _ = lab._request(lab.ui_port, "GET", "/ui/livecam/dashboard-still", None, {})
                assert code == 503
            finally:
                server.shutdown()
                thread.join()
    finally:
        stop_lab(lab)


def test_cameras_are_named_by_home_assistant_and_their_addresses_stay_in_the_agent(lab: Lab) -> None:
    secret = "rtsp://viewer:hunter2@192.0.2.10:8554/front"

    assert lab.api("", {"id": "camera.front", "url": secret})["cameras"] == ["camera.front"]
    lab.api("", {"id": "camera.yard", "url": "rtsp://192.0.2.11/yard"})
    # A new address for a known camera, and one camera forgotten.
    lab.api("", {"id": "camera.front", "url": secret + "2"})
    assert lab.api("", {"id": "camera.yard", "url": ""})["cameras"] == ["camera.front"]
    lab.api("", {"id": "camera.never", "url": ""})

    for port, path, headers in ((lab.port, API, {"Authorization": "Bearer " + lab.token}),
                                (lab.ui_port, "/ui/livecam/status", {})):
        _, body, text = lab._request(port, "GET", path, None, headers)
        assert body["cameras"] == ["camera.front"]
        assert "hunter2" not in text and "192.0.2" not in text and "rtsp" not in text


@pytest.mark.parametrize(("payload", "error"), [
    ({"id": "camera front", "url": "rtsp://192.0.2.10/front"}, "livecam_invalid_id"),
    ({"id": "", "url": "rtsp://192.0.2.10/front"}, "livecam_invalid_id"),
    ({"id": "c" * 64, "url": "rtsp://192.0.2.10/front"}, "livecam_invalid_id"),
    ({"url": "rtsp://192.0.2.10/front"}, "livecam_invalid_id"),
    ({"id": "camera.front"}, "livecam_invalid_url"),
    ({"id": "camera.front", "url": "rtsp://camera.example/front"}, "livecam_invalid_url"),
    ({"id": "camera.front", "url": "http://192.0.2.10/front"}, "livecam_invalid_url"),
    ({"id": "camera.front", "url": 5}, "livecam_invalid_url"),
])
def test_a_camera_the_agent_could_not_show_is_not_taken(lab: Lab, payload: dict, error: str) -> None:
    assert lab.api("", payload, status=400) == {"ok": False, "error": error}
    assert lab.api()["cameras"] == []


def test_no_more_cameras_than_the_agent_keeps(lab: Lab) -> None:
    for index in range(8):
        lab.api("", {"id": f"camera.c{index}", "url": "rtsp://192.0.2.10/front"})

    assert lab.api("", {"id": "camera.c8", "url": "rtsp://192.0.2.10/front"}, status=409)["error"] == "livecam_full"
    lab.api("", {"id": "camera.c3", "url": ""})
    assert len(lab.api("", {"id": "camera.c8", "url": "rtsp://192.0.2.10/front"})["cameras"]) == 8


def test_only_the_display_page_starts_a_view(lab: Lab) -> None:
    lab.camera()

    for headers in ({}, {"X-C300X-UI": "0"}, {**UI_HEADERS, "Origin": "http://192.0.2.99"}):
        for action in ("start", "keepalive", "stop"):
            assert lab.ui(action, {"id": "camera.front"}, status=403, headers=headers)["error"] == "ui_header_required"
    assert lab.ui("start", {"id": "camera.other"}, status=404)["error"] == "livecam_unknown_camera"
    assert lab.ui("start", {}, status=400)["error"] == "livecam_invalid_id"
    assert lab.ui("start", {"id": "camera.front", "plane": "key"}, status=400)["error"] == "livecam_invalid_plane"
    assert lab.ui("status")["state"] == "idle" and lab.plane_log() == []
    assert not (lab.dir / "player.pid").exists()


def test_a_view_hides_the_gui_only_with_a_picture_behind_it_and_shows_it_again(lab: Lab) -> None:
    camera = lab.camera()

    started = lab.ui("start", {"id": "camera.front"})
    assert (started["state"], started["camera"], started["plane"]) == ("starting", "camera.front", "alpha")
    playing = lab.wait_state("playing")

    assert (playing["camera"], playing["result"]) == ("camera.front", "")
    assert lab.plane_log() == ["alpha 1 0"]
    assert (lab.dir / "gui-hidden").exists()
    lab.wait_played(PICTURE)
    # The video plane was black before the player drew its first picture.
    fb0 = (lab.dir / "fb0").read_bytes()
    assert fb0.count(b"\0") == SCREEN - len(b"picture") and fb0[768000:768007] == b"picture"

    stopped = lab.ui("stop")

    assert (stopped["state"], stopped["camera"], stopped["result"]) == ("idle", None, "stopped")
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"]
    assert not (lab.dir / "gui-hidden").exists()
    assert not lab.player_alive() and not (lab.dir / "player.end").exists()
    assert (lab.dir / "fb0").read_bytes() == b"\0" * SCREEN
    assert camera.closed.wait(5) and camera.methods()[-1] == "TEARDOWN"
    for name in ("video.fifo", "guard.fifo"):
        assert not (lab.dir / name).exists()


def test_the_gui_gives_way_after_two_seconds_when_no_picture_is_seen_on_the_plane(lab: Lab) -> None:
    (lab.dir / "draws-nothing").write_text("")
    lab.camera()

    lab.ui("start", {"id": "camera.front"})
    started = time.monotonic()
    lab.wait_state("playing")

    # A black picture cannot be told from none: the key frame's age decides.
    assert 1.5 < time.monotonic() - started < 4
    assert lab.plane_log() == ["alpha 1 0"]


def test_a_page_that_makes_the_video_visible_itself_leaves_the_plane_to_it(lab: Lab) -> None:
    lab.camera()

    assert lab.view(plane="page")["plane"] == "page"
    lab.ui("stop")

    assert lab.plane_log() == []
    assert not (lab.dir / "gui-hidden").exists() and not (lab.dir / "guard.fifo").exists()
    assert (lab.dir / "fb0").read_bytes() == b"\0" * SCREEN


@pytest.mark.parametrize("frame", [RING, ANSWER])
def test_a_door_call_takes_the_display_at_once(lab: Lab, frame: str) -> None:
    lab.camera()
    lab.view()

    started = time.monotonic()
    send_udp_event(lab.udp_port, frame)
    ended = lab.wait_state("idle", 2)

    assert time.monotonic() - started < 1
    assert ended["result"] == "preempted"
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"]
    assert not lab.player_alive()
    assert (lab.dir / "fb0").read_bytes() == b"\0" * SCREEN


def test_a_frame_that_is_no_call_leaves_the_view(lab: Lab) -> None:
    lab.camera()
    lab.view()

    send_udp_event(lab.udp_port, LIGHT)
    time.sleep(0.5)

    assert lab.ui("status")["state"] == "playing" and lab.gui_hidden()


def test_the_stations_own_video_is_never_covered_or_wiped(lab: Lab) -> None:
    lab.camera()
    (lab.dir / "lcdsink").write_text("1")

    assert lab.ui("start", {"id": "camera.front"}, status=409)["error"] == "livecam_device_busy"
    assert (lab.dir / "fb0").read_bytes() == b"\x7f" * SCREEN

    (lab.dir / "lcdsink").write_text("0")
    lab.view()
    # A recorded message starts playing: no bus frame tells of it.
    (lab.dir / "lcdsink").write_text("1")

    assert lab.wait_state("idle", 2)["result"] == "preempted"
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"]
    # What is on the video plane now is the station's.
    assert (lab.dir / "fb0").read_bytes()[768000:768007] == b"picture"


def test_a_view_nobody_looks_at_ends_by_itself(lab: Lab) -> None:
    lab.camera()
    lab.view()

    # The page says every few seconds that it still shows the view.
    for _ in range(6):
        time.sleep(2)
        assert lab.ui("keepalive")["state"] == "playing"
    silent = time.monotonic()
    ended = lab.wait_state("idle", 13)

    assert 8 < time.monotonic() - silent < 13
    assert ended["result"] == "abandoned"
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"] and not lab.player_alive()
    # Asking after its end starts nothing.
    assert lab.ui("keepalive")["state"] == "idle"


def test_a_camera_that_ends_the_stream_ends_the_view_with_the_reason(lab: Lab) -> None:
    lab.camera(repeat=b"", stream=[*(interleaved(0, packet) for packet in picture_packets()), None])

    lab.ui("start", {"id": "camera.front"})

    assert lab.wait_state("idle")["result"] == "closed"
    assert not lab.gui_hidden() and not lab.player_alive()


def test_a_camera_that_cannot_be_reached_never_hides_the_gui(lab: Lab) -> None:
    camera = lab.camera()
    camera.stop()

    lab.ui("start", {"id": "camera.front"})

    assert lab.wait_state("idle")["result"] == "unreachable"
    assert lab.plane_log() == [] and not lab.player_alive()


def test_a_stream_without_a_key_frame_never_hides_the_gui(lab: Lab) -> None:
    lab.camera(stream=[])

    lab.ui("start", {"id": "camera.front"})
    started = time.monotonic()
    # The page waits and says so; the agent gives up on the camera.
    while lab.ui("keepalive")["state"] != "idle":
        assert time.monotonic() - started < 13
        time.sleep(0.5)

    assert lab.ui("status")["result"] == "no_picture"
    assert time.monotonic() - started > 8
    assert lab.plane_log() == []
    assert (lab.dir / "played").read_bytes() == b""


def test_a_player_that_ends_ends_the_view(lab: Lab) -> None:
    lab.camera()
    lab.view()

    os.kill(int((lab.dir / "player.pid").read_text()), signal.SIGKILL)

    assert lab.wait_state("idle", 3)["result"] == "player_failed"
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"]


def test_another_camera_replaces_the_one_shown(lab: Lab) -> None:
    front = lab.camera()
    yard = lab.camera("camera.yard")
    lab.view()

    assert lab.view("camera.yard")["camera"] == "camera.yard"

    assert front.closed.wait(5) and front.methods()[-1] == "TEARDOWN"
    assert yard.methods()[:3] == ["DESCRIBE", "SETUP", "PLAY"]
    # The GUI came back between the two views.
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255", "alpha 1 0"]


def test_home_assistant_can_end_a_view_and_a_changed_address_ends_it_too(lab: Lab) -> None:
    camera = lab.camera()
    lab.view()

    assert lab.api("/actions/stop", {})["result"] == "stopped"
    assert not lab.gui_hidden()

    lab.view()
    lab.api("", {"id": "camera.front", "url": camera.url()})
    assert lab.ui("status")["state"] == "playing"
    lab.api("", {"id": "camera.front", "url": camera.url("/other")})
    assert lab.ui("status")["result"] == "stopped" and not lab.gui_hidden()


def test_an_agent_that_is_ended_shows_the_gui_itself(lab: Lab) -> None:
    lab.camera()
    lab.view()
    assert lab.process is not None

    lab.process.terminate()
    lab.process.wait(timeout=10)

    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"]
    assert not (lab.dir / "gui-hidden").exists() and not lab.player_alive()


def test_a_killed_agent_does_not_leave_the_gui_invisible(lab: Lab) -> None:
    lab.camera()
    lab.view()
    assert lab.process is not None and lab.start is not None

    lab.process.kill()
    lab.process.wait(timeout=10)

    # The guard, which only waited for this, calls the station's own tool; the
    # player sees the video's end.
    lab.wait_plane_log(["alpha 1 0", "tool 1 1 255"])
    deadline = time.monotonic() + 5
    while not (lab.dir / "player.end").exists():
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert (lab.dir / "gui-hidden").exists()

    # The next agent makes sure once more and remembers nothing of the view.
    lab.start()
    assert lab.plane_log() == ["alpha 1 0", "tool 1 1 255", "alpha 1 255"]
    assert not (lab.dir / "gui-hidden").exists()
    assert lab.api()["state"] == "idle"


def test_without_the_door_events_no_view_is_offered(binary: Path, preload: Path, tmp_path: Path) -> None:
    lab = start_lab(binary, preload, tmp_path, events=False)
    try:
        assert capability(lab) == {"live_camera": False}
        assert lab.api("", {"id": "camera.front", "url": "rtsp://192.0.2.10/front"}, status=409) == {
            "ok": False, "error": "livecam_unsupported"}
    finally:
        stop_lab(lab)


@pytest.mark.parametrize("missing", ["c300x-livecam-test-player", "c300x-livecam-test-alpha", "fb0", "fb1"])
def test_a_station_without_the_pieces_does_not_offer_the_view(lab: Lab, missing: str) -> None:
    (lab.dir / missing).unlink()

    assert capability(lab) == {"live_camera": False}
    assert lab.ui("start", {"id": "camera.front"}, status=409)["error"] == "livecam_unsupported"


def test_firmware_2_0_2_offers_the_view_too(preload: Path,
                                            tmp_path: Path) -> None:
    lab = start_lab(build_for("C300X", "2.0.2"), preload, tmp_path)
    try:
        assert capability(lab) == {"live_camera": True}
        lab.camera()
        assert lab.view()["state"] == "playing"
    finally:
        stop_lab(lab)
    assert lab.plane_log() == ["alpha 1 0", "alpha 1 255"]


@pytest.fixture(scope="module")
def other_station(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    if request.param is None:
        return default_host_agent(tmp_path_factory)
    return build_for(*request.param)


@pytest.mark.parametrize("other_station", [None, ("C300X", "3.0.6"), ("C300X", "1.7.18")], indirect=True,
                         ids=["unread", "3.0.6", "1.7.18"])
def test_other_firmware_gets_no_view_and_is_not_touched(other_station: Path, preload: Path, tmp_path: Path) -> None:
    """All the pieces are there in this lab; the firmware alone decides."""

    (tmp_path / "gui-hidden").write_text("")
    lab = start_lab(other_station, preload, tmp_path)
    try:
        assert capability(lab) == {"live_camera": False}
        assert lab.api()["supported"] is False
        assert lab.api("", {"id": "camera.front", "url": "rtsp://192.0.2.10/front"}, status=409)["error"] == (
            "livecam_unsupported")
        assert lab.ui("start", {"id": "camera.front"}, status=409)["error"] == "livecam_unsupported"
    finally:
        stop_lab(lab)
    # Not even a marker that looks like this agent's is acted on.
    assert lab.plane_log() == [] and (tmp_path / "gui-hidden").exists()

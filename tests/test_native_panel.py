"""Smart home panel on the station display: upload, request, session and fail-safes."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from http.client import HTTPConnection
from pathlib import Path

import pytest
from native_build import station_agent
from test_native_announce import fw306_sound_card
from test_native_livecam import (
    ANSWER,
    RING,
    SCREEN,
    Lab,
    start_lab,
    stop_lab,
)

from native_agent.test.smoke import send_udp_event

# Header name kept apart from the scheme so no literal bearer header sits in the repository.
AUTH = "Authorization: "

# Echoes the first line it reads, then ends with the code in $LAB/panel.rc.
# With $LAB/panel.waits it stays until it is ended; with $LAB/panel.stubborn
# it does not even end on SIGTERM. $LAB is the directory above its own: the
# agent passes the program none of its environment. The comment after it makes
# the upload longer than one read of the agent.
PANEL = b"""#!/bin/sh
LAB=${PWD%/*}
env > "$LAB/panel.env"
echo "$PWD $*" > "$LAB/panel.args"
echo "$C300X_PANEL_THEME" > "$LAB/panel.theme"
if [ -e "$LAB/panel.stubborn" ]; then
  trap '' TERM
elif [ -e "$LAB/panel.waits" ]; then
  trap 'echo term >> "$LAB/panel.log"; exit 143' TERM
fi
echo $$ > "$LAB/panel.pid"
if [ -e "$LAB/panel.resume" ]; then
  exec "$LAB/python" -I "$LAB/panel.resume"
fi
read line
echo "READY $line"
if [ -e "$LAB/panel.waits" ] || [ -e "$LAB/panel.stubborn" ]; then
  while :; do sleep 0.05; done
fi
exit $(cat "$LAB/panel.rc" 2>/dev/null || echo 7)
""" + b"#" * 300_000 + b"\n"
SHA = hashlib.sha256(PANEL).hexdigest()
# The digest the test agent is built to run, as panel/build-lock.json names it for a release.
PINNED = (f'C300X_PANEL_SHA256="{SHA}"',)
GUI = {"X-C300X-UI": "1"}
AUDIO = "/api/v1/panel/audio"
AUDIO_HEADERS = {"Connection": "Upgrade", "Upgrade": "c300x-audio"}


def local_panel_files(path, monkeypatch, missing=False):
    monkeypatch.setenv("C300X_PANEL_LOCAL_ALPHA", str(path / "c300x-livecam-test-alpha"))
    for name in ("TOUCH", "CAL", "TSLIB"):
        if not missing or name != "TOUCH":
            (path / name).touch()
        monkeypatch.setenv("C300X_PANEL_" + name, str(path / name))


@pytest.mark.parametrize("firmware", ["1.7.19", "2.0.2", "3.0.6"])
@pytest.mark.parametrize("end", ["panel", "ring", "idle", "camera"])
def test_panel_speaker(preload: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, end: str, firmware: str) -> None:
    local = firmware == "3.0.6"
    binary = station_agent("C300X", firmware, markers=["libQt5Core.so.5"] if local else [], defines=PINNED)
    for name, script in {
        "AMIXER": 'echo "$*" >> "$LAB/mixer"; echo ": values=0"',
        "APLAY": 'echo "$*" > "$LAB/player"; cat > "$LAB/received"',
        "ZL_TOOL": "exit 0",
    }.items():
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + script + "\n")
        path.chmod(0o700)
        monkeypatch.setenv("C300X_" + name, str(path))
    (tmp_path / "pcm").write_text("closed\n")
    for key in ("PCM_STATUS", "ZL_PLAY_CONFIG"):
        monkeypatch.setenv("C300X_" + key, str(tmp_path / "pcm"))
    monkeypatch.setenv("C300X_ANNOUNCE_FILE", str(tmp_path / "sound.wav"))
    monkeypatch.setenv("C300X_PANEL_DIR", str(tmp_path / "panel"))
    monkeypatch.setenv("C300X_ANNOUNCE_RING_HOLD", "0")
    if local:
        local_panel_files(tmp_path, monkeypatch)
        (tmp_path / "pcm-status").write_text("closed\n")
        for key, value in fw306_sound_card(tmp_path).items():
            monkeypatch.setenv(key, value)
    station = start_lab(binary, preload, tmp_path)
    try:
        ready(station)
        assert call(station, "POST", AUDIO, headers=AUDIO_HEADERS)[0] == 409
        panel, head = open_session(station)
        with panel, socket.create_connection(("127.0.0.1", station.port), timeout=5) as audio:
            assert b"101 " in head
            assert call(station, "POST", AUDIO)[0] == 400
            audio.sendall((f"POST {AUDIO} HTTP/1.1\r\nHost: station\r\n{AUTH}Bearer {station.token}\r\n"
                           "Connection: Upgrade\r\nUpgrade: c300x-audio\r\nContent-Length: 0\r\n\r\n").encode())
            reply = audio.recv(512)
            assert b"101 " in reply and b"Upgrade: c300x-audio" in reply
            pcm = bytes(range(256)) * 40
            audio.sendall(pcm)
            received = tmp_path / "received"
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and (not received.exists() or received.stat().st_size < len(pcm)):
                time.sleep(0.02)
            assert received.read_bytes() == pcm
            device = "default" if local else "plughw:0,0"
            assert f"-D {device} -t raw -f S16_LE -c 1 -r 16000" in (tmp_path / "player").read_text()
            assert "Rout Gain Volume' 47" in (tmp_path / "mixer").read_text()
            assert not (tmp_path / "sound.wav").exists()
            assert call(station, "POST", AUDIO, headers=AUDIO_HEADERS)[0] == 409
            assert call(station, "POST", "/api/v1/announcements/actions/play", b'{"volume":50}')[0] == 409
            if end == "panel":
                panel.sendall(b"exit\n")
            elif end == "ring":
                send_udp_event(station.udp_port, RING)
            elif end == "camera":
                assert call(station, "POST", "/ui/panel/camera", b"", GUI, ui=True)[0] == 202
                wait_state(station, "idle", 2)
            assert read_all(audio, 7 if end == "idle" else 2) == b""
            deadline = time.monotonic() + 2
            while (status := call(station, "GET", "/api/v1/announcements")[1])["playing"]:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            assert status["result"] == ("preempted" if end == "ring" else "stopped")
    finally:
        stop_lab(station)


@pytest.fixture(scope="module")
def binary() -> Path:
    return station_agent("C300X", "1.7.19", defines=PINNED)


@pytest.fixture
def lab(binary: Path, preload: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lab]:
    monkeypatch.setenv("C300X_PANEL_DIR", str(tmp_path / "panel"))
    lab = start_lab(binary, preload, tmp_path)
    try:
        yield lab
    finally:
        stop_lab(lab)


@pytest.fixture(scope="module")
def preload(tmp_path_factory: pytest.TempPathFactory) -> Path:
    library = tmp_path_factory.mktemp("panel-preload") / "fake_livecam_fb.so"
    subprocess.run(["cc", "-shared", "-fPIC", str(Path(__file__).resolve().parents[1]
                    / "native_agent/test/fake_livecam_fb.c"), "-o", str(library), "-ldl"],
                   check=True, capture_output=True, text=True, timeout=60)
    return library


def call(lab: Lab, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None,
         *, ui: bool = False) -> tuple[int, dict]:
    conn = HTTPConnection("127.0.0.1", lab.ui_port if ui else lab.port, timeout=10)
    try:
        sent = dict(headers or {})
        if not ui:
            sent["Authorization"] = "Bearer " + lab.token
        conn.request(method, path, body=body, headers=sent)
        response = conn.getresponse()
        return response.status, json.loads(response.read() or b"null")
    finally:
        conn.close()


def upload(lab: Lab, data: bytes = PANEL, sha: str = SHA) -> tuple[int, dict]:
    return call(lab, "PUT", "/api/v1/panel/binary", data,
                {"X-C300X-SHA256": sha, "Content-Type": "application/octet-stream"})


def ready(lab: Lab) -> None:
    assert upload(lab) == (200, {"ok": True, "sha256": SHA})
    assert call(lab, "POST", "/api/v1/panel/config", b'{"enabled":true}')[0] == 200


def open_session(lab: Lab, sha: str = SHA, *, resume: bool = False) -> tuple[socket.socket, bytes]:
    """The session's answer head and the socket after it."""

    sock = socket.create_connection(("127.0.0.1", lab.port), timeout=10)
    sock.sendall((
        f"GET /api/v1/panel/{'resume' if resume else 'session'} HTTP/1.1\r\nHost: station\r\n"
        f"{AUTH}Bearer {lab.token}\r\nConnection: Upgrade\r\nUpgrade: c300x-panel\r\n"
        f"X-C300X-Panel-SHA256: {sha}\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = sock.recv(1)
        if not chunk:
            break
        head += chunk
    return sock, head


def read_all(sock: socket.socket, seconds: float = 8) -> bytes:
    sock.settimeout(seconds)
    data = b""
    while chunk := sock.recv(4096):
        data += chunk
    return data


def state(lab: Lab) -> str:
    return call(lab, "GET", "/ui/panel/state", ui=True)[1]["state"]


def wait_state(lab: Lab, expected: str, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while state(lab) != expected:
        assert time.monotonic() < deadline
        time.sleep(0.02)


def capabilities(lab: Lab) -> dict:
    return call(lab, "GET", "/api/v1/capabilities")[1]["capabilities"]


def test_qt4_panel_capabilities_match(lab: Lab, preload: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "second"
    other.mkdir()
    monkeypatch.setenv("C300X_PANEL_DIR", str(other / "panel"))
    peer = start_lab(station_agent("C300X", "2.0.2", defines=PINNED), preload, other)
    try:
        for station, version in ((lab, "1.7.19"), (peer, "2.0.2")):
            status, report = call(station, "GET", "/api/v1/capabilities")
            assert status == 200 and report["device"]["firmware"] == version
            assert report["capabilities"]["smart_home_panel"] is True
            assert report["capabilities"]["display"]["live_camera"] is True
        assert capabilities(lab) == capabilities(peer)
    finally:
        stop_lab(peer)


def test_the_station_offers_the_panel_and_has_no_program_at_first(lab: Lab) -> None:
    assert capabilities(lab)["smart_home_panel"] is True
    assert call(lab, "GET", "/api/v1/panel/binary") == (200, {"ok": True, "sha256": None})
    assert call(lab, "GET", "/api/v1/panel") == (200, {"ok": True, "supported": True, "enabled": False,
                                                       "state": "idle", "sha256": None, "last_exit": None})
    assert call(lab, "GET", "/ui/panel/state", ui=True) == (200, {"state": "idle"})


def test_the_program_is_kept_only_with_its_checksum(lab: Lab) -> None:
    program = lab.dir / "panel" / "panel"
    # More than one read of the agent: the body goes on after the head.
    assert upload(lab, PANEL, SHA.upper()) == (200, {"ok": True, "sha256": SHA})
    assert program.read_bytes() == PANEL
    assert program.stat().st_mode & 0o777 == 0o700 and (lab.dir / "panel").stat().st_mode & 0o777 == 0o700

    other = PANEL.replace(b"#", b"!", 1)
    assert upload(lab, other, SHA) == (400, {"ok": False, "error": "panel_sha256_mismatch"})
    assert program.read_bytes() == PANEL
    assert not (lab.dir / "panel" / ".panel.part").exists()
    assert call(lab, "GET", "/api/v1/panel/binary") == (200, {"ok": True, "sha256": SHA})


def test_only_the_pinned_program_is_taken(lab: Lab) -> None:
    other = PANEL.replace(b"#", b"!", 1)
    other_sha = hashlib.sha256(other).hexdigest()
    sock = socket.create_connection(("127.0.0.1", lab.port), timeout=10)
    with sock:
        # Refused on the head: the agent answers before the body comes.
        sock.sendall(("PUT /api/v1/panel/binary HTTP/1.1\r\nHost: station\r\n"
                      f"{AUTH}Bearer {lab.token}\r\nX-C300X-SHA256: {other_sha}\r\n"
                      f"Content-Length: {len(other)}\r\n\r\n").encode())
        answer = read_all(sock)
    assert answer.startswith(b"HTTP/1.1 403 "), answer
    assert json.loads(answer.split(b"\r\n\r\n", 1)[1]) == {"ok": False, "error": "panel_digest_not_allowed"}
    assert not (lab.dir / "panel").exists()
    assert call(lab, "GET", "/api/v1/panel/binary") == (200, {"ok": True, "sha256": None})


def test_a_program_in_place_runs_only_with_the_pinned_digest(binary: Path, preload: Path, tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    # Another program in the directory, as an older agent or anything else left it.
    other = PANEL.replace(b"#", b"!", 1)
    directory = tmp_path / "panel"
    directory.mkdir(mode=0o700)
    (directory / "panel").write_bytes(other)
    (directory / "panel").chmod(0o700)
    monkeypatch.setenv("C300X_PANEL_DIR", str(directory))
    lab = start_lab(binary, preload, tmp_path)
    try:
        other_sha = hashlib.sha256(other).hexdigest()
        assert call(lab, "GET", "/api/v1/panel/binary") == (200, {"ok": True, "sha256": other_sha})
        assert call(lab, "POST", "/api/v1/panel/config", b'{"enabled":true}')[0] == 200
        # The display is not offered it, and no session starts it.
        assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True) == (409, {"state": "unavailable"})
        sock, head = open_session(lab, other_sha)
        with sock:
            assert head.startswith(b"HTTP/1.1 409 ")
            assert json.loads(read_all(sock)) == {"ok": False, "error": "panel_digest_not_allowed"}
        assert state(lab) == "idle" and lab.plane_log() == []
        assert not (tmp_path / "panel.args").exists()
    finally:
        stop_lab(lab)


def test_an_agent_built_without_a_panel_digest_offers_no_panel(preload: Path, tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("C300X_PANEL_DIR", str(tmp_path / "panel"))
    # The repository pins a panel build, so this agent names no valid digest on purpose.
    agent = station_agent("C300X", "1.7.19", defines=('C300X_PANEL_SHA256="none"',))
    lab = start_lab(agent, preload, tmp_path)
    try:
        assert capabilities(lab)["smart_home_panel"] is False
        assert capabilities(lab)["display"] == {"live_camera": True}
        assert upload(lab) == (409, {"ok": False, "error": "panel_unsupported"})
        assert call(lab, "GET", "/api/v1/panel")[1]["supported"] is False
        sock, head = open_session(lab)
        with sock:
            assert json.loads(read_all(sock)) == {"ok": False, "error": "panel_unsupported"}
        assert not (tmp_path / "panel" / "panel").exists()
    finally:
        stop_lab(lab)


@pytest.mark.parametrize(("headers", "status", "error"), [
    ({"X-C300X-SHA256": "abc"}, 400, "panel_invalid_sha256"),
    ({}, 400, "panel_invalid_sha256"),
    ({"X-C300X-SHA256": "0" * 64}, 403, "panel_digest_not_allowed"),
    ({"X-C300X-SHA256": SHA, "Content-Length": str(4 * 1024 * 1024 + 1)}, 413, "panel_binary_too_large"),
])
def test_an_upload_that_cannot_be_right_is_refused_at_once(lab: Lab, headers: dict, status: int, error: str) -> None:
    sock = socket.create_connection(("127.0.0.1", lab.port), timeout=10)
    with sock:
        fields = {"Content-Length": str(len(PANEL)), **headers}
        sock.sendall(("PUT /api/v1/panel/binary HTTP/1.1\r\nHost: station\r\n"
                      f"{AUTH}Bearer {lab.token}\r\n"
                      + "".join(f"{name}: {value}\r\n" for name, value in fields.items()) + "\r\n").encode())
        answer = read_all(sock)
    assert answer.startswith(f"HTTP/1.1 {status} ".encode()), answer
    assert json.loads(answer.split(b"\r\n\r\n", 1)[1]) == {"ok": False, "error": error}
    assert not (lab.dir / "panel" / "panel").exists()


def test_the_panel_needs_the_token_also_without_api_auth(binary: Path, preload: Path, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("C300X_PANEL_DIR", str(tmp_path / "panel"))
    token = "n" * 32
    lab = start_lab(binary, preload, tmp_path, extra_config={"api": {"token": token, "noAuth": True}})
    try:
        def anonymous(method: str, path: str, body: bytes | None = None, headers: dict | None = None) -> int:
            conn = HTTPConnection("127.0.0.1", lab.port, timeout=10)
            try:
                conn.request(method, path, body=body, headers=headers or {})
                response = conn.getresponse()
                answer = json.loads(response.read())
                if response.status == 401:
                    assert answer == {"ok": False, "error": "unauthorized"}
                    assert response.getheader("WWW-Authenticate") == "Bearer"
                return response.status
            finally:
                conn.close()

        # The rest of the API is open, the panel is not.
        assert anonymous("GET", "/api/v1/panel") == 200
        assert anonymous("PUT", "/api/v1/panel/binary", PANEL, {"X-C300X-SHA256": SHA}) == 401
        assert not (tmp_path / "panel" / "panel").exists()
        assert anonymous("GET", "/api/v1/panel/binary") == 401
        assert anonymous("POST", "/api/v1/panel/config", b'{"enabled":true}') == 401
        assert anonymous("POST", AUDIO, b"", AUDIO_HEADERS) == 401
        lab.token = token
        ready(lab)
        lab.token = "wrong"
        try:
            assert upload(lab)[0] == 401
            sock, head = open_session(lab)
            with sock:
                assert head.startswith(b"HTTP/1.1 401 ")
            assert call(lab, "POST", "/api/v1/panel/config", b'{"enabled":false}')[0] == 401
        finally:
            lab.token = token
        assert anonymous("GET", "/api/v1/panel/session", None,
                         {"Connection": "Upgrade", "Upgrade": "c300x-panel", "X-C300X-Panel-SHA256": SHA}) == 401
        assert anonymous("GET", "/api/v1/panel/resume", None,
                         {"Connection": "Upgrade", "Upgrade": "c300x-panel", "X-C300X-Panel-SHA256": SHA}) == 401
        # Nothing ran and nothing changed.
        assert not (tmp_path / "panel.args").exists() and not (tmp_path / "panel.env").exists()
        assert state(lab) == "idle" and lab.plane_log() == []
        assert call(lab, "GET", "/api/v1/panel")[1]["enabled"] is True
    finally:
        stop_lab(lab)


def test_the_panel_gets_none_of_the_agents_environment(binary: Path, preload: Path, tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("C300X_PANEL_DIR", str(tmp_path / "panel"))
    # The agent takes its token from here as well: the lab's token is this one.
    token = "e" * 32
    monkeypatch.setattr(secrets, "token_hex", lambda _size=16: token)
    monkeypatch.setenv("C300X_AGENT_TOKEN", token)
    monkeypatch.setenv("SOME_SECRET", "secret-value")
    monkeypatch.setenv("MQTT_PASSWORD", "password-value")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("TZ", "UTC")
    lab = start_lab(binary, preload, tmp_path)
    try:
        ready(lab)
        with open_session(lab)[0] as panel:
            panel.sendall(b"exit\n")
            assert b"END" in read_all(panel)
    finally:
        stop_lab(lab)
    text = (tmp_path / "panel.env").read_text()
    seen = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert {"PATH", "HOME", "LANG", "TZ", "C300X_PANEL_THEME"} <= seen.keys()
    assert seen["PATH"] == os.environ["PATH"] and seen["LANG"] == "C.UTF-8" and seen["TZ"] == "UTC"
    # Only what the shell itself adds beside them.
    assert seen.keys() - {"PATH", "HOME", "LANG", "TZ", "C300X_PANEL_THEME"} <= {"PWD", "OLDPWD", "SHLVL", "_"}
    for value in (token, "secret-value", "password-value", str(tmp_path / "fb0")):
        assert value not in text


def test_an_upload_needs_the_token(lab: Lab) -> None:
    conn = HTTPConnection("127.0.0.1", lab.port, timeout=10)
    conn.request("PUT", "/api/v1/panel/binary", body=PANEL, headers={"X-C300X-SHA256": SHA})
    assert conn.getresponse().status == 401
    conn.close()
    assert not (lab.dir / "panel" / "panel").exists()


def test_the_setting_is_checked(lab: Lab) -> None:
    assert call(lab, "POST", "/api/v1/panel/config", b'{"enabled":1}') == (
        400, {"ok": False, "error": "panel_invalid_config"})
    status, body = call(lab, "POST", "/api/v1/panel/config", b'{"enabled":true}')
    assert status == 200 and body["enabled"] is True


@pytest.mark.parametrize("route,data", [("/ui/panel/open", {}), ("/ui/panel/alarm", {"alarm": True})])
def test_the_display_asks_and_home_assistant_is_told(lab: Lab, route, data) -> None:
    assert call(lab, "POST", "/api/v1/events/subscriptions", json.dumps({
        "callback_url": "http://127.0.0.1:9/api/webhook/panel", "token": "t" * 16,
        "events": ["display.panel_open"]}).encode())[0] == 201
    # Not switched on, and then without a program: the old page instead.
    assert call(lab, "POST", route, b"{}", GUI, ui=True) == (409, {"state": "unavailable"})
    call(lab, "POST", "/api/v1/panel/config", b'{"enabled":true}')
    assert call(lab, "POST", route, b"{}", GUI, ui=True) == (409, {"state": "unavailable"})
    assert upload(lab)[0] == 200
    # Only the station's GUI may ask.
    assert call(lab, "POST", route, b"{}", {}, ui=True)[0] == 403
    assert call(lab, "POST", route, b"{}", {**GUI, "Origin": "http://example.org"}, ui=True)[0] == 403
    assert call(lab, "GET", route, ui=True)[0] == 405

    assert call(lab, "POST", route, b"{}", GUI, ui=True) == (202, {"state": "requested"})
    assert state(lab) == "requested"
    events = [event for event in call(lab, "GET", "/api/v1/events/recent")[1]["events"]
              if event["type"] == "display.panel_open"]
    assert len(events) == 1 and events[0]["ttl_seconds"] == 30
    assert events[0]["data"] == data
    # The alert channel's header is the GUI's too.
    assert call(lab, "POST", route, b"", {"X-C300X-GUI": "alerts-v1"}, ui=True)[0] == 202

    # Switched off: nothing is asked for any more.
    call(lab, "POST", "/api/v1/panel/config", b'{"enabled":false}')
    assert state(lab) == "idle"


def test_camera_key_cancels_pending_panel_only_from_gui(lab: Lab) -> None:
    ready(lab)
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 202
    route = "/ui/panel/camera"
    assert call(lab, "POST", route, b"", {}, ui=True)[0] == 403
    assert call(lab, "POST", route, b"", {**GUI, "Origin": "http://example.org"}, ui=True)[0] == 403
    assert state(lab) == "requested"
    assert call(lab, "POST", route, b"", {"X-C300X-GUI": "alerts-v1"}, ui=True)[0] == 202
    assert state(lab) == "idle"
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 409 ")
        assert json.loads(read_all(sock))["error"] == "panel_busy"
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 202
    with open_session(lab)[0] as panel:
        panel.sendall(b"exit\n")
        assert b"END" in read_all(panel)


def test_a_request_nobody_answers_falls_back(lab: Lab) -> None:
    ready(lab)
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 202
    time.sleep(9)
    assert state(lab) == "requested"
    wait_state(lab, "idle", 3)


@pytest.mark.parametrize(("theme", "expected"), [("rain", "rain"), ("images/rain.png", "")])
def test_gui_theme_is_scoped_to_the_requested_panel(lab: Lab, theme: str, expected: str) -> None:
    ready(lab)
    headers = {**GUI, "X-C300X-Theme": theme}
    assert call(lab, "POST", "/ui/panel/alarm", b"", headers, ui=True)[0] == 202
    for name in (expected, ""):
        with open_session(lab)[0] as panel:
            panel.sendall(b"exit\n")
            assert b"END" in read_all(panel)
        assert (lab.dir / "panel.theme").read_text().strip() == name


@pytest.mark.parametrize("sha", [SHA, SHA.upper()])
def test_a_session_runs_the_program_on_the_connection_and_ends_with_its_code(lab: Lab, sha: str) -> None:
    ready(lab)
    (lab.dir / "panel.rc").write_text("5")
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 202

    sock, head = open_session(lab, sha)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 Switching Protocols\r\n")
        assert b"Upgrade: c300x-panel\r\n" in head and b"Connection: Upgrade\r\n" in head
        assert state(lab) == "active"
        # The guard is there and the marker says that the GUI may be hidden.
        assert (lab.dir / "gui-hidden").exists() and (lab.dir / "guard.fifo").exists()
        sock.sendall(b"PEEK 1\n")
        assert read_all(sock) == b"READY PEEK 1\nEND 5\n"
        wait_state(lab, "sleep")
        assert lab.plane_log() == [] and (lab.dir / "guard.fifo").exists()
        assert call(lab, "GET", "/api/v1/panel")[1]["state"] == "active"
        if sha == SHA:
            send_udp_event(lab.udp_port, RING)
            wait_state(lab, "idle", seconds=1)

    assert (lab.dir / "panel.args").read_text().split() == [str(lab.dir / "panel"), "--live"]
    wait_state(lab, "idle")
    # The GUI is opaque again, no marker, no guard, and the video plane is black.
    assert lab.plane_log() == ["alpha 1 255"]
    assert not (lab.dir / "gui-hidden").exists() and not (lab.dir / "guard.fifo").exists()
    assert (lab.dir / "fb0").read_bytes() == b"\0" * SCREEN
    assert call(lab, "GET", "/api/v1/panel")[1]["last_exit"] == 5


def test_a_request_while_an_idle_panel_hands_back_opens_the_next(lab: Lab) -> None:
    """"Open Smart Home on display" pressed as the panel closes on its idle limit.

    The ended panel keeps the GUI covered until the launcher's next state
    read. A request in that time ends the hand-back at once and is taken,
    so Home Assistant is asked again and its session starts the next panel.
    """
    assert call(lab, "POST", "/api/v1/events/subscriptions", json.dumps({
        "callback_url": "http://127.0.0.1:9/api/webhook/panel", "token": "t" * 16,
        "events": ["display.panel_open"]}).encode())[0] == 201
    ready(lab)
    (lab.dir / "panel.rc").write_text("5")
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 202
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"first\n")
        assert read_all(sock) == b"READY first\nEND 5\n"
    wait_state(lab, "sleep")
    assert lab.plane_log() == []

    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True) == (202, {"state": "requested"})
    assert state(lab) == "requested"
    # The GUI is shown again while Home Assistant connects.
    assert lab.plane_log() == ["alpha 1 255"] and not (lab.dir / "gui-hidden").exists()
    events = [event for event in call(lab, "GET", "/api/v1/events/recent")[1]["events"]
              if event["type"] == "display.panel_open"]
    assert len(events) == 2
    (lab.dir / "panel.rc").write_text("0")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        assert state(lab) == "active"
        sock.sendall(b"second\n")
        assert read_all(sock) == b"READY second\nEND 0\n"
    wait_state(lab, "idle")


def test_a_request_while_the_guard_shows_the_gui_opens_the_next_after_it(lab: Lab) -> None:
    """"Open Smart Home on display" as the panel closes, with the GUI shown by the guard.

    When the agent cannot set the GUI's plane itself, the guard shows it
    with the station's tool, and the plane stays the guard's until the tool
    is done. The request is taken then; Home Assistant is asked only after
    the tool, so its session finds the plane free and starts the next panel.
    """
    assert call(lab, "POST", "/api/v1/events/subscriptions", json.dumps({
        "callback_url": "http://127.0.0.1:9/api/webhook/panel", "token": "t" * 16,
        "events": ["display.panel_open"]}).encode())[0] == 201

    def opened() -> int:
        return len([event for event in call(lab, "GET", "/api/v1/events/recent")[1]["events"]
                    if event["type"] == "display.panel_open"])

    ready(lab)
    (lab.dir / "panel.rc").write_text("5")
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 202
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"first\n")
        assert read_all(sock) == b"READY first\nEND 5\n"
    wait_state(lab, "sleep")

    (lab.dir / "alpha-fails").touch()
    (lab.dir / "tool.waits").touch()
    try:
        assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True) == (202, {"state": "requested"})
        # The guard's tool still runs: the screen stays held, nobody is asked yet.
        time.sleep(0.3)
        assert state(lab) == "requested" and opened() == 1
    finally:
        (lab.dir / "alpha-fails").unlink()
        (lab.dir / "tool.waits").unlink()
    deadline = time.monotonic() + 5
    while opened() < 2:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert lab.plane_log()[-1] == "tool 1 1 255" and state(lab) == "requested"
    (lab.dir / "panel.rc").write_text("0")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        assert state(lab) == "active"
        sock.sendall(b"second\n")
        assert read_all(sock) == b"READY second\nEND 0\n"
    wait_state(lab, "idle")


def test_a_session_needs_the_program_home_assistant_means(lab: Lab) -> None:
    ready(lab)
    sock, head = open_session(lab, "g" * 64)
    with sock:
        assert head.startswith(b"HTTP/1.1 400 ")
        assert json.loads(read_all(sock)) == {"ok": False, "error": "panel_invalid_sha256"}
    sock, head = open_session(lab, "f" * 64)
    with sock:
        assert head.startswith(b"HTTP/1.1 409 ")
        assert json.loads(read_all(sock)) == {"ok": False, "error": "panel_binary_mismatch"}
    assert call(lab, "GET", "/api/v1/panel/session") == (400, {"ok": False, "error": "panel_upgrade_required"})
    assert state(lab) == "idle" and lab.plane_log() == []


# The child gives up both copies of the old stream. Only the agent now
# holds it, and only the control channel can deliver its replacement.
RESUMABLE_CHILD = r"""
import os
import socket
import time
from pathlib import Path

control = socket.socket(fileno=3)
assert control.family == socket.AF_UNIX and control.type == socket.SOCK_SEQPACKET
control.settimeout(4)
saved = input()
print(os.getpid(), flush=True)
os.close(0)
os.close(1)
control.sendall(b"D")
while True:
    data, fds, flags, _ = socket.recv_fds(control, 16, 8)
    assert not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
    if data == b"K":
        assert not fds
        with Path("../beats").open("a") as out:
            print(time.monotonic(), file=out)
        continue
    assert data == b"R" and len(fds) == 1
    with socket.socket(fileno=fds[0]) as client:
        client.settimeout(5)
        assert client.makefile("rb").readline() == b"continue\n"
        client.sendall(f"{os.getpid()} {saved}\n".encode())
    break
"""


def refuse_resume(lab: Lab, sha: str = SHA) -> None:
    sock, head = open_session(lab, sha, resume=True)
    with sock:
        assert head.startswith(b"HTTP/1.1 409 ")


def offline_child(lab: Lab) -> int:
    ready(lab)
    (lab.dir / "python").symlink_to(sys.executable)
    (lab.dir / "panel.resume").write_text(RESUMABLE_CHILD)
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        refuse_resume(lab)
        sock.sendall(b"page-6\n")
        pid = int(read_all(sock, seconds=3))
    assert pid == int((lab.dir / "panel.pid").read_text())
    assert call(lab, "GET", "/api/v1/panel")[1]["state"] == "offline"
    return pid


def test_resume_reconnects_only_the_offline_child(lab: Lab) -> None:
    pid = offline_child(lab)
    refuse_resume(lab, "f" * 64)
    assert call(lab, "GET", "/api/v1/panel/resume")[0] == 400
    beats = lab.dir / "beats"
    deadline = time.monotonic() + 4
    while not beats.exists() or beats.read_text().count("\n") < 2:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    first, second, *_ = map(float, beats.read_text().splitlines())
    assert 0.5 < second - first < 2
    assert lab.plane_log() == [] and (lab.dir / "gui-hidden").exists()
    sock, head = open_session(lab, resume=True)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 Switching Protocols\r\n")
        assert b"Upgrade: c300x-panel\r\n" in head and b"Connection: Upgrade\r\n" in head
        assert call(lab, "GET", "/api/v1/panel")[1]["state"] == "active"
        refuse_resume(lab)
        sock.sendall(b"continue\n")
        assert read_all(sock) == f"{pid} page-6\nEND 0\n".encode()
    refuse_resume(lab)
    wait_state(lab, "idle")
    refuse_resume(lab)


def test_local_ring_preempts_offline_panel(lab: Lab) -> None:
    pid = offline_child(lab)
    send_udp_event(lab.udp_port, RING)
    wait_state(lab, "idle", seconds=2)
    assert call(lab, "GET", "/api/v1/panel")[1]["last_exit"] == 143
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert lab.plane_log() == ["alpha 1 255"]
    refuse_resume(lab)


def test_one_session_at_a_time_and_never_beside_a_camera_view(lab: Lab) -> None:
    ready(lab)
    (lab.dir / "panel.waits").write_text("")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"x\n")
        sock.settimeout(5)
        assert sock.recv(64) == b"READY x\n"

        second, answer = open_session(lab)
        with second:
            assert answer.startswith(b"HTTP/1.1 409 ")
            assert json.loads(read_all(second)) == {"ok": False, "error": "panel_busy"}
        assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True) == (409, {"state": "unavailable"})
        lab.api("", {"id": "camera.front", "url": "rtsp://127.0.0.1:9/front"})
        assert lab.ui("start", {"id": "camera.front"}, status=409)["error"] == "livecam_device_busy"

        os.kill(int((lab.dir / "panel.pid").read_text()), signal.SIGTERM)
        assert read_all(sock) == b"END 143\n"
    wait_state(lab, "idle")


def test_no_session_while_a_camera_is_shown(lab: Lab) -> None:
    ready(lab)
    lab.camera()
    lab.view()

    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 409 ")
        assert json.loads(read_all(sock)) == {"ok": False, "error": "panel_livecam_active"}
    assert call(lab, "POST", "/ui/panel/open", b"{}", GUI, ui=True)[0] == 409


@pytest.mark.parametrize("frame", [RING, ANSWER])
def test_a_door_call_ends_the_panel(lab: Lab, frame: str) -> None:
    ready(lab)
    (lab.dir / "panel.waits").write_text("")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"go\n")
        sock.settimeout(5)
        assert sock.recv(64) == b"READY go\n"
        started = time.monotonic()
        send_udp_event(lab.udp_port, frame)
        assert read_all(sock) == b"END 143\n"
        assert time.monotonic() - started < 2
    assert (lab.dir / "panel.log").read_text().split() == ["term"]
    wait_state(lab, "idle")
    assert lab.plane_log() == ["alpha 1 255"]


def test_the_stations_own_video_ends_the_panel_and_stays(lab: Lab) -> None:
    ready(lab)
    (lab.dir / "panel.waits").write_text("")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"go\n")
        sock.settimeout(5)
        assert sock.recv(64) == b"READY go\n"
        (lab.dir / "fb0").write_bytes(b"\x7f" * SCREEN)
        (lab.dir / "lcdsink").write_text("1")
        assert read_all(sock) == b"END 143\n"
    # What is on the video plane now is the station's.
    assert (lab.dir / "fb0").read_bytes() == b"\x7f" * SCREEN
    sock, head = open_session(lab)
    with sock:
        assert json.loads(read_all(sock)) == {"ok": False, "error": "panel_video_busy"}


def test_a_panel_that_ignores_the_end_is_killed(lab: Lab) -> None:
    ready(lab)
    (lab.dir / "panel.stubborn").write_text("")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"go\n")
        sock.settimeout(5)
        assert sock.recv(64) == b"READY go\n"
        started = time.monotonic()
        send_udp_event(lab.udp_port, RING)
        assert read_all(sock) == b"END 137\n"
        assert 1.8 < time.monotonic() - started < 4
    assert lab.plane_log() == ["alpha 1 255"]


def test_an_agent_that_is_ended_ends_the_panel_and_shows_the_gui(lab: Lab) -> None:
    ready(lab)
    (lab.dir / "panel.waits").write_text("")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"go\n")
        sock.settimeout(5)
        assert sock.recv(64) == b"READY go\n"
        assert lab.process is not None
        lab.process.terminate()
        lab.process.wait(timeout=10)
        assert read_all(sock) == b"END 143\n"
    assert lab.plane_log() == ["alpha 1 255"] and not (lab.dir / "gui-hidden").exists()


def test_a_killed_agent_leaves_the_gui_to_the_guard(lab: Lab) -> None:
    ready(lab)
    (lab.dir / "panel.waits").write_text("")
    sock, head = open_session(lab)
    with sock:
        assert head.startswith(b"HTTP/1.1 101 ")
        sock.sendall(b"go\n")
        sock.settimeout(5)
        assert sock.recv(64) == b"READY go\n"
        assert lab.process is not None
        lab.process.kill()
        lab.process.wait(timeout=10)
        lab.wait_plane_log(["tool 1 1 255"])
        assert (lab.dir / "gui-hidden").exists()
        os.kill(int((lab.dir / "panel.pid").read_text()), signal.SIGKILL)


@pytest.mark.parametrize("end", ["normal", "guard", "missing", "unknown"])
def test_local_alpha_panel_is_independent_of_camera_support(tmp_path, preload, monkeypatch, end):
    version = "3.0.7" if end == "unknown" else "3.0.6"
    agent = station_agent("C300X", version, markers=["libQt5Core.so.5"], defines=PINNED)
    monkeypatch.setenv("C300X_PANEL_DIR", str(tmp_path / "panel"))
    local_panel_files(tmp_path, monkeypatch, missing=end == "missing")
    (tmp_path / "gui-hidden").touch()
    station = start_lab(agent, preload, tmp_path)
    try:
        assert station.api()["supported"] is False
        supported = call(station, "GET", "/api/v1/panel")[1]["supported"]
        if end == "unknown":
            assert not supported and station.plane_log() == []
            return
        assert station.plane_log() == ["local 1 1"]
        if end == "missing":
            assert not supported
            return
        assert supported
        ready(station)
        if end == "guard":
            (tmp_path / "panel.waits").touch()
        with open_session(station)[0] as sock:
            sock.settimeout(5)
            sock.sendall(b"go\n")
            if end == "guard":
                assert sock.recv(64) == b"READY go\n"
                station.process.kill()
                station.process.wait(timeout=10)
                try:
                    station.wait_plane_log(["local 1 1", "tool 1 1"])
                finally:
                    os.kill(int((tmp_path / "panel.pid").read_text()), signal.SIGKILL)
            else:
                assert b"END" in read_all(sock)
                assert station.plane_log() == ["local 1 1", "local 1 1"]
                assert not (tmp_path / "gui-hidden").exists()
            assert (tmp_path / "panel.args").read_text().split()[-1] == "--live-local"
    finally:
        stop_lab(station)


def test_the_ui_routes_tell_nothing_more(lab: Lab) -> None:
    ready(lab)
    status, body = call(lab, "GET", "/ui/panel/state", ui=True)
    assert (status, body) == (200, {"state": "idle"})
    assert call(lab, "POST", "/ui/panel/state", b"{}", GUI, ui=True)[0] == 405
    assert call(lab, "GET", "/ui/panel/other", ui=True)[0] == 404


def make_dry(tree: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["make", "-n", "-C", str(tree / "native_agent"), "-W", "src/panel_access.c", *arguments],
                          capture_output=True, text=True, timeout=60, check=False)


@pytest.mark.parametrize("lock", [None, "{}", '{"binary_sha256": "abc"}', "digest"])
def test_the_armhf_agent_takes_the_panel_digest_only_from_the_lock(tmp_path: Path, lock: str | None) -> None:
    root = Path(__file__).resolve().parents[1]
    locked, test = "c" * 64, "d" * 64
    (tmp_path / "native_agent/src").mkdir(parents=True)
    for name in ("Makefile", "VERSION", "src/panel_access.c", "src/panel_access.h"):
        (tmp_path / "native_agent" / name).write_bytes((root / "native_agent" / name).read_bytes())
    if lock is not None:
        (tmp_path / "panel").mkdir()
        text = json.dumps({"schema": 1, "binary_sha256": locked, "binary_size": 1}, indent=2) if lock == "digest" else lock
        (tmp_path / "panel/build-lock.json").write_text(text)
    expected = locked if lock == "digest" else ""
    define = "-DC300X_PANEL_SHA256='\"{}\"'"

    armhf = make_dry(tmp_path, "build/armhf/panel_access.o", f"C300X_TEST_PANEL_SHA256={test}", f"PANEL_SHA256={test}",
                     f"PANEL_LOCK={tmp_path}/other.json")
    assert armhf.returncode == 0, armhf.stderr
    assert define.format(expected) in armhf.stdout and test not in armhf.stdout
    host = make_dry(tmp_path, "build/host/panel_access.o")
    assert host.returncode == 0 and define.format(expected) in host.stdout
    host = make_dry(tmp_path, "build/host/panel_access.o", f"C300X_TEST_PANEL_SHA256={test}")
    assert host.returncode == 0 and define.format(test) in host.stdout
    for goal in ("armhf", "armhf-abi-check", "armhf-stack-check"):
        refused = make_dry(tmp_path, goal, f"C300X_TEST_PANEL_SHA256={test}")
        assert refused.returncode != 0 and "for host test builds only" in refused.stderr
    refused = make_dry(tmp_path, "all", "C300X_TEST_PANEL_SHA256=x'y")
    assert refused.returncode != 0 and "64 lowercase hex digits" in refused.stderr

"""Microphone capture: the agent sends the station's microphone to a client."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, HTTPResponse
from pathlib import Path

import pytest
from native_build import default_host_agent, station_agent
from test_native_announce import (
    AMIXER,
    FW306_BUSY,
    fw306_card_in_use,
    fw306_sound_card,
    wav,
)

from native_agent.test.smoke import (
    HEALTH_READY_TIMEOUT,
    free_tcp_ports,
    free_udp_port,
    send_udp_event,
)

ROOT = Path(__file__).resolve().parents[1]
PATH = "/api/v1/mic"
ANNOUNCE = "/api/v1/announcements"
# The recorder's stand-in writes its pieces of sound and ends as the file
# record-exit says. Beside it runs what the sound driver does on the device:
# once the recorder has ended, however, the capture side is closed, and the
# driver of this firmware switches the sound state off by itself.
ARECORD = """#!/bin/sh
echo "arecord $*" >> "$LAB/log"
echo "state: RUNNING" > "$LAB/pcm-capture"
setsid sh -c 'while kill -0 "$1" 2>/dev/null; do sleep 0.02; done
echo closed > "$LAB/pcm-capture"
[ -f "$LAB/driver-keeps-state" ] || echo 0 > "$LAB/mixer/Zia_Aud_St"' driver $$ >/dev/null 2>&1 3>&- &
echo $$ > "$LAB/arecord.pid.new" && mv "$LAB/arecord.pid.new" "$LAB/arecord.pid"
[ ! -f "$LAB/record-fails" ] || exit 1
i=0
while [ "$i" -lt "$(cat "$LAB/record-pieces")" ]; do
    cat "$LAB/piece.raw" 2>/dev/null || { trap - PIPE; kill -PIPE $$; }
    i=$((i + 1)); sleep 0.05
done
exit 0
"""
# The player's stand-in for the tone. Beside it runs what the sound driver
# does: once the player has ended, however, this firmware's driver switches the
# sound state off and the playing side is closed. The player's number is
# written once that runs in a session of its own, out of reach of a kill of
# the capture's process group.
MIC_APLAY = """#!/bin/sh
echo "aplay $*" >> "$LAB/log"
echo "state: RUNNING" > "$LAB/pcm-status"
rm -f "$LAB/aplay.driver"
setsid sh -c 'touch "$LAB/aplay.driver"; while kill -0 "$1" 2>/dev/null; do sleep 0.02; done
[ -f "$LAB/driver-keeps-state" ] || echo 0 > "$LAB/mixer/Zia_Aud_St"
echo closed > "$LAB/pcm-status"' driver $$ >/dev/null 2>&1 3>&- &
until [ -f "$LAB/aplay.driver" ]; do sleep 0.01; done
echo $$ > "$LAB/aplay.pid.new" && mv "$LAB/aplay.pid.new" "$LAB/aplay.pid"
sleep "$(cat "$LAB/play-seconds")"
echo played >> "$LAB/log"
exit "$(cat "$LAB/play-exit")"
"""
# The chip tool's stand-in keeps the chip's configuration in one file. Loading
# the one for recording also moves two controls, as the chip's registers do.
ZL_TOOL = """#!/bin/sh
echo "chip[$LD_LIBRARY_PATH] $*" >> "$LAB/log"
case "$1" in
READ_CURRENT_CFGR) [ ! -f "$LAB/chip-unreadable" ] || exit 1; cp "$LAB/chip.cr" ZLUpload_CFRegister_RAM.cr;;
DOWNLOAD_CR)
    [ ! -f "$LAB/chip-fails" ] || exit 1
    cp "$2" "$LAB/chip.cr"
    case "$2" in */MEMO_RECORD.cr) echo 10 > "$LAB/mixer/ZL0_Rout_Gain_Volume"; echo 99 > "$LAB/mixer/ZL0_Sout_Gain_Volume";; esac;;
esac
"""
CONTROLS = {
    "ZL0_Mute_Rout": "on", "ZL0_Mute_Sout": "on", "ZL0_AEC_Adaptation_Disable": "on",
    "ZL0_LEC_Adaptation_Disable": "on", "ZL0_Rout_Gain_Volume": "85", "ZL0_Sout_Gain_Volume": "40",
    "TPA2028D1_Volume": "0",
}
ROUTE = [
    "chip[{lib}] READ_CURRENT_CFGR",
    "mixer Zia_Aud_St=12",
    "chip[{lib}] DOWNLOAD_CR {profiles}/MEMO_RECORD.cr NOT_SAVE NOT_FORCE",
    "mixer ZL0_Mute_Sout=off",
    "mixer ZL0_AEC_Adaptation_Disable=off",
    "mixer ZL0_LEC_Adaptation_Disable=off",
    "arecord -q -t raw -D {device} -f S16_LE -r 8000 -c 2 -d 20",
]
# The station's key tone as its own software plays it, up to the player; then
# the player's end, the amplifier off and the speaker muted.
TONE_ON = [
    "mixer Zia_Aud_St=1",
    "chip[{lib}] DOWNLOAD_CR {profiles}/BEEP.cr NOT_SAVE NOT_FORCE",
    "mixer ZL0_Rout_Gain_Volume=64",
    "mixer TPA2028D1_Volume=14",
    "mixer ZL0_Mute_Rout=off",
    "aplay -q -D {device} -d 1 {beep}",
]
TONE_OFF = ["mixer TPA2028D1_Volume=0", "mixer ZL0_Mute_Rout=on"]
TONE = [*TONE_ON, "played", *TONE_OFF]
CUE = '{"cue": true}'
# The configuration the chip had, then every control as it was.
RESTORE = ["chip[{lib}] DOWNLOAD_CR {profiles}/IP_PE.cr NOT_SAVE NOT_FORCE",
           *(f"mixer {name}={value}" for name, value in CONTROLS.items())]
RING = "*8*1#1#4#21*10##"
CAMERA_VIEW = "*8*1#5#4#21*10##"
ANSWER = "*8*2#1#4*21##"
RING_HOLD = 2
# Seconds after giving way before a sound state the capture left is looked at, in the tests.
YIELD_DELAY = 1
PIECE = bytes(range(256)) * 4
IDLE = {"ok": True, "supported": True, "capturing": False, "busy": False, "result": "",
        "rate": 8000, "channels": 2, "max_seconds": 20}


def profile(seed: int, lines: int = 40) -> str:
    return "".join(f"{(seed * 4099 + line * 7) % 65536:04X}\n" for line in range(lines))


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return default_host_agent(tmp_path_factory)


def model_binary(model: str, firmware: str) -> Path:
    """The agent as it finds itself on another station: its model file and display program."""

    return station_agent(model, firmware, markers=("BtClass100" if model == "C100X" else "libQt5Core.so.5",))


@pytest.fixture(scope="module")
def fw306_binary() -> Path:
    return model_binary("C300X", "3.0.6")


@pytest.fixture(scope="module")
def c100x_binary() -> Path:
    return model_binary("C100X", "1.5.8")


@dataclass
class Capture:
    """One started capture: the connection its sound comes over."""

    conn: HTTPConnection
    response: HTTPResponse

    @property
    def status(self) -> int:
        return self.response.status

    def close(self) -> None:
        # The response holds the socket open as long as it lives.
        self.response.close()
        self.conn.close()

    def rest(self) -> bytes:
        try:
            return self.response.read()
        finally:
            self.close()

    def error(self) -> str:
        return json.loads(self.rest())["error"]


@dataclass
class Lab:
    port: int
    udp_port: int
    dir: Path
    token: str = ""
    lib: str = "/home/bticino/lib"
    device: str = "plughw:0,0"
    process: subprocess.Popen[bytes] | None = None
    start: Callable[[], subprocess.Popen[bytes]] | None = None
    new_ports: Callable[[], None] | None = None
    open: list[Capture] = field(default_factory=list)

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": "Bearer " + self.token}

    def restart(self) -> None:
        """Start the agent again; on a port another test took meanwhile, with new ports."""

        assert self.start is not None and self.new_ports is not None
        for _ in range(5):
            self.process = self.start()
            if self._serving():
                return
            self.new_ports()
        raise AssertionError("no free ports for the agent after five tries")

    def _serving(self) -> bool:
        assert self.process is not None
        deadline = time.monotonic() + HEALTH_READY_TIMEOUT
        while True:
            if self.process.poll() is not None:
                return False
            try:
                code, _ = self.request("GET", PATH)
            except (OSError, ValueError):
                code = 0
            if code == 200:
                return True
            assert time.monotonic() < deadline, f"the agent did not answer on port {self.port}"
            time.sleep(0.05)

    def request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=None if payload is None else json.dumps(payload), headers=self.headers)
            result = conn.getresponse()
            return result.status, json.loads(result.read())
        finally:
            conn.close()

    def status(self) -> dict:
        code, body = self.request("GET", PATH)
        assert code == 200, body
        return body

    def post(self, path: str, payload: dict | None = None, *, status: int = 200) -> dict:
        code, body = self.request("POST", path, payload or {})
        assert code == status, body
        return body

    def capture(self, body: str | None = "{}") -> Capture:
        """Ask for the microphone; the answer comes once the device let it go or refused."""

        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", PATH + "/actions/start", body=body, headers=self.headers)
        capture = Capture(conn, conn.getresponse())
        self.open.append(capture)
        return capture

    def log(self) -> list[str]:
        path = self.dir / "log"
        return path.read_text().splitlines() if path.exists() else []

    def lines(self, lines: list[str]) -> list[str]:
        return [line.format(lib=self.lib, profiles=self.dir / "microsemi", device=self.device,
                            beep=self.dir / "beep.wav") for line in lines]

    def mixer(self, name: str, value: str | None = None) -> str:
        path = self.dir / "mixer" / name
        if value is not None:
            path.write_text(value + "\n")
        return path.read_text().strip()

    def result(self, seconds: float = 10) -> str:
        """How the capture ended, once the audio chip is set back."""

        deadline = time.monotonic() + seconds
        while True:
            body = self.status()
            if not body["busy"] and body["result"]:
                return body["result"]
            assert time.monotonic() < deadline, (body, self.log())
            time.sleep(0.02)

    def wait_free(self, seconds: float = 10) -> None:
        deadline = time.monotonic() + seconds
        while self.status()["busy"]:
            assert time.monotonic() < deadline, self.log()
            time.sleep(0.02)

    def recorder_alive(self) -> bool:
        pid = int((self.dir / "arecord.pid").read_text())
        try:
            os.kill(pid, 0)
            status = Path(f"/proc/{pid}/status").read_text()
        except (ProcessLookupError, FileNotFoundError):
            return False
        return status.split("State:")[1].split()[0] != "Z"

    def wait_recorder_gone(self, seconds: float = 1) -> None:
        deadline = time.monotonic() + seconds
        while self.recorder_alive():
            assert time.monotonic() < deadline, "the recorder still runs"
            time.sleep(0.01)

    def long_capture(self, body: str | None = "{}") -> Capture:
        """A capture that runs until something ends it; its first piece has arrived."""

        (self.dir / "record-pieces").write_text("600\n")
        capture = self.capture(body)
        assert capture.status == 200
        assert capture.response.read(len(PIECE)) == PIECE
        return capture

    def state_saved(self) -> bool:
        return (self.dir / "state" / "state").exists()

    def tone_marked(self) -> bool:
        return (self.dir / "state" / "cue").exists()

    def as_saved(self) -> bool:
        """The audio chip and the controls are what they were before the capture."""

        return ((self.dir / "chip.cr").read_text() == profile(1) and self.mixer("Zia_Aud_St") == "0"
                and {name: self.mixer(name) for name in CONTROLS} == CONTROLS)

    def wait_player(self, seconds: float = 5) -> None:
        """The player of the tone runs."""

        deadline = time.monotonic() + seconds
        while not (self.dir / "aplay.pid").exists():
            assert time.monotonic() < deadline, self.log()
            time.sleep(0.01)


def make_lab(binary: Path, tmp_path: Path, *, events: bool = True, video: bool = False,
             station: dict[str, str] | None = None, **device: str) -> Iterator[Lab]:
    lab = Lab(0, 0, tmp_path, token=secrets.token_hex(16), **device)

    def new_ports() -> None:
        lab.port, ui_port, own, rtsp = free_tcp_ports(4)
        lab.udp_port = free_udp_port()
        config = {
            "listen": {"host": "127.0.0.1", "apiPort": lab.port, "uiPort": ui_port},
            "api": {"token": lab.token},
            "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
            "activations": {"enabled": False, "autoDiscover": False},
            "events": {"udp": {"enabled": events, "group": "239.255.76.67", "port": lab.udp_port}},
            "answeringMachine": {"messages": {"enabled": False}},
            "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
            "video": {"enabled": video, "rtsp": {"port": rtsp, "rtpPortStart": 12000, "rtpPortCount": 4}},
            "displayBridge": {"enabled": False},
            "mqtt": {"enabled": False}, "mdns": {"enabled": False},
        }
        (tmp_path / "config.json").write_text(json.dumps(config))

    new_ports()
    lab.new_ports = new_ports
    (tmp_path / "mixer").mkdir()
    for name, value in {"Zia_Aud_St": "0", **CONTROLS}.items():
        (tmp_path / "mixer" / name).write_text(value + "\n")
    for name, text in (("mic-amixer", AMIXER), ("mic-aplay", MIC_APLAY), ("mic-arecord", ARECORD), ("mic-zl", ZL_TOOL)):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o700)
    (tmp_path / "microsemi").mkdir()
    for seed, name in enumerate(("IP_PE", "MEMO_RECORD", "MEMO_AM_PLAY", "RING", "BEEP"), start=1):
        (tmp_path / "microsemi" / f"{name}.cr").write_text(profile(seed))
    # As on the device: the configuration for calls, with one register changed since.
    (tmp_path / "chip.cr").write_text(profile(1).replace(profile(1).splitlines()[5], "BEEF", 1))
    for name in ("pcm-status", "pcm-capture"):
        (tmp_path / name).write_text("closed\n")
    (tmp_path / "piece.raw").write_bytes(PIECE)
    (tmp_path / "beep.wav").write_bytes(wav())
    (tmp_path / "record-pieces").write_text("3\n")
    (tmp_path / "play-seconds").write_text("0\n")
    (tmp_path / "play-exit").write_text("0\n")
    # The chip stand-in logs the library path the agent hands it; one from the host would show up there.
    host = {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}
    env = {**host, "LAB": str(tmp_path), "C300X_AMIXER": str(tmp_path / "mic-amixer"),
           "C300X_APLAY": str(tmp_path / "mic-aplay"), "C300X_ARECORD": str(tmp_path / "mic-arecord"),
           "C300X_ZL_TOOL": str(tmp_path / "mic-zl"), "C300X_ZL_CONFIG_DIR": str(tmp_path / "microsemi"),
           "C300X_ZL_PLAY_CONFIG": str(tmp_path / "microsemi/MEMO_AM_PLAY.cr"),
           "C300X_PCM_STATUS": str(tmp_path / "pcm-status"),
           "C300X_PCM_CAPTURE_STATUS": str(tmp_path / "pcm-capture"),
           "C300X_MIC_STATE_DIR": str(tmp_path / "state"), "C300X_MIC_CUE_FILE": str(tmp_path / "beep.wav"), "C300X_MIC_YIELD_DELAY": str(YIELD_DELAY),
           "C300X_ANNOUNCE_FILE": str(tmp_path / "announce.wav"),
           "C300X_ANNOUNCE_RING_HOLD": str(RING_HOLD), "C300X_ANNOUNCE_IDLE_POLL": "0.2", **(station or {})}
    with (tmp_path / "agent.log").open("w") as log:
        def start() -> subprocess.Popen[bytes]:
            return subprocess.Popen([str(binary), "--config", str(tmp_path / "config.json")],
                                    cwd=tmp_path, stdout=log, stderr=log, env=env)

        lab.start = start
        try:
            lab.restart()
            yield lab
        finally:
            for capture in lab.open:
                capture.close()
            if lab.process is not None and lab.process.poll() is None:
                lab.process.terminate()
                lab.process.wait(timeout=5)


@pytest.fixture
def lab(binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Lab]:
    yield from make_lab(binary, tmp_path, events=getattr(request, "param", True))


@pytest.fixture
def video_lab(binary: Path, tmp_path: Path) -> Iterator[Lab]:
    yield from make_lab(binary, tmp_path, video=True)


@pytest.fixture
def fw306_lab(fw306_binary: Path, tmp_path: Path) -> Iterator[Lab]:
    # Firmware 3.0.x: the shared sound device, the chip tool's library in the
    # system's own path, a sound driver that keeps the sound state, and no
    # status files of the sound card: who uses it shows in its device nodes.
    (tmp_path / "driver-keeps-state").touch()
    yield from make_lab(fw306_binary, tmp_path, lib="", device="default", station=fw306_sound_card(tmp_path))


@pytest.fixture
def c100x_lab(c100x_binary: Path, tmp_path: Path) -> Iterator[Lab]:
    yield from make_lab(c100x_binary, tmp_path)


def capabilities(lab: Lab) -> dict:
    code, body = lab.request("GET", "/api/v1/capabilities")
    assert code == 200
    return body["capabilities"]


def test_status_names_the_stream_and_nothing_captured(lab: Lab) -> None:
    assert lab.status() == IDLE
    assert capabilities(lab)["mic_capture"] == {"supported": True, "cue": True}


@pytest.fixture(params=["1.7.19", "2.0.2"])
def qt4_mic(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Lab]:
    yield from make_lab(station_agent("C300X", request.param), tmp_path)


def test_sends_the_microphone_and_sets_the_audio_chip_back(qt4_mic: Lab) -> None:
    lab = qt4_mic
    assert capabilities(lab)["mic_capture"] == {"supported": True, "cue": True}
    capture = lab.capture()

    assert capture.status == 200
    assert capture.response.getheader("Content-Type") == "audio/L16;rate=8000;channels=2"
    assert capture.response.getheader("Connection") == "close"
    assert capture.response.getheader("Content-Length") is None
    # The recorder's own end after its time: nothing but its sound reaches the client.
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"
    # The chip's configuration only in RAM; afterwards the one it had, and the controls.
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])
    assert lab.mixer("Zia_Aud_St") == "0"
    assert (lab.dir / "chip.cr").read_text() == profile(1)
    assert not lab.state_saved()
    assert lab.status() == {**IDLE, "result": "completed"}


def test_says_that_it_captures_and_takes_no_second_capture(lab: Lab) -> None:
    lab.long_capture()

    body = lab.status()
    assert (body["capturing"], body["busy"], body["result"]) == (True, True, "")
    assert lab.state_saved()
    second = lab.capture()
    assert (second.status, second.error()) == (409, "mic_busy")
    assert lab.recorder_alive()


def test_a_client_that_closes_ends_the_capture(lab: Lab) -> None:
    capture = lab.long_capture()

    capture.close()

    assert lab.result() == "closed"
    assert not lab.recorder_alive()
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])
    assert not lab.state_saved()


def test_stop_ends_the_capture_and_sets_the_audio_chip_back(lab: Lab) -> None:
    capture = lab.long_capture()

    body = lab.post(PATH + "/actions/stop")

    assert body["busy"] is True
    lab.wait_recorder_gone()
    # The client sees the end of the sound.
    capture.rest()
    assert lab.result() == "stopped"
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])
    assert lab.mixer("Zia_Aud_St") == "0"


def test_a_stop_without_a_capture_changes_nothing(lab: Lab) -> None:
    assert lab.post(PATH + "/actions/stop") == IDLE
    assert lab.log() == []


def test_waits_a_moment_for_a_device_that_is_about_to_be_idle(lab: Lab) -> None:
    # The end of a key beep: the sound state is off and the player closed within a second.
    lab.mixer("Zia_Aud_St", "3")
    (lab.dir / "pcm-status").write_text("state: RUNNING\n")

    def idle() -> None:
        lab.mixer("Zia_Aud_St", "0")
        time.sleep(0.2)
        (lab.dir / "pcm-status").write_text("closed\n")

    timer = threading.Timer(0.3, idle)
    timer.start()
    started = time.monotonic()
    capture = lab.capture()
    timer.join()

    assert capture.status == 200
    assert time.monotonic() - started >= 0.5
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"


@pytest.mark.parametrize("busy", ["Zia_Aud_St", "pcm-status", "pcm-capture"])
def test_does_not_touch_a_device_that_uses_its_sound_path(lab: Lab, busy: str) -> None:
    if busy == "Zia_Aud_St":
        lab.mixer("Zia_Aud_St", "7")
    else:
        (lab.dir / busy).write_text("state: RUNNING\n")

    started = time.monotonic()
    capture = lab.capture()

    assert (capture.status, capture.error()) == (409, "mic_device_busy")
    # It looked for more than a second, and not much longer.
    assert 1 <= time.monotonic() - started < 4
    assert lab.result() == "device_busy"
    assert lab.log() == []
    assert not lab.state_saved()


def test_a_device_that_takes_its_sound_path_while_it_is_noted_keeps_it(lab: Lab) -> None:
    # The device's own software sets a state between the first look and the switching.
    tool = lab.dir / "mic-zl"
    tool.write_text(ZL_TOOL + 'echo 7 > "$LAB/mixer/Zia_Aud_St"\n')

    capture = lab.capture()

    assert (capture.status, capture.error()) == (409, "mic_device_busy")
    assert lab.result() == "device_busy"
    assert lab.log() == lab.lines(ROUTE[:1])
    assert lab.mixer("Zia_Aud_St") == "7"
    assert not lab.state_saved()


def test_a_sound_state_of_the_device_ends_the_capture_and_nothing_is_set_back(lab: Lab) -> None:
    capture = lab.long_capture()
    # The device's software sets its own state; its driver keeps it when the recorder goes.
    (lab.dir / "driver-keeps-state").touch()

    started = time.monotonic()
    lab.mixer("Zia_Aud_St", "7")
    lab.wait_recorder_gone()

    assert time.monotonic() - started < 1
    capture.rest()
    assert lab.result(YIELD_DELAY + 10) == "yielded"
    # Not the chip's configuration, no control and not the device's sound state.
    assert lab.log() == lab.lines(ROUTE)
    assert lab.mixer("Zia_Aud_St") == "7"
    assert lab.mixer("ZL0_Mute_Sout") == "off"
    assert not lab.state_saved()


@pytest.mark.parametrize("frame", [RING, ANSWER, CAMERA_VIEW], ids=["ring", "answer", "camera view"])
def test_a_door_call_takes_the_sound_path_at_once(lab: Lab, frame: str) -> None:
    capture = lab.long_capture()

    started = time.monotonic()
    send_udp_event(lab.udp_port, frame)
    lab.wait_recorder_gone()

    assert time.monotonic() - started < 1
    capture.rest()
    body = lab.status()
    assert (body["capturing"], body["busy"], body["result"]) == (False, True, "yielded")
    # The device sets its own state for the call.
    lab.mixer("Zia_Aud_St", "7")
    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines(ROUTE)
    assert lab.mixer("Zia_Aud_St") == "7"
    assert not lab.state_saved()


def test_a_door_call_while_the_sound_path_is_switched_leaves_no_sound_state_behind(lab: Lab) -> None:
    # The chip tool takes its time: the door frame comes before the recorder runs.
    tool = lab.dir / "mic-zl"
    tool.write_text(ZL_TOOL + '[ "$1" != DOWNLOAD_CR ] || sleep 30\n')
    result: list[Capture] = []
    thread = threading.Thread(target=lambda: result.append(lab.capture()), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not any("DOWNLOAD_CR" in line for line in lab.log()):
        assert time.monotonic() < deadline, lab.log()
        time.sleep(0.01)

    send_udp_event(lab.udp_port, CAMERA_VIEW)

    # No answer was written yet: the connection just ends.
    thread.join(timeout=5)
    assert not result
    assert lab.result(YIELD_DELAY + 10) == "yielded"
    # No call followed: the state the capture had set is switched off, nothing else.
    assert lab.log() == [*lab.lines(ROUTE[:3]), "mixer Zia_Aud_St=0"]
    assert not lab.state_saved()


def test_media_the_agent_starts_on_the_station_takes_the_sound_path(video_lab: Lab) -> None:
    lab = video_lab
    capture = lab.long_capture()
    rtsp = json.loads((lab.dir / "config.json").read_text())["video"]["rtsp"]["port"]

    # A client asks for the camera: the agent starts a view on the station.
    started = time.monotonic()
    with socket.create_connection(("127.0.0.1", rtsp), timeout=3) as client:
        client.sendall(f"DESCRIBE rtsp://127.0.0.1:{rtsp}/doorbell RTSP/1.0\r\nCSeq: 1\r\n"
                       "Accept: application/sdp\r\n\r\n".encode())
        lab.wait_recorder_gone()

    assert time.monotonic() - started < 1
    capture.rest()
    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines(ROUTE)
    assert not lab.state_saved()


def test_locks_lights_and_the_end_of_a_call_do_not_interrupt(lab: Lab) -> None:
    lab.long_capture()

    for frame in ("*8*19*20##", "*8*21*16##", "*8*3#1#4*21##"):
        send_udp_event(lab.udp_port, frame)
    time.sleep(0.5)

    assert lab.recorder_alive()
    assert lab.status()["capturing"] is True


def test_no_capture_while_a_sound_plays(lab: Lab) -> None:
    (lab.dir / "play-seconds").write_text("30\n")
    sound = wav(30)
    for offset in range(0, len(sound), 4500):
        lab.post(ANNOUNCE + "/audio", {"offset": offset, "data": base64.b64encode(sound[offset:offset + 4500]).decode()})
    lab.post(ANNOUNCE + "/actions/play", {"volume": 50})

    capture = lab.capture()

    assert (capture.status, capture.error()) == (409, "mic_announcement_busy")
    assert not any(line.startswith(("arecord", "chip[")) for line in lab.log())
    lab.post(ANNOUNCE + "/actions/stop")


def test_no_capture_for_a_while_after_a_ring(lab: Lab) -> None:
    send_udp_event(lab.udp_port, RING)
    time.sleep(0.2)

    capture = lab.capture()

    assert (capture.status, capture.error()) == (409, "mic_ring_busy")
    assert lab.log() == []
    time.sleep(RING_HOLD + 0.5)
    assert lab.capture().status == 200


def test_no_sound_is_played_into_a_capture(lab: Lab) -> None:
    lab.long_capture()
    # The file may come while the microphone is on; playing it has to wait.
    lab.post(ANNOUNCE + "/audio", {"offset": 0, "data": base64.b64encode(wav()).decode()})

    assert lab.post(ANNOUNCE + "/actions/play", {"volume": 50}, status=409)["error"] == "announcement_busy"
    assert lab.recorder_alive()
    assert lab.status()["capturing"] is True

    lab.post(PATH + "/actions/stop")
    assert lab.result() == "stopped"
    lab.post(ANNOUNCE + "/actions/play", {"volume": 50})
    deadline = time.monotonic() + 5
    while not any(line.startswith("aplay") for line in lab.log()):
        assert time.monotonic() < deadline, lab.log()
        time.sleep(0.02)


def test_a_chip_that_does_not_take_the_configuration_is_reported_and_set_back(lab: Lab) -> None:
    (lab.dir / "chip-fails").touch()

    capture = lab.capture()

    assert (capture.status, capture.error()) == (500, "mic_sound_path_failed")
    (lab.dir / "chip-fails").unlink()
    assert lab.result() == "sound_path_failed"
    assert lab.log() == [*lab.lines(ROUTE[:3]), "mixer Zia_Aud_St=0", *lab.lines(RESTORE)]
    assert not lab.state_saved()


@pytest.mark.parametrize("flaw", ["unreadable", "unknown"])
def test_a_chip_whose_configuration_is_not_known_is_not_switched(lab: Lab, flaw: str) -> None:
    if flaw == "unreadable":
        (lab.dir / "chip-unreadable").touch()
    else:
        (lab.dir / "chip.cr").write_text(profile(9))

    capture = lab.capture()

    assert (capture.status, capture.error()) == (500, "mic_sound_path_failed")
    assert lab.result() == "sound_path_failed"
    assert lab.log() == lab.lines(ROUTE[:1])
    assert lab.mixer("Zia_Aud_St") == "0"


def test_a_recorder_that_fails_is_reported_and_the_audio_chip_set_back(lab: Lab) -> None:
    (lab.dir / "record-fails").touch()

    capture = lab.capture()

    assert (capture.status, capture.rest()) == (200, b"")
    assert lab.result() == "capture_failed"
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])


def test_a_restarted_agent_ends_the_capture_of_one_that_was_killed(lab: Lab) -> None:
    lab.long_capture()

    assert lab.process is not None
    lab.process.kill()
    lab.process.wait(timeout=5)
    assert lab.recorder_alive()
    lab.restart()

    lab.wait_recorder_gone()
    lab.wait_free()
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])
    assert lab.mixer("Zia_Aud_St") == "0"
    assert not lab.state_saved()
    # What the killed agent captured is not this one's result.
    assert lab.status() == IDLE


def test_a_restarted_agent_sets_back_what_a_killed_one_had_saved(lab: Lab) -> None:
    capture = lab.long_capture()
    assert lab.process is not None
    lab.process.kill()
    lab.process.wait(timeout=5)
    # The recorder ended with its client; only the saved state is left.
    capture.close()
    lab.wait_recorder_gone(5)
    assert lab.state_saved()

    lab.restart()

    lab.wait_free()
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])
    assert not lab.state_saved()


def test_an_agent_that_ends_while_capturing_sets_the_audio_chip_back(lab: Lab) -> None:
    lab.long_capture()

    assert lab.process is not None
    lab.process.terminate()
    lab.process.wait(timeout=10)

    assert not lab.recorder_alive()
    deadline = time.monotonic() + 10
    while lab.state_saved():
        assert time.monotonic() < deadline, lab.log()
        time.sleep(0.02)
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])


def test_a_second_agent_leaves_the_capture_of_the_running_one_alone(lab: Lab) -> None:
    lab.long_capture()

    assert lab.start is not None
    second = lab.start()
    assert second.wait(timeout=10) != 0

    assert lab.recorder_alive()
    assert lab.status()["capturing"] is True


def test_a_device_without_the_sound_tools_offers_nothing(lab: Lab) -> None:
    (lab.dir / "mic-arecord").unlink()

    assert lab.status()["supported"] is False
    capture = lab.capture()
    assert (capture.status, capture.error()) == (409, "mic_unsupported")
    assert capabilities(lab)["mic_capture"] == {"supported": False, "cue": False}


@pytest.mark.parametrize("lab", [False], indirect=True, ids=["without door events"])
def test_without_door_events_nothing_is_offered(lab: Lab) -> None:
    # A capture could not give way to a door call.
    assert lab.status()["supported"] is False
    capture = lab.capture()
    assert (capture.status, capture.error()) == (409, "mic_unsupported")


def test_the_c100x_offers_no_capture_and_is_not_touched(c100x_lab: Lab) -> None:
    lab = c100x_lab
    # Even with what a C300X agent would have left there.
    (lab.dir / "state").mkdir()
    (lab.dir / "state" / "state").write_text("profile=IP_PE.cr\n")

    assert lab.status() == {**IDLE, "supported": False}
    capture = lab.capture()
    assert (capture.status, capture.error()) == (409, "mic_unsupported")
    assert capabilities(lab)["mic_capture"] == {"supported": False, "cue": False}
    time.sleep(0.5)
    assert lab.log() == []


def test_firmware_3_0_records_from_the_shared_device_and_switches_the_state_off_itself(fw306_lab: Lab) -> None:
    lab = fw306_lab
    assert lab.status() == IDLE
    assert capabilities(lab)["mic_capture"] == {"supported": True, "cue": True}

    capture = lab.capture()

    assert capture.status == 200
    assert capture.response.getheader("Content-Type") == "audio/L16;rate=8000;channels=2"
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"
    # Never the card itself, no library path for the chip tool, and the sound
    # state the driver kept is switched off before the chip is set back.
    assert lab.log() == [*lab.lines(ROUTE), "mixer Zia_Aud_St=0", *lab.lines(RESTORE)]
    assert "arecord -q -t raw -D default -f S16_LE -r 8000 -c 2 -d 20" in lab.log()
    assert "chip[] READ_CURRENT_CFGR" in lab.log()
    assert lab.mixer("Zia_Aud_St") == "0"
    assert not lab.state_saved()


@pytest.mark.parametrize("busy", [*FW306_BUSY, "pcm-capture"])
def test_firmware_3_0_does_not_touch_a_sound_card_in_use_or_one_it_cannot_look_at(fw306_lab: Lab, busy: str) -> None:
    fw306_card_in_use(fw306_lab.dir, busy)

    capture = fw306_lab.capture()

    assert (capture.status, capture.error()) == (409, "mic_device_busy")
    assert fw306_lab.result() == "device_busy"
    assert fw306_lab.log() == []
    assert not fw306_lab.state_saved()


def test_firmware_3_0_stop_sets_the_audio_chip_back(fw306_lab: Lab) -> None:
    lab = fw306_lab
    capture = lab.long_capture()

    lab.post(PATH + "/actions/stop")

    capture.rest()
    assert lab.result() == "stopped"
    assert lab.log() == [*lab.lines(ROUTE), "mixer Zia_Aud_St=0", *lab.lines(RESTORE)]


def test_firmware_3_0_gives_way_to_a_door_call_and_to_the_devices_sound_state(fw306_lab: Lab) -> None:
    lab = fw306_lab
    capture = lab.long_capture()

    send_udp_event(lab.udp_port, RING)
    lab.wait_recorder_gone()
    capture.rest()
    # The device sets its own state for the call.
    lab.mixer("Zia_Aud_St", "1")

    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines(ROUTE)
    assert lab.mixer("Zia_Aud_St") == "1"

    # Later, while a capture runs, the device's software sets a state without a frame.
    lab.mixer("Zia_Aud_St", "0")
    time.sleep(RING_HOLD + 0.5)
    (lab.dir / "log").unlink()
    capture = lab.long_capture()
    lab.mixer("Zia_Aud_St", "3")
    lab.wait_recorder_gone()
    capture.rest()
    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines(ROUTE)
    assert lab.mixer("Zia_Aud_St") == "3"


def test_firmware_3_0_switches_off_the_state_a_capture_that_gave_way_left(fw306_lab: Lab) -> None:
    lab = fw306_lab
    capture = lab.long_capture()

    # A view that the station then does not show: no state of its own follows.
    send_udp_event(lab.udp_port, CAMERA_VIEW)
    lab.wait_recorder_gone()
    capture.rest()

    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == [*lab.lines(ROUTE), "mixer Zia_Aud_St=0"]
    assert lab.mixer("ZL0_Mute_Sout") == "off"


def test_a_tone_before_the_microphone_and_one_after_it(lab: Lab) -> None:
    capture = lab.capture(CUE)

    assert capture.status == 200
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"
    log = lab.log()
    # The state is noted first; the tone is over, the amplifier off and the
    # speaker muted before the microphone is switched; the second tone comes
    # before the chip and the controls are set back.
    assert log == lab.lines([ROUTE[0], *TONE, *ROUTE[1:], *TONE, *RESTORE])
    route = log.index("mixer Zia_Aud_St=12")
    assert log.index("played") < log.index("mixer TPA2028D1_Volume=0") < route
    assert log.index("mixer ZL0_Mute_Rout=on") < route
    assert lab.as_saved()
    assert not lab.state_saved() and not lab.tone_marked()
    assert lab.status() == {**IDLE, "result": "completed"}


def test_the_sound_follows_the_tone(lab: Lab) -> None:
    (lab.dir / "play-seconds").write_text("0.6\n")

    started = time.monotonic()
    capture = lab.capture(CUE)

    # The answer says that the microphone is on: it comes after the tone.
    assert capture.status == 200
    assert time.monotonic() - started >= 0.6
    log = lab.log()
    assert log.index("played") < log.index("mixer Zia_Aud_St=12")
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"


@pytest.mark.parametrize("end", ["closed", "stopped"])
def test_a_capture_that_its_client_or_a_stop_ends_gets_the_second_tone(lab: Lab, end: str) -> None:
    capture = lab.long_capture(CUE)

    if end == "closed":
        capture.close()
    else:
        lab.post(PATH + "/actions/stop")
        capture.rest()

    assert lab.result() == end
    assert lab.log() == lab.lines([ROUTE[0], *TONE, *ROUTE[1:], *TONE, *RESTORE])
    assert lab.as_saved()
    assert not lab.state_saved() and not lab.tone_marked()


@pytest.mark.parametrize("body", [None, "", "{}", '{"cue": false}', ' {"cue":false,"other":[1,{"cue":true}]} '])
def test_without_the_cue_nothing_is_played(lab: Lab, body: str | None) -> None:
    capture = lab.capture(body)

    assert capture.status == 200
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"
    assert lab.log() == lab.lines([*ROUTE, *RESTORE])


@pytest.mark.parametrize(("body", "error"), [
    ('{"cue": "true"}', "mic_invalid_request"), ('{"cue": 1}', "mic_invalid_request"),
    ('{"cue": null}', "mic_invalid_request"), ('{"cue": [true]}', "mic_invalid_request"),
    # Not a JSON object: refused as for every route.
    ("[true]", "invalid_json"), ("cue", "invalid_json"), ('{"cue": true', "invalid_json"),
    ('{"cue": true} x', "invalid_json"),
])
def test_a_body_that_is_not_understood_is_refused(lab: Lab, body: str, error: str) -> None:
    capture = lab.capture(body)

    assert (capture.status, capture.error()) == (400, error)
    assert lab.log() == []
    assert lab.status() == IDLE


@pytest.mark.parametrize("frame", [RING, CAMERA_VIEW], ids=["ring", "camera view"])
def test_no_tone_after_a_door_call(lab: Lab, frame: str) -> None:
    capture = lab.long_capture(CUE)
    # The device sets its own state for the call; its driver keeps it when the recorder goes.
    (lab.dir / "driver-keeps-state").touch()

    send_udp_event(lab.udp_port, frame)
    lab.wait_recorder_gone()
    capture.rest()
    lab.mixer("Zia_Aud_St", "7")

    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines([ROUTE[0], *TONE, *ROUTE[1:]])
    assert lab.mixer("Zia_Aud_St") == "7"
    assert not lab.state_saved() and not lab.tone_marked()


def test_no_tone_after_a_sound_state_of_the_device(lab: Lab) -> None:
    capture = lab.long_capture(CUE)
    (lab.dir / "driver-keeps-state").touch()

    lab.mixer("Zia_Aud_St", "3")
    lab.wait_recorder_gone()
    capture.rest()

    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines([ROUTE[0], *TONE, *ROUTE[1:]])
    assert lab.mixer("Zia_Aud_St") == "3"


def start_unanswered(lab: Lab) -> None:
    """Ask for a capture with the tones whose connection ends without an answer."""

    def ask() -> None:
        with contextlib.suppress(OSError, HTTPException):
            lab.capture(CUE)

    threading.Thread(target=ask, daemon=True).start()


def tone_cut_off(lab: Lab) -> None:
    """A capture whose first tone still plays when a view is set up."""

    (lab.dir / "play-seconds").write_text("30\n")
    start_unanswered(lab)
    lab.wait_player()
    send_udp_event(lab.udp_port, CAMERA_VIEW)
    deadline = time.monotonic() + 5
    while "RUNNING" in (lab.dir / "pcm-status").read_text():
        assert time.monotonic() < deadline, "the player still runs"
        time.sleep(0.01)


def test_a_tone_that_a_door_call_cuts_off_leaves_the_speaker_to_the_device(lab: Lab) -> None:
    tone_cut_off(lab)
    # The device's own state for the call: its speaker, its amplifier.
    lab.mixer("Zia_Aud_St", "7")

    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines([ROUTE[0], *TONE_ON])
    assert (lab.mixer("Zia_Aud_St"), lab.mixer("TPA2028D1_Volume")) == ("7", "14")
    assert not lab.state_saved() and not lab.tone_marked()


def test_a_tone_that_is_cut_off_without_a_call_does_not_leave_the_amplifier_on(lab: Lab) -> None:
    tone_cut_off(lab)

    # The station did not show the view: it is idle, and nothing but the
    # amplifier and the speaker of the tone are switched off.
    assert lab.result(YIELD_DELAY + 10) == "yielded"
    assert lab.log() == lab.lines([ROUTE[0], *TONE_ON, *TONE_OFF])
    assert not lab.state_saved() and not lab.tone_marked()


def test_a_device_that_takes_its_sound_path_during_the_tone_keeps_it(lab: Lab) -> None:
    (lab.dir / "mic-aplay").write_text(MIC_APLAY.replace("echo played", 'touch "$LAB/driver-keeps-state"\n'
                                                         'echo 7 > "$LAB/mixer/Zia_Aud_St"\necho played'))

    capture = lab.capture(CUE)

    assert (capture.status, capture.error()) == (409, "mic_device_busy")
    assert lab.result() == "device_busy"
    # The tone's own amplifier is off; the microphone is not switched and nothing set back.
    assert lab.log() == lab.lines([ROUTE[0], *TONE])
    assert lab.mixer("Zia_Aud_St") == "7"
    assert not lab.state_saved() and not lab.tone_marked()


def test_a_player_that_fails_does_not_keep_the_microphone_off(lab: Lab) -> None:
    (lab.dir / "play-exit").write_text("1\n")

    capture = lab.capture(CUE)

    assert capture.status == 200
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"
    assert lab.log() == lab.lines([ROUTE[0], *TONE, *ROUTE[1:], *TONE, *RESTORE])
    assert lab.as_saved()


def test_a_chip_that_fails_gets_no_tone_and_is_set_back(lab: Lab) -> None:
    (lab.dir / "chip-fails").touch()

    capture = lab.capture(CUE)

    assert (capture.status, capture.error()) == (500, "mic_sound_path_failed")
    (lab.dir / "chip-fails").unlink()
    assert lab.result() == "sound_path_failed"
    # No player ran, the amplifier was never on, and the end has no tone.
    log = lab.log()
    assert not any(line.startswith("aplay") for line in log)
    assert "mixer TPA2028D1_Volume=14" not in log
    assert log[-len(RESTORE):] == lab.lines(RESTORE)
    assert lab.as_saved()
    assert not lab.state_saved() and not lab.tone_marked()


def test_a_station_without_the_key_tone_offers_the_capture_without_it(lab: Lab) -> None:
    (lab.dir / "beep.wav").unlink()

    assert capabilities(lab)["mic_capture"] == {"supported": True, "cue": False}
    capture = lab.capture(CUE)
    assert (capture.status, capture.error()) == (409, "mic_cue_unsupported")
    assert lab.log() == []
    assert lab.capture().status == 200


def test_the_c100x_has_no_tone(c100x_lab: Lab) -> None:
    capture = c100x_lab.capture(CUE)

    assert (capture.status, capture.error()) == (409, "mic_unsupported")
    assert c100x_lab.log() == []


def test_firmware_3_0_plays_the_tones_on_the_shared_device(fw306_lab: Lab) -> None:
    lab = fw306_lab
    assert capabilities(lab)["mic_capture"] == {"supported": True, "cue": True}

    capture = lab.capture(CUE)

    assert capture.status == 200
    assert capture.rest() == PIECE * 3
    assert lab.result() == "completed"
    # Its driver keeps the tone's sound state as it keeps the one for
    # recording: the first becomes the one for recording, the others are
    # switched off before the chip is set back.
    off = "mixer Zia_Aud_St=0"
    assert lab.log() == lab.lines([ROUTE[0], *TONE, *ROUTE[1:], off, *TONE, off, *RESTORE])
    assert "aplay -q -D default -d 1 " + str(lab.dir / "beep.wav") in lab.log()
    assert lab.as_saved()
    assert not lab.state_saved() and not lab.tone_marked()


def test_an_agent_killed_during_the_tone_leaves_what_the_next_one_sets_back(fw306_lab: Lab) -> None:
    lab = fw306_lab
    (lab.dir / "play-seconds").write_text("30\n")
    start_unanswered(lab)
    lab.wait_player()
    assert lab.state_saved() and lab.tone_marked()

    assert lab.process is not None
    lab.process.kill()
    lab.process.wait(timeout=5)
    lab.restart()

    lab.wait_free()
    # The tone's sound state, which this driver keeps, is known as the
    # capture's own: it is switched off and everything set back, without a tone.
    assert lab.log() == lab.lines([ROUTE[0], *TONE_ON, "mixer Zia_Aud_St=0", *RESTORE])
    assert lab.as_saved()
    assert not lab.state_saved() and not lab.tone_marked()
    assert lab.status() == IDLE


def test_a_restarted_agent_sets_back_after_a_capture_with_the_tone(lab: Lab) -> None:
    lab.long_capture(CUE)
    assert lab.process is not None
    lab.process.kill()
    lab.process.wait(timeout=5)

    lab.restart()

    lab.wait_recorder_gone()
    lab.wait_free()
    assert lab.log() == lab.lines([ROUTE[0], *TONE, *ROUTE[1:], *RESTORE])
    assert lab.as_saved()
    assert not lab.state_saved() and not lab.tone_marked()

"""The station calls one of its internal intercom units, and ends its intercom call, on request.

Proven on a C300X 1.7.19 station at where 11 (2026-12-05): the frame
*8*1#6#2#11*18## on the OpenWebNet command port is acknowledged, goes to
the display's channel as the display's own, the station reports call state
5 and the unit at 18 rings. POST /api/v1/intercom/actions/call sends exactly
that frame, with the station's own where from conf.xml, for a unit the
station's archive lists as an internal intercom unit (class 10052), and only
while the station is idle. Also proven there: *8*3#6#2*411## the same way,
4 s into the call, ended it at once on both stations. POST
/api/v1/intercom/actions/hangup sends it while the agent follows a live
intercom call, and never for a door ring or a view.

The agent runs as on each station family, with the station's archive.xml
(units.xml) and conf.xml (station.xml) in its working directory and a fake
bus that records the frames it is sent.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from native_build import station_agent

from native_agent.test.smoke import (
    TOKEN,
    OpenWebNetServer,
    api_get,
    api_post,
    free_tcp_ports,
    free_udp_port,
    managed_tcp_server,
    send_udp_event,
    wait_for_health,
)

DEVICES = {
    "c300x-1.7.19": ("C300X", "1.7.19", ()),
    "c300x-2.0.2": ("C300X", "2.0.2", ()),
    "c300x-3.0.6": ("C300X", "3.0.6", ("libQt5Core.so.5",)),
    "c100x-1.5.8": ("C100X", "1.5.8", ("BtClass100",)),
}
CALL = "/api/v1/intercom/actions/call"
HANGUP = "/api/v1/intercom/actions/hangup"
STATE_QUERY = "*#8**35##"
# The station at where 11 (dev 1, address 1), its default outdoor unit 20.
CONF = ("<configuratore><setup><vdes><communication>{}<p_default><dev>2</dev><address>0</address></p_default>"
        "</communication></vdes></setup></configuratore>")
OWN = "<dev>1</dev><address>1</address>"
# Internal intercom units at 18 and 11 (the station itself), an external one
# at 13, the general call and an outdoor unit.
ARCHIVE = ('<archive><obj id="10052" cid="10052" dev="1"><ist where="8" descr="Kitchen"/><ist where="1" descr="Hall"/>'
           '</obj><obj id="10053" cid="10053" dev="1"><ist where="3" descr="Neighbour"/></obj>'
           '<obj id="10052" cid="10052" dev="" where="4" descr="Everyone"/>'
           '<obj id="10050" cid="10050" dev="2"><ist where="0"/></obj></archive>')


@pytest.fixture(scope="module", params=list(DEVICES), ids=list(DEVICES))
def binary(request: pytest.FixtureRequest) -> Path:
    model, firmware, markers = DEVICES[request.param]
    return station_agent(model, firmware, markers=markers,
                         defines=('C300X_ARCHIVE_XML_PATH="doors.xml"', 'C300X_CONF_XML_PATH="station.xml"'))


class Station:
    def __init__(self, bus: OpenWebNetServer, api_port: int, udp_port: int) -> None:
        self.bus = bus
        self.api_port = api_port
        self.udp_port = udp_port

    def frames(self, *frames: str, phase: str) -> dict:
        """Bus frames on the station's multicast; the agent's intercom call once it reached phase."""
        for frame in frames:
            send_udp_event(self.udp_port, frame)
        deadline = time.monotonic() + 5
        while (call := api_get(self.api_port, "/api/v1/calls")["intercom"]) is None or call["phase"] != phase:
            assert time.monotonic() < deadline, (frames, call)
            time.sleep(0.05)
        return call

    def hangup(self, status: int = 200) -> tuple[dict, list[str]]:
        before = len(self.bus.frames)
        body = api_post(self.api_port, HANGUP, {}, expected_status=status)
        return body, self.bus.frames[before:]

    def call(self, payload: dict, status: int = 200) -> tuple[dict, list[str]]:
        """The answer and the frames the bus got for one request."""
        before = len(self.bus.frames)
        body = api_post(self.api_port, CALL, payload, expected_status=status)
        return body, self.bus.frames[before:]


@pytest.fixture
def station(binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Station]:
    """The agent on a station whose conf.xml names its own where (or not)."""
    own = getattr(request, "param", OWN)
    (tmp_path / "doors.xml").write_text(ARCHIVE)
    (tmp_path / "station.xml").write_text(CONF.format(own))
    with managed_tcp_server(OpenWebNetServer()) as bus:
        bus.call_state = 0
        api, ui = free_tcp_ports(2)
        udp = free_udp_port()
        (tmp_path / "config.json").write_text(json.dumps({
            "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
            "api": {"token": TOKEN},
            "openwebnet": {"host": "127.0.0.1", "port": bus.server_address[1]},
            "maintenance": {"enabled": False}, "activations": {"enabled": False},
            "events": {"udp": {"enabled": True, "group": "239.255.76.67", "port": udp}}, "answeringMachine": {"messages": {"enabled": False}},
            "memos": {"enabled": False}, "systemMetrics": {"enabled": False}, "video": {"enabled": False},
            "displayBridge": {"enabled": False}, "mqtt": {"enabled": False}, "mdns": {"enabled": False},
        }))
        with (tmp_path / "agent.log").open("w") as log:
            process = subprocess.Popen([str(binary), "--config", str(tmp_path / "config.json")],
                                       stdout=log, stderr=log, cwd=tmp_path)
            try:
                wait_for_health(api)
                yield Station(bus, api, udp)
            finally:
                process.terminate()
                process.wait(timeout=10)


def test_the_station_calls_an_internal_unit_as_its_display_does(station: Station) -> None:
    assert api_get(station.api_port, "/api/v1/capabilities")["capabilities"]["intercom_calls"] == {
        "supported": True, "call": True, "hangup": True}
    body, sent = station.call({"peer": "18"})
    assert body == {"ok": True, "kind": "internal", "peer": "18"}
    assert sent == [STATE_QUERY, "*8*1#6#2#11*18##"]
    # A second press before the station reports its call does not call again.
    body, sent = station.call({"peer": "18"}, 409)
    assert (body, sent) == ({"ok": False, "error": "station_busy"}, [])


@pytest.mark.parametrize("code", [1, 2, 3, 5, 6, 12])
def test_no_call_while_the_station_is_not_idle(station: Station, code: int) -> None:
    station.bus.call_state = code
    body, sent = station.call({"peer": "18"}, 409)
    assert (body, sent) == ({"ok": False, "error": "station_busy"}, [STATE_QUERY])


def test_only_the_stations_internal_units(station: Station) -> None:
    # 19: none; 13: an external unit; 11: the station itself; 14: no unit (the general call is at 4).
    for peer in ("19", "13", "11", "14"):
        body, sent = station.call({"peer": peer}, 404)
        assert (body, sent) == ({"ok": False, "error": "unknown_peer"}, []), peer


def test_a_peer_must_be_an_indoor_where(station: Station) -> None:
    for payload in ({}, {"peer": ""}, {"peer": "8"}, {"peer": "4"}, {"peer": "20"}, {"peer": "1#8"},
                    {"peer": "18*"}, {"peer": "1234"}, {"peer": 18}, {"peer": None}, {"peer": "18##*8*19*20"}):
        body, sent = station.call(payload, 400)
        assert (body, sent) == ({"ok": False, "error": "invalid_peer"}, []), payload


@pytest.mark.parametrize("station", ["", "<dev>1</dev>"], indirect=True, ids=["none", "dev-only"])
def test_no_call_without_the_stations_own_where(station: Station) -> None:
    body, sent = station.call({"peer": "18"}, 503)
    assert (body, sent) == ({"ok": False, "error": "own_where_unknown"}, [])


def test_no_call_without_the_stations_call_state(station: Station) -> None:
    station.bus.call_state = None
    body, sent = station.call({"peer": "18"}, 503)
    assert (body, sent) == ({"ok": False, "error": "station_state_unknown"}, [STATE_QUERY])


def test_a_refused_command_is_reported(station: Station) -> None:
    station.bus.refused.add("*8*1#6#2#11*18##")
    body, sent = station.call({"peer": "18"}, 502)
    assert (body, sent) == ({"ok": False, "error": "command_refused"}, [STATE_QUERY, "*8*1#6#2#11*18##"])


def test_no_hangup_without_a_live_intercom_call(station: Station) -> None:
    assert station.hangup(409) == ({"ok": False, "error": "no_intercom_call"}, [])
    station.frames("*8*1#6#2#125*11##", phase="ringing")
    station.frames("*8*3#6#2*411##", phase="ended")
    assert station.hangup(409) == ({"ok": False, "error": "no_intercom_call"}, [])


@pytest.mark.parametrize(("start", "kind", "frame"), [
    ("*8*1#6#2#125*11##", "internal", "*8*3#6#2*411##"),
    ("*8*1#6#2#125*4##", "general", "*8*3#6#2*411##"),
    ("*8*1#7#2#125*11##", "external", "*8*3#7#2*411##"),
    ("*8*1#14#2#125*4##", "pager", "*8*3#14#2*411##"),
    # The station placed a call without the display's frame: state 5 alone.
    ("*#8**35*5*0*0##", None, "*8*3#6#2*411##"),
], ids=["internal", "general", "external", "pager", "state-5"])
def test_the_station_ends_its_ringing_intercom_call(station: Station, start: str, kind: str | None,
                                                    frame: str) -> None:
    assert station.frames(start, phase="ringing")["kind"] == kind
    assert station.hangup() == ({"ok": True, "kind": kind}, [frame])


def test_the_station_ends_its_intercom_conversation(station: Station) -> None:
    station.frames("*8*1#6#2#125*11##", "*8*9#6#2*18##", phase="ringing")
    station.frames("*#8**35*6*0*0##", phase="answered")
    assert station.hangup() == ({"ok": True, "kind": "internal"}, ["*8*3#6#2*411##"])
    # The call ended as the station reports it, not by the request.
    assert station.frames("*8*3#6#2*411##", phase="ended")["reason"] == "end_frame"


def test_a_door_ring_is_never_hung_up(station: Station) -> None:
    station.frames("*8*1#1#4#21*11##", "*8*1#6#2#125*11##", phase="ringing")
    assert api_get(station.api_port, "/api/v1/calls")["calls"]
    assert station.hangup(409) == ({"ok": False, "error": "station_busy"}, [])


def test_a_refused_hangup_is_reported(station: Station) -> None:
    station.bus.refused.add("*8*3#6#2*411##")
    station.frames("*8*1#6#2#125*11##", phase="ringing")
    assert station.hangup(502) == ({"ok": False, "error": "command_refused"}, ["*8*3#6#2*411##"])


@pytest.mark.parametrize("station", [""], indirect=True, ids=["none"])
def test_no_hangup_without_the_stations_own_where(station: Station) -> None:
    station.frames("*8*1#6#2#125*11##", phase="ringing")
    assert station.hangup(503) == ({"ok": False, "error": "own_where_unknown"}, [])

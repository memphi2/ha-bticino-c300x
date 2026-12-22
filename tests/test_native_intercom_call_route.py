"""The station calls one of its internal intercom units, and ends its intercom call, on request.

Proven on a C300X 1.7.19 station at where 11 (2026-12-05): the frame
*8*1#6#2#11*18## on the OpenWebNet command port is acknowledged, goes to
the display's channel as the display's own, the station reports call state
5 and the unit at 18 rings. POST /api/v1/intercom/actions/call sends exactly
that frame, with the station's own where from conf.xml, for a unit the
station's archive lists as an internal intercom unit (class 10052), and only
while the station is idle. For an external intercom unit (class 10053) it
sends kind 7 with the unit's where as the archive names it (1N#2 on the
public riser, or 1N), the frame the display sends (firmware 1.7.19 = 2.0.2);
without an apartment interface that takes it the station places that call
as an internal one. Also proven there: *8*3#6#2*411## the same way,
4 s into the call, ended it at once on both stations. POST
/api/v1/intercom/actions/hangup sends it while the agent follows a live
intercom call, and never for a door ring or a view.

The agent runs as on each station family, with the station's archive.xml
(units.xml) and conf.xml (station.xml) in its working directory and a fake
bus that records the frames it is sent.
"""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest
from native_build import station_agent

from native_agent.test import smoke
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
# Internal intercom units at 18, 11 (a second station at the station's own
# address, both ringing for the door) and 16; external ones
# at 18#2 (created on the display: on the public riser), 13 (written without
# the level) and 16, the same where as an internal one; the general call and
# an outdoor unit.
ARCHIVE = ('<archive><obj id="10052" cid="10052" dev="1"><ist where="8" descr="Kitchen"/><ist where="1" descr="Hall"/>'
           '<ist where="6" descr="Attic"/></obj>'
           '<obj id="10053" cid="10053" descr="External intercom" where="0" dev="1"><ist where="8#2" descr="Across"/>'
           '<ist where="3" descr="Neighbour"/><ist where="6" descr="Twin"/></obj>'
           '<obj id="10052" cid="10052" dev="" where="4" descr="Everyone"/>'
           '<obj id="10050" cid="10050" dev="2"><ist where="0"/></obj></archive>')
# The same with the display's general call item and a pager.
ARCHIVE_EVERY_UNIT = ARCHIVE.replace(
    '<obj id="10052" cid="10052" dev="" where="4" descr="Everyone"/>',
    '<obj id="10052" cid="10052" dev="" where="4"><ist descr="Everyone"/></obj>'
    '<obj id="10059" cid="10059"><ist descr="Pager"/></obj>')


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

    def display(self, frame: str) -> None:
        """A frame on the display's channel (aswm), as the station echoes a call it was sent."""
        payload = b"\0" * 8 + b"aswm\0" + b"\0" * 12 + frame.encode() + b"\0"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(payload, ("127.0.0.1", self.udp_port))

    def hangup(self, status: int = 200) -> tuple[dict, list[str]]:
        before = len(self.bus.frames)
        body = api_post(self.api_port, HANGUP, {}, expected_status=status)
        return body, self.bus.frames[before:]

    def call(self, payload: dict, status: int = 200) -> tuple[dict, list[str]]:
        """The answer and the frames the bus got for one request."""
        before = len(self.bus.frames)
        body = api_post(self.api_port, CALL, payload, expected_status=status)
        return body, self.bus.frames[before:]


@contextmanager
def running_station(binary: Path, tmp_path: Path, param: str = OWN) -> Iterator[Station]:
    own, archive = (OWN, param) if param.startswith("<archive>") else (param, ARCHIVE)
    (tmp_path / "doors.xml").write_text(archive)
    (tmp_path / "station.xml").write_text(CONF.format(own))
    with managed_tcp_server(OpenWebNetServer()) as bus:
        bus.call_state = 0
        api, ui = free_tcp_ports(2)
        udp = free_udp_port()
        bus.monitor_port = udp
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
                # The agent asks for the call state after its start and takes
                # the answer from the monitor before the test sends anything.
                assert bus.state_session_ended.wait(5)
                deadline = time.monotonic() + 5
                while api_get(api, "/api/v1/calls")["station_state"] is None:
                    assert time.monotonic() < deadline
                    time.sleep(0.02)
                yield Station(bus, api, udp)
            finally:
                process.terminate()
                process.wait(timeout=10)


@pytest.fixture
def station(binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Station]:
    """The agent on a station whose conf.xml names its own where (or not), or with another archive."""
    with running_station(binary, tmp_path, getattr(request, "param", OWN)) as current:
        yield current


@pytest.mark.parametrize(("peer", "kind", "frame"), [
    ("18", "internal", "*8*1#6#2#11*18##"),
    # An external unit: kind 7 and its where exactly as the archive names it.
    ("18#2", "external", "*8*1#7#2#11*18#2##"),
    ("13", "external", "*8*1#7#2#11*13##"),
], ids=["internal", "external", "external-without-level"])
def test_the_station_calls_a_unit_as_its_display_does(station: Station, peer: str, kind: str, frame: str) -> None:
    assert api_get(station.api_port, "/api/v1/capabilities")["capabilities"]["intercom_calls"] == {
        "supported": True, "call": True, "call_external": True, "call_general": True, "call_pager": True,
        "call_peer_kind": True, "hangup": True, "hangup_instance": True}
    body, sent = station.call({"peer": peer})
    assert body == {"ok": True, "kind": kind, "peer": peer}
    assert sent == [STATE_QUERY, frame]
    # A second press before the station reports its call does not call again.
    body, sent = station.call({"peer": peer}, 409)
    assert (body, sent) == ({"ok": False, "error": "station_busy"}, [])


@pytest.mark.parametrize("station", [ARCHIVE_EVERY_UNIT], indirect=True, ids=["general-and-pager"])
@pytest.mark.parametrize(("kind", "frame"), [
    # The display's general call: every internal unit, target 4.
    ("general", "*8*1#6#2#11*4##"),
    # VideoDoorEntryDevice::pagerCall: *8*%1#%2#%3#%4*4## with kind 14.
    ("pager", "*8*1#14#2#11*4##"),
])
def test_the_station_calls_every_unit_as_its_display_does(station: Station, kind: str, frame: str) -> None:
    body, sent = station.call({"kind": kind})
    assert body == {"ok": True, "kind": kind, "peer": None}
    assert sent == [STATE_QUERY, frame]
    body, sent = station.call({"kind": kind}, 409)
    assert (body, sent) == ({"ok": False, "error": "station_busy"}, [])
    # The station's echo starts the call; the hang-up ends it with its kind.
    station.display(frame)
    assert station.frames("*#8**35*5*0*0##", phase="ringing")["kind"] == kind
    assert station.hangup() == ({"ok": True, "kind": kind}, [f"*8*3#{14 if kind == 'pager' else 6}#2*411##"])


def test_no_general_call_or_pager_the_station_does_not_offer(station: Station) -> None:
    # The archive has no general call item (its obj has no ist) and no pager.
    for kind in ("general", "pager"):
        body, sent = station.call({"kind": kind}, 404)
        assert (body, sent) == ({"ok": False, "error": "not_configured"}, []), kind


def test_a_kind_must_be_general_or_pager_alone(station: Station) -> None:
    for payload in ({"kind": "internal"}, {"kind": "external"}, {"kind": ""}, {"kind": 6}, {"kind": None},
                    {"kind": "general", "peer": "18"}, {"kind": "pager", "peer": ""}, {"kind": "General"},
                    {"kind": "general", "address": "18"}, {"kind": "external", "peer": "18", "address": "18"},
                    {"peer": "18", "address": "18"}, {"address": "18"}):
        body, sent = station.call(payload, 400)
        assert (body, sent) == ({"ok": False, "error": "invalid_kind"}, []), payload


def test_an_internal_and_an_external_unit_at_one_where_are_not_guessed(station: Station) -> None:
    body, sent = station.call({"peer": "16"}, 409)
    assert (body, sent) == ({"ok": False, "error": "ambiguous_peer"}, [])


@pytest.mark.parametrize(("kind", "address", "wire_kind"), [("internal", "18", 6), ("external", "18#2", 7)])
def test_typed_peer_requires_both_exact_address_and_kind(station: Station, kind: str, address: str,
                                                        wire_kind: int) -> None:
    other_kind = "external" if kind == "internal" else "internal"
    assert station.call({"kind": other_kind, "address": address}, 409) == (
        {"ok": False, "error": "peer_kind_mismatch"}, [])
    assert station.call({"kind": kind, "address": "16"}, 409) == ({"ok": False, "error": "ambiguous_peer"}, [])
    assert station.call({"kind": kind, "address": address}) == (
        {"ok": True, "kind": kind, "peer": address}, [STATE_QUERY, f"*8*1#{wire_kind}#2#11*{address}##"])


def test_catalog_kind_rechecked_after_idle_query(station: Station, tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    reply = smoke.reply_for_openwebnet_frame

    def replace_before_reply(bus: OpenWebNetServer, frame: str) -> str:
        if frame == STATE_QUERY:
            (tmp_path / "doors.xml").write_text('<archive><obj id="10053" dev="1"><ist where="8"/></obj></archive>')
        return reply(bus, frame)

    monkeypatch.setattr(smoke, "reply_for_openwebnet_frame", replace_before_reply)
    assert station.call({"kind": "internal", "address": "18"}, 409) == (
        {"ok": False, "error": "peer_kind_mismatch"}, [STATE_QUERY])


_AT_ROW_LIMIT = ('<archive><obj id="2003">' + '<ist where="2"/>' * 127 + '</obj>'
                 '<obj id="10052" dev="1"><ist where="8"/></obj>')


@pytest.mark.parametrize(("extra", "partial", "truncated"), [
    ('<obj id="10053" dev="1"><ist where="8"/></obj>', True, True),
    ('<obj id="99999"><ist where="8"/></obj>', True, False),
], ids=["opposite-kind-at-129", "unclassified-after-128"])
def test_incomplete_inventory_never_authorizes_a_peer_call(station: Station, tmp_path: Path,
                                                           extra: str, partial: bool, truncated: bool) -> None:
    archive = tmp_path / "doors.xml"
    archive.write_text(_AT_ROW_LIMIT + extra + "</archive>")
    report = api_get(station.api_port, "/api/v1/station/inventory")
    assert len(report["items"]) == 128 and report["items"][-1]["address"] == "18"
    assert (report["partial"], report["truncated"]) == (partial, truncated)
    for body in ({"peer": "18"}, {"kind": "internal", "address": "18"}):
        assert station.call(body, 409) == ({"ok": False, "error": "peer_inventory_incomplete"}, [])
    # Exactly 128 complete instances is not an overflow. No restart is required.
    archive.write_text(_AT_ROW_LIMIT + "</archive>")
    assert station.call({"kind": "internal", "address": "18"}) == (
        {"ok": True, "kind": "internal", "peer": "18"}, [STATE_QUERY, "*8*1#6#2#11*18##"])


def test_unresolved_peer_address_cannot_prove_uniqueness(station: Station, tmp_path: Path) -> None:
    (tmp_path / "doors.xml").write_text('<archive><obj id="10052" dev="1"><ist where="8"/></obj>'
                                        '<obj id="10053" dev="1"><ist where="?"/></obj></archive>')
    assert station.call({"peer": "18"}, 409) == ({"ok": False, "error": "peer_inventory_incomplete"}, [])


def test_an_external_call_the_station_placed_as_internal_ends_as_the_display_ends_it(station: Station) -> None:
    body, sent = station.call({"peer": "18#2"})
    assert sent == [STATE_QUERY, "*8*1#7#2#11*18#2##"]
    station.display("*8*1#7#2#11*18#2##")
    call = station.frames("*#8**35*5*0*0##", phase="ringing")
    assert (call["kind"], call["requested_kind"], call["peer"]) == ("external", None, "18#2")
    # No apartment interface took it: the answer says kind 6.
    call = station.frames("*8*2#6#2*18##", phase="answered")
    assert (call["kind"], call["requested_kind"], call["peer"]) == ("internal", "external", "18#2")
    # The hang-up sends the kind the call started with, as the station's display does.
    assert station.hangup() == ({"ok": True, "kind": "external"}, ["*8*3#7#2*411##"])


@pytest.mark.parametrize("code", [1, 2, 3, 5, 6, 12])
def test_no_call_while_the_station_is_not_idle(station: Station, code: int) -> None:
    station.bus.call_state = code
    body, sent = station.call({"peer": "18"}, 409)
    assert (body, sent) == ({"ok": False, "error": "station_busy"}, [STATE_QUERY])


def test_only_the_stations_intercom_units(station: Station) -> None:
    # 19: none; 14: no unit (the general call is at 4); 13#2 and 16#2: the
    # archive names those units without the level, 11#2 none.
    for peer in ("19", "14", "13#2", "16#2", "11#2"):
        body, sent = station.call({"peer": peer}, 404)
        assert (body, sent) == ({"ok": False, "error": "unknown_peer"}, []), peer


# Proven on two C300X 1.7.19 stations at where 11 (2026-12-06): each one's
# archive lists the other as an internal intercom unit at its own address,
# and its display calls it with *8*1#6#2#11*11##.
@pytest.mark.parametrize("payload", [{"kind": "internal", "address": "11"}, {"peer": "11"}],
                         ids=["typed", "untyped"])
def test_the_station_calls_a_unit_at_its_own_address_its_archive_lists(station: Station, payload: dict) -> None:
    assert station.call(payload) == ({"ok": True, "kind": "internal", "peer": "11"}, [STATE_QUERY, "*8*1#6#2#11*11##"])


def test_a_call_to_the_station_at_its_own_address_is_followed_and_hung_up(station: Station) -> None:
    """The recorded caller side: the start on aswm only (twice), state 5, the
    other station's answer naming the own where, the hang-up."""
    start = "*8*1#6#2#11*11##"
    assert station.call({"kind": "internal", "address": "11"})[1] == [STATE_QUERY, start]
    station.display(start)
    station.display(start)
    call = station.frames("*#8**35*5*0*0##", phase="ringing")
    assert (call["direction"], call["kind"], call["peer"]) == ("outgoing", "internal", "11")
    station.display("*8*2#6#2*11##")
    call = station.frames("*#8**35*6*0*0##", "*8*2#6#2*11##", phase="answered")
    assert (call["direction"], call["peer"], call["answered"]) == ("outgoing", "11", True)
    assert station.hangup() == ({"ok": True, "kind": "internal"}, ["*8*3#6#2*411##"])
    call = station.frames("*8*3#6#2*411##", "*#8**35*0*0*0##", phase="ended")
    assert (call["direction"], call["peer"], call["answered"], call["reason"]) == ("outgoing", "11", True, "end_frame")


@pytest.mark.parametrize("answered", [False, True], ids=["ringing", "conversation"])
def test_a_call_from_the_station_at_the_own_address_is_followed_and_hung_up(station: Station, answered: bool) -> None:
    """The recorded called side: the start on aswm, state 1, the start on OPEN,
    the caller, then a hang-up while it rings or in conversation."""
    start = "*8*1#6#2#11*11##"
    station.display(start)
    station.frames("*#8**35*1*0*0##", start, phase="ringing")
    station.frames("*#8**35*2*0*1##", "*8*9#6#2*11##", phase="ringing")
    deadline = time.monotonic() + 5
    while (call := api_get(station.api_port, "/api/v1/calls")["intercom"])["peer"] is None:
        assert time.monotonic() < deadline, call
        time.sleep(0.05)
    assert (call["direction"], call["kind"], call["peer"]) == ("incoming", "internal", "11")
    if answered:
        assert station.frames("*#8**35*6*0*1##", "*8*2#6#2*11##", phase="answered")["direction"] == "incoming"
    assert station.hangup() == ({"ok": True, "kind": "internal"}, ["*8*3#6#2*411##"])
    call = station.frames("*#8**35*0*0*1##", phase="ended")
    assert (call["direction"], call["peer"], call["answered"]) == ("incoming", "11", answered)


@pytest.mark.parametrize("station", [ARCHIVE.replace('<ist where="1" descr="Hall"/>', "")], indirect=True,
                         ids=["no-unit-at-own-address"])
def test_no_call_to_its_own_address_without_a_unit_there(station: Station) -> None:
    for payload in ({"kind": "internal", "address": "11"}, {"kind": "external", "address": "11"}, {"peer": "11"}):
        assert station.call(payload, 404) == ({"ok": False, "error": "unknown_peer"}, []), payload


def test_a_peer_must_be_an_indoor_where(station: Station) -> None:
    for payload in ({}, {"peer": ""}, {"peer": "8"}, {"peer": "4"}, {"peer": "20"}, {"peer": "1#8"},
                    {"peer": "18*"}, {"peer": "1234"}, {"peer": 18}, {"peer": None}, {"peer": "18##*8*19*20"},
                    {"peer": "18#"}, {"peer": "18#3"}, {"peer": "18#2#2"}, {"peer": "#2"}, {"peer": "1#2"},
                    {"peer": "18#2*"}, {"peer": "199#2#"}):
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
    ("*8*1#14#2#21*4##", "pager", "*8*3#14#2*411##"),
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


def test_call_bound_hangup_only_ends_its_displayed_instance(station: Station) -> None:
    start, peer, end = "*8*1#6#2#125*11##", "*8*9#6#2*18##", "*8*3#6#2*411##"
    first = station.frames(start, peer, phase="ringing")["intercom_call_id"]
    assert station.frames(end, phase="ended")["intercom_call_id"] == first
    current = station.frames(start, peer, phase="ringing")["intercom_call_id"]
    boot = api_get(station.api_port, "/api/v1/calls")["boot_id"]
    assert (first, current) == (f"{boot}-1", f"{boot}-2")
    mark = len(station.bus.frames)
    for rejected in (first, ("0" if boot[0] != "0" else "1") + current[1:]):
        assert api_post(station.api_port, f"/api/v1/intercom/calls/{rejected}/actions/hangup", {},
                        expected_status=409)["error"] == "call_not_current"
    assert station.bus.frames[mark:] == []
    assert api_post(station.api_port, f"/api/v1/intercom/calls/{current}/actions/hangup", {})["ok"]
    assert station.bus.frames[mark:] == [end]


def test_agent_restart_reusing_intercom_sequence_one_does_not_inherit_hangup(binary: Path, tmp_path: Path) -> None:
    start = "*8*1#6#2#125*11##", "*8*9#6#2*18##"
    with running_station(binary, tmp_path) as station:
        before = station.frames(*start, phase="ringing")
    with running_station(binary, tmp_path) as station:
        after = station.frames(*start, phase="ringing")
        assert before["call_seq"] == after["call_seq"] == 1
        assert before["intercom_call_id"] != after["intercom_call_id"]
        mark = len(station.bus.frames)
        path = f"/api/v1/intercom/calls/{before['intercom_call_id']}/actions/hangup"
        assert api_post(station.api_port, path, {}, expected_status=409)["error"] == "call_not_current"
        assert station.bus.frames[mark:] == []


@pytest.mark.parametrize("replacement", ["same_peer", "ended", "door"])
def test_replacement_during_bus_handshake_gets_no_end_frame(
    station: Station, monkeypatch: pytest.MonkeyPatch, replacement: str,
) -> None:
    start, peer, end = "*8*1#6#2#125*11##", "*8*9#6#2*18##", "*8*3#6#2*411##"
    shown = station.frames(start, peer, phase="ringing")["intercom_call_id"]
    pending, proceed = threading.Event(), threading.Event()
    read_frame = smoke.read_frame

    def held_handshake(sock: socket.socket) -> str:
        frame = read_frame(sock)
        if frame == "*99*0##":
            pending.set()
            assert proceed.wait(5)
        return frame

    monkeypatch.setattr(smoke, "read_frame", held_handshake)
    mark = len(station.bus.frames)
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(api_post, station.api_port, f"/api/v1/intercom/calls/{shown}/actions/hangup",
                               {}, expected_status=409)
        try:
            assert pending.wait(3)
            if replacement == "door":
                send_udp_event(station.udp_port, "*8*1#1#4#21*11##")
                until = time.monotonic() + 2
                while not api_get(station.api_port, "/api/v1/calls")["current_call_id"]:
                    assert time.monotonic() < until
            else:
                station.frames(end, phase="ended")
                if replacement == "same_peer":
                    assert station.frames(start, peer, phase="ringing")["intercom_call_id"] != shown
        finally:
            proceed.set()
        assert response.result()["error"] == "call_not_current"
    assert station.bus.frames[mark:] == []


@pytest.mark.parametrize("station", [""], indirect=True, ids=["none"])
def test_no_hangup_without_the_stations_own_where(station: Station) -> None:
    # A legitimate collective start is still observable without the local where.
    station.frames("*8*1#6#2#125*4##", phase="ringing")
    assert station.hangup(503) == ({"ok": False, "error": "own_where_unknown"}, [])

"""Intercom grants at the command write, using an authenticated agent and a loopback bus."""

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from native_build import station_agent
from test_native_intercom_call_route import CALL, HANGUP, STATE_QUERY, running_station

from native_agent.test import smoke

HANDSHAKE = "*99*0##"
INCOMING = "*8*1#6#2#125*11##"
END = "*8*3#6#2*411##"
DIAL = "*8*1#6#2#11*18##"


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def binary(request):
    return station_agent("C300X", "1.7.19", sanitize=request.param,
                         defines=('C300X_ARCHIVE_XML_PATH="doors.xml"', 'C300X_CONF_XML_PATH="station.xml"'))


@pytest.fixture
def station(binary, tmp_path):
    with running_station(binary, tmp_path) as station:
        # A concurrent status read must not need the bus held by the action.
        smoke.api_get(station.api_port, "/api/v1/calls")
        yield station


@contextmanager
def held_post(station, monkeypatch, path, payload, frame, status, *, occurrence=1):
    """Pause just before the fake bus acknowledges the selected frame."""
    seen, release = threading.Event(), threading.Event()
    read = smoke.read_frame

    def held_read(sock: socket.socket) -> str:
        nonlocal occurrence
        result = read(sock)
        if result == frame:
            occurrence -= 1
            if occurrence == 0:
                seen.set()
                assert release.wait(5)
        return result

    monkeypatch.setattr(smoke, "read_frame", held_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(smoke.api_post, station.api_port, path, payload, expected_status=status)
        try:
            assert seen.wait(3)
            yield result
        finally:
            release.set()


@pytest.mark.parametrize("after_write", [False, True], ids=["before-write", "after-write"])
def test_manual_hangup_binds_the_admitted_instance(station, monkeypatch, after_write):
    first = station.frames(INCOMING, phase="ringing")["intercom_call_id"]
    mark = len(station.bus.frames)
    with held_post(station, monkeypatch, HANGUP, {}, END if after_write else HANDSHAKE,
                   200 if after_write else 409) as response:
        station.frames(END, phase="ended")
        assert station.frames(INCOMING, phase="ringing")["intercom_call_id"] != first
    assert station.bus.frames[mark:] == ([END] if after_write else [])
    assert response.result() == ({"ok": True, "kind": "internal"} if after_write
                                 else {"ok": False, "error": "call_not_current"})


def wait_calls(station, predicate):
    until = time.monotonic() + 2
    while not predicate(report := smoke.api_get(station.api_port, "/api/v1/calls")):
        assert time.monotonic() < until, report
        time.sleep(0.01)


def report_busy(station, activity):
    if activity == "intercom":
        station.display("*8*1#6#2#11*19##")
        wait_calls(station, lambda r: r["intercom"] and r["intercom"]["phase"] == "ringing")
    elif activity == "station_state":
        smoke.send_udp_event(station.udp_port, "*#8**35*3*0*0##")
        wait_calls(station, lambda r: r["station_state"]["code"] == 3)
    else:
        ring = activity == "door"
        smoke.send_udp_event(station.udp_port, "*8*1#1#4#20*11##" if ring else "*8*1#5#4#20*11##")
        wait_calls(station, lambda r: any(c["state"] == ("ringing" if ring else "viewing") for c in r["calls"]))


@pytest.mark.parametrize("activity", ["door", "intercom", "view", "station_state"])
def test_busy_during_dial_handshake_sends_no_call(station, monkeypatch, activity):
    mark = len(station.bus.frames)
    with held_post(station, monkeypatch, CALL, {"peer": "18"}, HANDSHAKE, 409, occurrence=2) as response:
        assert station.bus.frames[mark:] == [STATE_QUERY]
        report_busy(station, activity)
    assert station.bus.frames[mark:] == [STATE_QUERY]
    assert response.result() == {"ok": False, "error": "station_busy"}


@pytest.mark.parametrize("stage", ["idle-query", "dial-handshake"])
def test_return_to_idle_needs_a_fresh_request(station, monkeypatch, stage):
    mark = len(station.bus.frames)
    query = stage == "idle-query"
    with held_post(station, monkeypatch, CALL, {"peer": "18"}, STATE_QUERY if query else HANDSHAKE,
                   409, occurrence=1 if query else 2) as response:
        report_busy(station, "station_state")
        smoke.send_udp_event(station.udp_port, "*#8**35*0*0*0##")
        wait_calls(station, lambda r: r["station_state"]["code"] == 0)
    assert station.bus.frames[mark:] == [STATE_QUERY]
    assert response.result() == {"ok": False, "error": "station_busy"}
    assert station.call({"peer": "18"}) == ({"ok": True, "kind": "internal", "peer": "18"}, [STATE_QUERY, DIAL])


@pytest.mark.parametrize("ack", [True, False], ids=["ack", "nack"])
def test_busy_after_dial_write_returns_its_original_result(station, monkeypatch, ack):
    if not ack:
        station.bus.refused.add(DIAL)
    mark = len(station.bus.frames)
    with held_post(station, monkeypatch, CALL, {"peer": "18"}, DIAL, 200 if ack else 502) as response:
        report_busy(station, "door")
    assert station.bus.frames[mark:] == [STATE_QUERY, DIAL]
    assert response.result() == ({"ok": True, "kind": "internal", "peer": "18"} if ack
                                 else {"ok": False, "error": "command_refused"})

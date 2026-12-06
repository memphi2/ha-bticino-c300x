"""Intercom grants at the command write, using an authenticated agent and a loopback bus."""

import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from native_build import station_agent
from test_native_intercom_call_route import HANGUP, running_station

from native_agent.test import smoke

HANDSHAKE = "*99*0##"
INCOMING = "*8*1#6#2#125*11##"
END = "*8*3#6#2*411##"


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

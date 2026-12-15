"""Each outdoor unit's door opens at the unit's own address.

Field defect (C300X 1.7.19, one outdoor unit at 21): opening the door from
Home Assistant sent *8*19*20## and *8*20*20##, the station's key LED lit and
the door stayed shut. The default unit's lock was a configured address that
nothing ever set, so always 20; the station-level lock route used it too. On
the station *8*19*21## then *8*20*21## opens that door.

The agent runs as on each station family, with the station's archive.xml
(doors.xml) and conf.xml (station.xml) in its working directory and a fake
bus that records the frames it is sent.
"""

from __future__ import annotations

import json
import subprocess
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
    managed_tcp_server,
    wait_for_health,
)

DEVICES = {
    "c300x-1.7.19": ("C300X", "1.7.19", ()),
    "c300x-2.0.2": ("C300X", "2.0.2", ()),
    "c300x-3.0.6": ("C300X", "3.0.6", ("libQt5Core.so.5",)),
    "c100x-1.5.8": ("C100X", "1.5.8", ("BtClass100",)),
}
STATION_LOCK = "/api/v1/locks/default/actions/unlock"
# conf.xml's default unit: 20 plus its address.
CONF = ("<configuratore><setup><vdes><communication><p_default><dev>2</dev><address>{}</address></p_default>"
        "</communication></vdes></setup></configuratore>")
ARCHIVE = '<archive><obj id="10050" cid="10050" dev="2">{}</obj></archive>'


@pytest.fixture(scope="module", params=list(DEVICES), ids=list(DEVICES))
def binary(request: pytest.FixtureRequest) -> Path:
    model, firmware, markers = DEVICES[request.param]
    return station_agent(model, firmware, markers=markers,
                         defines=('C300X_ARCHIVE_XML_PATH="doors.xml"', 'C300X_CONF_XML_PATH="station.xml"'))


class Station:
    def __init__(self, bus: OpenWebNetServer, api_port: int) -> None:
        self.bus = bus
        self.api_port = api_port

    def unlock(self, path: str) -> tuple[dict, list[str]]:
        """The answer and the lock frames the bus got for one unlock."""
        before = len(self.bus.frames)
        body = api_post(self.api_port, path, {})
        return body, [frame for frame in self.bus.frames[before:] if frame.startswith(("*8*19*", "*8*20*"))]


@pytest.fixture
def station(binary: Path, tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Station]:
    """The agent on a station with these outdoor units (offsets from 20) and this default unit."""
    units, default = request.param
    if units is not None:
        (tmp_path / "doors.xml").write_text(ARCHIVE.format("".join(f'<ist where="{unit}"/>' for unit in units)))
        (tmp_path / "station.xml").write_text(CONF.format(default))
    with managed_tcp_server(OpenWebNetServer()) as bus:
        api, ui = free_tcp_ports(2)
        (tmp_path / "config.json").write_text(json.dumps({
            "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
            "api": {"token": TOKEN},
            "openwebnet": {"host": "127.0.0.1", "port": bus.server_address[1]},
            "locks": {"releaseDelayMs": 1},
            "maintenance": {"enabled": False}, "activations": {"enabled": False},
            "events": {"udp": {"enabled": False}}, "answeringMachine": {"messages": {"enabled": False}},
            "memos": {"enabled": False}, "systemMetrics": {"enabled": False}, "video": {"enabled": False},
            "displayBridge": {"enabled": False}, "mqtt": {"enabled": False}, "mdns": {"enabled": False},
        }))
        with (tmp_path / "agent.log").open("w") as log:
            process = subprocess.Popen([str(binary), "--config", str(tmp_path / "config.json")],
                                       stdout=log, stderr=log, cwd=tmp_path)
            try:
                wait_for_health(api)
                yield Station(bus, api)
            finally:
                process.terminate()
                process.wait(timeout=10)


def frames(address: str) -> list[str]:
    return [f"*8*19*{address}##", f"*8*20*{address}##"]


@pytest.mark.parametrize("station", [((1,), 1)], indirect=True, ids=["one-unit-at-21"])
def test_a_single_unit_at_21_opens_at_21(station: Station) -> None:
    listed = api_get(station.api_port, "/api/v1/outdoor-units")
    assert listed["default_unit"] == "21"
    assert [(unit["id"], unit["lock_where"]) for unit in listed["units"]] == [("21", "21")]
    for path in ("/api/v1/outdoor-units/21/actions/unlock", "/api/v1/outdoor-units/current/actions/unlock"):
        body, sent = station.unlock(path)
        assert (body["unit"], body["lock_where"], sent) == ("21", "21", frames("21")), path
    body, sent = station.unlock(STATION_LOCK)
    assert body == {"ok": True, "lock_id": "default", "name": "Main door", "unit": "21", "lock_where": "21"}
    assert sent == frames("21")


@pytest.mark.parametrize("station", [((0, 1), 1)], indirect=True, ids=["units-20-21-default-21"])
def test_two_units_each_open_their_own_door(station: Station) -> None:
    for unit in ("20", "21"):
        body, sent = station.unlock(f"/api/v1/outdoor-units/{unit}/actions/unlock")
        assert (body["unit"], body["lock_where"], sent) == (unit, unit, frames(unit))
    body, sent = station.unlock(STATION_LOCK)
    assert (body["unit"], body["lock_where"], sent) == ("21", "21", frames("21"))


@pytest.mark.parametrize("station", [((0,), 0), ((0, 1), 0), (None, None)], indirect=True,
                         ids=["one-unit-at-20", "units-20-21-default-20", "no-station-files"])
def test_the_default_unit_20_keeps_opening_at_20(station: Station) -> None:
    """As released: the same frames."""
    body, sent = station.unlock("/api/v1/outdoor-units/20/actions/unlock")
    assert (body["unit"], body["lock_where"], sent) == ("20", "20", frames("20"))
    body, sent = station.unlock(STATION_LOCK)
    assert (body["ok"], sent) == (True, frames("20"))
    if len(api_get(station.api_port, "/api/v1/outdoor-units")["units"]) == 2:
        body, sent = station.unlock("/api/v1/outdoor-units/21/actions/unlock")
        assert (body["unit"], body["lock_where"], sent) == ("21", "21", frames("21"))


@pytest.mark.parametrize("station", [((1,), 1)], indirect=True, ids=["one-unit-at-21"])
def test_the_station_lock_route_keeps_its_refusals(station: Station) -> None:
    before = len(station.bus.frames)
    assert api_post(station.api_port, "/api/v1/locks/garage/actions/unlock", {}, expected_status=404) == {
        "ok": False, "error": "unknown_lock"}
    assert api_post(station.api_port, f"/api/v1/locks/{'a' * 32}/actions/unlock", {}, expected_status=400) == {
        "ok": False, "error": "invalid_lock_id"}
    assert not [frame for frame in station.bus.frames[before:] if frame.startswith("*8*")]

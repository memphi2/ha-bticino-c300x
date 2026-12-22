"""A new station's id is "c300x-" and wlan0's MAC address, never another interface's."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import free_tcp_ports, wait_for_health

# A station's interfaces: eth0 random, usb0 the USB gadget with the same
# address on every station, wlan0 the station's own. Placeholders only: the
# globally unique ones come from the documentation range of RFC 7042
# (00:00:5e:00:53:xx), the random one is a locally administered address.
STATION = {
    "eth0": "02:00:00:00:00:01",
    "lo": "00:00:00:00:00:00",
    "sit0": "00:00:00:00",
    "usb0": "00:00:5e:00:53:10",
    "wlan0": "00:00:5e:00:53:01",
}
STATION_ID = "c300x-00005e005301"


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return default_host_agent(tmp_path_factory)


def network(root: Path, interfaces: dict[str, str | None]) -> Path:
    """A /sys/class/net stand-in; None is an interface without an address file."""

    for name, address in interfaces.items():
        (root / name).mkdir(parents=True)
        if address is not None:
            (root / name / "address").write_text(address + "\n" if address else "")
    return root


def write_config(path: Path, station_id: str | None = None) -> int:
    port, ui_port, own = free_tcp_ports(3)
    config: dict[str, object] = {
        "listen": {"host": "127.0.0.1", "apiPort": port, "uiPort": ui_port},
        "api": {"token": "station-id-test-token-with-enough-length"},
        "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
        "activations": {"enabled": False, "autoDiscover": False},
        "events": {"udp": {"enabled": False}},
        "answeringMachine": {"messages": {"enabled": False}},
        "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
        "video": {"enabled": False}, "displayBridge": {"enabled": False},
        "mqtt": {"enabled": False}, "mdns": {"enabled": False},
    }
    if station_id is not None:
        config["device"] = {"stationId": station_id}
    path.write_text(json.dumps(config))
    return port


def start(binary: Path, config: Path, net: Path) -> subprocess.Popen[str]:
    env = {**os.environ, "C300X_QML_DYNAMIC_HOME_PAGE": "0", "C300X_NET_CLASS_ROOT": str(net)}
    return subprocess.Popen([str(binary), "--config", str(config)], cwd=config.parent, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def run_until_healthy(binary: Path, config: Path, net: Path, port: int) -> str:
    """Starts the agent, waits until it serves, stops it; returns the stored station id."""

    process = start(binary, config, net)
    try:
        wait_for_health(port)
    finally:
        process.terminate()
        _, stderr = process.communicate(timeout=5)
    assert process.returncode == 0, stderr
    return str(json.loads(config.read_text())["device"]["stationId"])


def test_new_station_id_is_wlan0_although_usb0_and_eth0_come_first(
    binary: Path, tmp_path: Path,
) -> None:
    config = tmp_path / "config.json"
    port = write_config(config)

    assert run_until_healthy(binary, config, network(tmp_path / "net", STATION), port) == STATION_ID


@pytest.mark.parametrize("wlan0", [
    pytest.param("missing", id="no-wlan0"),
    pytest.param(None, id="no-address-file"),
    pytest.param("", id="empty"),
    pytest.param("02:00:00:00:00:02", id="locally-administered"),
    pytest.param("01:00:5e:00:00:fb", id="group-address"),
    pytest.param("00:00:00:00:00:00", id="zero"),
    pytest.param("00:00:5e:00:53", id="short"),
    pytest.param("00-00-5e-00-53-01", id="not-sysfs-form"),
])
def test_without_a_usable_wlan0_the_agent_stops_instead_of_taking_another_interface(
    binary: Path, tmp_path: Path, wlan0: str | None,
) -> None:
    interfaces: dict[str, str | None] = {**STATION, "eth1": "00:00:5e:00:53:20"}
    if wlan0 == "missing":
        del interfaces["wlan0"]
    else:
        interfaces["wlan0"] = wlan0
    config = tmp_path / "config.json"
    write_config(config)
    before = config.read_bytes()

    process = start(binary, config, network(tmp_path / "net", interfaces))
    try:
        _, stderr = process.communicate(timeout=5)
    finally:
        process.kill()
        process.wait()

    assert process.returncode == 1
    assert "fatal: station_id_unavailable" in stderr
    assert config.read_bytes() == before


def test_a_stored_station_id_stays_whatever_the_interfaces_say(
    binary: Path, tmp_path: Path,
) -> None:
    config = tmp_path / "config.json"
    port = write_config(config)
    first = run_until_healthy(binary, config, network(tmp_path / "net", STATION), port)
    inode = config.stat().st_ino

    # Another wlan0 address, then none at all: the stored id is kept and not rewritten.
    changed = network(tmp_path / "changed", {**STATION, "wlan0": "00:00:5e:00:53:aa"})
    assert run_until_healthy(binary, config, changed, port) == first == STATION_ID
    assert run_until_healthy(binary, config, network(tmp_path / "none", {"usb0": STATION["usb0"]}),
                             port) == STATION_ID
    assert config.stat().st_ino == inode


def test_a_station_id_stored_by_an_earlier_agent_is_kept(binary: Path, tmp_path: Path) -> None:
    config = tmp_path / "config.json"
    port = write_config(config, "c300x-00005e005310")

    assert run_until_healthy(binary, config, network(tmp_path / "net", STATION), port) == (
        "c300x-00005e005310"
    )

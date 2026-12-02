"""Wi-Fi facts and the power save setting against a stand-in nl80211 family."""

import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import TOKEN, free_tcp_ports, wait_for_health

ROOT = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": f"Bearer {TOKEN}"}
POST_HEADERS = {**AUTH, "Content-Type": "application/json"}
FACTS = {
    "connected": True, "signal_dbm": -61, "tx_bitrate_mbps": 86.6,
    "rx_bitrate_mbps": 65.0, "frequency_mhz": 5180,
}


@pytest.fixture(scope="module")
def wifi_binaries(tmp_path_factory):
    build = tmp_path_factory.mktemp("wifi-native")
    preload = build / "fake_nl80211.so"
    subprocess.run(
        ["cc", "-shared", "-fPIC", "-pthread", str(ROOT / "native_agent/test/fake_nl80211.c"),
         "-ldl", "-o", str(preload)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return default_host_agent(tmp_path_factory), preload


def request(port, method="GET", body=None, headers=None, path="/api/v1/wifi"):
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        return response.status, json.loads(data) if data else None
    finally:
        connection.close()


@pytest.fixture
def lab(wifi_binaries, tmp_path):
    binary, preload = wifi_binaries
    api, ui, own = free_tcp_ports(3)
    state = tmp_path / "nl80211"
    state.mkdir()
    config = {
        "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
        "api": {"token": TOKEN},
        "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
        "activations": {"enabled": False, "autoDiscover": False},
        "events": {"udp": {"enabled": False}}, "memos": {"enabled": False},
        "answeringMachine": {"messages": {"enabled": False}},
        "systemMetrics": {"enabled": True, "watch": True, "sampleIntervalSeconds": 5},
        "video": {"enabled": False}, "displayBridge": {"enabled": False},
        "mqtt": {"enabled": False}, "maintenance": {"enabled": False, "adminToken": "test-admin"},
        "mdns": {"enabled": False},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    log = (tmp_path / "agent.log").open("w")
    processes = []

    def start():
        process = subprocess.Popen(
            [str(binary), "--config", str(path)], stdout=log, stderr=log,
            env={**os.environ, "LD_PRELOAD": str(preload), "TEST_NL80211_DIR": str(state)},
        )
        processes.append(process)
        wait_for_health(api)

    def stop():
        process = processes[-1]
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def sets():
        file = state / "sets"
        return file.read_text().split() if file.exists() else []

    try:
        start()
        yield SimpleNamespace(api=api, path=path, state=state, start=start, stop=stop, sets=sets,
                              log=tmp_path / "agent.log")
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        log.close()


def wait_for(check, timeout=12.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.2)
    return False


def test_capability_status_and_metrics_carry_link_facts_only(lab):
    capabilities = request(lab.api, path="/api/v1/capabilities", headers=AUTH)[1]
    assert capabilities["capabilities"]["wifi"] == {"supported": True, "power_save": True}

    expected = {"ok": True, "power_save_setting": True, "power_save": True, **FACTS}
    # The worker's reading, queued by the agent start and by every GET.
    assert wait_for(lambda: request(lab.api, headers=AUTH) == (200, expected))
    body = expected

    # The first sample was taken before the worker's first reading.
    assert wait_for(lambda: request(
        lab.api, path="/api/v1/system/metrics", headers=AUTH)[1]["wifi_connected"] is True)
    metrics = request(lab.api, path="/api/v1/system/metrics", headers=AUTH)[1]
    assert {key: metrics[key] for key in metrics if key.startswith("wifi_")} == {
        "wifi_power_save": True, **{f"wifi_{key}": value for key, value in FACTS.items()},
    }
    # The stand-in also reports the interface and network names.
    for text in (json.dumps(body), json.dumps(metrics), json.dumps(capabilities)):
        assert "wlan0" not in text and "HomeNet" not in text
    # The stock setting never writes to the kernel.
    assert lab.sets() == []


def test_power_save_off_is_saved_applied_and_kept_across_restart_and_reload(lab):
    status, body = request(lab.api, "POST", json.dumps({"power_save": False}), POST_HEADERS)
    assert status == 200 and body["power_save_setting"] is False
    assert json.loads(lab.path.read_text())["wifi"] == {"powerSave": False}
    assert wait_for(lambda: lab.sets() == ["0"])
    assert wait_for(lambda: request(lab.api, headers=AUTH)[1] == {
        "ok": True, "power_save_setting": False, "power_save": False, **FACTS})

    # A new agent finds the kernel default again and turns it off at start.
    lab.stop()
    lab.start()
    assert wait_for(lambda: lab.sets() == ["0", "0"])
    assert request(lab.api, headers=AUTH)[1]["power_save"] is False

    # The driver comes back with power save on: the next check turns it off.
    (lab.state / "reload").touch()
    assert wait_for(lambda: lab.sets() == ["0", "0", "0"])
    assert request(lab.api, headers=AUTH)[1]["power_save"] is False
    assert "wifi: power save turned off" in lab.log.read_text()


def test_stock_setting_turns_power_save_back_on_once_and_then_leaves_it(lab):
    assert request(lab.api, "POST", json.dumps({"power_save": False}), POST_HEADERS)[0] == 200
    assert wait_for(lambda: lab.sets() == ["0"])
    status, body = request(lab.api, "POST", json.dumps({"power_save": True}), POST_HEADERS)
    assert status == 200 and body["power_save_setting"] is True
    assert wait_for(lambda: lab.sets() == ["0", "1"])
    assert wait_for(lambda: request(lab.api, headers=AUTH)[1]["power_save"] is True)
    assert json.loads(lab.path.read_text())["wifi"] == {"powerSave": True}

    lab.stop()
    lab.start()
    (lab.state / "reload").touch()
    time.sleep(6)
    assert request(lab.api, headers=AUTH)[1]["power_save"] is True
    assert lab.sets() == ["0", "1"]


def test_rejects_bad_requests_and_survives_broken_replies(lab):
    assert request(lab.api, "POST", json.dumps({"power_save": False}))[0] == 401
    assert request(lab.api, "POST", json.dumps({"power_save": "off"}), POST_HEADERS) == (
        400, {"ok": False, "error": "invalid_power_save"},
    )
    assert request(lab.api, "PUT", "{}", POST_HEADERS) == (
        405, {"ok": False, "error": "method_not_allowed"},
    )
    assert lab.sets() == []

    (lab.state / "malformed").touch()
    assert wait_for(lambda: request(lab.api, headers=AUTH)[1]["signal_dbm"] is None)
    status, body = request(lab.api, headers=AUTH)
    assert status == 200 and body["tx_bitrate_mbps"] is None
    assert body["power_save"] is True and body["frequency_mhz"] == 5180


def test_a_driver_that_blocks_never_stalls_the_agent(lab):
    """The kernel runs the driver inside sendmsg(); a wedged chip holds it."""

    (lab.state / "slow").touch()
    for _ in range(3):
        started = time.monotonic()
        assert request(lab.api, headers=AUTH)[0] == 200
        assert request(lab.api, path="/api/v1/health")[0] == 200
        assert time.monotonic() - started < 1.0
    status, body = request(lab.api, "POST", json.dumps({"power_save": False}), POST_HEADERS)
    assert status == 200 and body["power_save_setting"] is False
    started = time.monotonic()
    assert request(lab.api, path="/api/v1/health")[0] == 200
    assert time.monotonic() - started < 1.0
    (lab.state / "slow").unlink()
    # The worker finishes on its own and the result arrives.
    assert wait_for(lambda: "0" in lab.sets(), timeout=30)
    assert wait_for(lambda: request(lab.api, headers=AUTH)[1]["power_save"] is False, timeout=15)


def test_stock_setting_drops_a_check_queued_while_the_worker_was_busy(lab):
    """A check queued under the off setting must not undo the write back on."""

    assert request(lab.api, "POST", json.dumps({"power_save": False}), POST_HEADERS)[0] == 200
    assert wait_for(lambda: lab.sets() == ["0"])
    # The worker takes the queued reading and hangs in the driver.
    (lab.state / "slow").touch()
    assert request(lab.api, headers=AUTH)[0] == 200
    # The check runs at the 5 s sample interval and queues behind it.
    time.sleep(6.5)
    status, body = request(lab.api, "POST", json.dumps({"power_save": True}), POST_HEADERS)
    assert status == 200 and body["power_save_setting"] is True
    (lab.state / "slow").unlink()
    assert wait_for(lambda: len(lab.sets()) >= 2, timeout=30)
    assert wait_for(lambda: request(lab.api, headers=AUTH)[1]["power_save"] is True)
    time.sleep(2)
    assert lab.sets() == ["0", "1"]
    assert request(lab.api, headers=AUTH)[1]["power_save"] is True


def test_a_worker_that_cannot_start_fails_the_write_but_keeps_the_setting(lab):
    lab.stop()
    (lab.state / "nothread").touch()
    lab.start()
    status, body = request(lab.api, "POST", json.dumps({"power_save": False}), POST_HEADERS)
    assert (status, body) == (503, {"ok": False, "error": "wifi_worker_unavailable"})
    assert json.loads(lab.path.read_text())["wifi"] == {"powerSave": False}
    assert "wifi: worker could not start" in lab.log.read_text()
    assert lab.sets() == []

    # The regular check starts the worker once it can and applies the setting.
    (lab.state / "nothread").unlink()
    assert wait_for(lambda: lab.sets() == ["0"])
    assert wait_for(lambda: request(lab.api, headers=AUTH)[1]["power_save"] is False)

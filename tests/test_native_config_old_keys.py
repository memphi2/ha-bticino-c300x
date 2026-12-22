"""A station's config.json from 3.1.0 keeps working after the update.

3.1.0 wrote eight keys the agent loaded, validated and saved but never used:
video.av.host/port/timeoutMs, video.rtsp.rtpPortCount/keepAliveMs and
video.sip.from/to/debug; and locks.items.default.address, always 20, which
the agent no longer has: the station's lock is its default outdoor unit's
door. tests/fixtures/agent_config_3_1_0.json is a file as 3.1.0 saved it
(made with its save routine).
"""

import json
import subprocess
from pathlib import Path

import pytest
from native_build import NATIVE, agent_archive

FIXTURE = Path(__file__).parent / "fixtures/agent_config_3_1_0.json"
RETIRED = {"av": ("host", "port", "timeoutMs"), "rtsp": ("rtpPortCount", "keepAliveMs"), "sip": ("from", "to", "debug")}
LOCK = ("locks", "items", "default")
# The firewall backups went with the overlay (4.0.0).
RETIRED_MAINTENANCE = ("firewall", "ipv6Firewall")
# The station tells its model and firmware itself (4.0.0).
RETIRED_DEVICE = ("model", "firmware")


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def probe(request, tmp_path_factory):
    binary = tmp_path_factory.mktemp("config-old-keys") / "probe"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    result = subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", *flags, str(NATIVE / "test/config_old_keys_test.c"),
         str(agent_archive(sanitize=request.param)), "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return binary


def run(probe, mode, path):
    result = subprocess.run([str(probe), mode, str(path)], capture_output=True, text=True, timeout=30)
    assert result.stderr == "", result.stderr
    return result.returncode, result.stdout.strip()


def _lock(config):
    return config[LOCK[0]][LOCK[1]][LOCK[2]]


def test_the_fixture_names_every_retired_key():
    config = json.loads(FIXTURE.read_text())
    for group, keys in RETIRED.items():
        assert set(keys) <= set(config["video"][group]), group
    assert _lock(config)["address"] == "20"
    for group in RETIRED_MAINTENANCE:
        assert "backupPath" in config["maintenance"][group], group
    assert set(RETIRED_DEVICE) <= set(config["device"])


def test_a_3_1_0_file_loads_and_is_left_alone(probe, tmp_path):
    path = tmp_path / "config.json"
    path.write_bytes(FIXTURE.read_bytes())
    before = path.stat().st_mtime_ns
    assert run(probe, "load", path) == (0, "ok changed=0")
    assert path.read_bytes() == FIXTURE.read_bytes()
    assert path.stat().st_mtime_ns == before
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("group,key,value", [
    ("rtsp", "rtpPortCount", 1), ("rtsp", "rtpPortCount", "many"), ("rtsp", "keepAliveMs", -5),
    ("av", "host", 7), ("av", "port", 70000), ("av", "timeoutMs", "soon"),
    ("sip", "from", None), ("sip", "to", []), ("sip", "debug", "yes"),
    ("lock", "address", "not an address"), ("lock", "address", 21),
])
def test_a_retired_key_is_not_validated_any_more(probe, tmp_path, group, key, value):
    """The agent no longer has the key, so its value cannot stop a start."""
    config = json.loads(FIXTURE.read_text())
    if group == "lock":
        _lock(config)[key] = value
    else:
        config["video"][group][key] = value
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    assert run(probe, "load", path) == (0, "ok changed=0")


def test_the_next_save_drops_the_retired_keys_and_nothing_else(probe, tmp_path):
    path = tmp_path / "config.json"
    path.write_bytes(FIXTURE.read_bytes())
    assert run(probe, "save", path) == (0, "ok changed=1")
    expected = json.loads(FIXTURE.read_text())
    for group, keys in RETIRED.items():
        for key in keys:
            del expected["video"][group][key]
    del _lock(expected)["address"]
    for group in RETIRED_MAINTENANCE:
        del expected["maintenance"][group]["backupPath"]
    for key in RETIRED_DEVICE:
        del expected["device"][key]
    assert json.loads(path.read_text()) == expected
    # What is left is the fixture's text without those keys: same order, same layout.
    kept = FIXTURE.read_text()
    for cut in ('"host": "127.0.0.1","port": 30007,"timeoutMs": 5000,', '"from": "webrtc","to": "c300x",',
                ',"debug": true', '"keepAliveMs": 9000,', ',"rtpPortCount": 100',
                ',\n        "address": "20"', '\n    "model": "C300X",\n    "firmware": "",',
                ',"backupPath": "/home/bticino/cfg/extra/c300x-device-file-backups/original/etc/network/if-pre-up.d/iptables"',
                ',"backupPath": "/home/bticino/cfg/extra/c300x-device-file-backups/original/etc/network/if-pre-up.d/iptables6"'):
        assert kept.count(cut) == 1, cut
        kept = kept.replace(cut, "")
    assert path.read_text() == kept
    assert run(probe, "save", path) == (0, "ok changed=0")


def test_a_refused_https_switch_frees_the_file_it_read(probe, tmp_path):
    """Every other refusal of the loader freed the file's text; this one kept it."""
    config = json.loads(FIXTURE.read_text())
    config["callbacks"]["httpsEnabled"] = "yes"
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    assert run(probe, "load", path) == (1, "load_failed callbacks.httpsEnabled must be a boolean")

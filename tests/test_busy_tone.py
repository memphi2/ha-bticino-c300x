"""The agent lays its soft tone over the station's busy and dissuasion tones, in their sample format."""

from __future__ import annotations

import http.client
import json
import os
import struct
import subprocess
import wave
from pathlib import Path

import pytest
from overlay_lab import kept, overlay_env, power_off

from native_agent.test.smoke import TOKEN, free_tcp_ports, wait_for_health

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _wav(path: Path, rate: int, channels: int, bits: int = 16, seconds: float = 0.5) -> bytes:
    """A stand-in for the station's tone: silence in the given format."""
    data = bytes(int(rate * seconds) * channels * bits // 8)
    header = (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
              + struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * channels * bits // 8,
                            channels * bits // 8, bits)
              + b"data" + struct.pack("<I", len(data)))
    path.write_bytes(header + data)
    return header + data


# The station plays the tones of its system image; the data partition holds copies.
TONES = ("home/bticino/ringtones/busy.wav", "home/bticino/ringtones/diss.wav",
         "home/bticino/cfg/extra/5/busy.wav", "home/bticino/cfg/extra/5/diss.wav")


def _station(tmp_path: Path) -> tuple[list[Path], dict[str, str]]:
    root = tmp_path / "station"
    targets = [root / name for name in TONES]
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
    agent = root / "agent"
    agent.mkdir()
    env = {**os.environ, **overlay_env(tmp_path / "overlay"), "C300X_AGENT_DIR": str(agent),
           "C300X_BUSY_TONE_ROOT": str(root)}
    return targets, env


def _tone(env: dict[str, str], action: str) -> tuple[int, dict]:
    result = subprocess.run([env["C300X_QML_AGENT_BIN"], "--busy-tone", action],
                            capture_output=True, text=True, env=env, timeout=10)
    return result.returncode, json.loads(result.stdout)


def _samples(path: Path) -> tuple[wave.Wave_read, list[int]]:
    with wave.open(str(path)) as tone:
        frames = tone.readframes(tone.getnframes())
        return tone, list(struct.unpack(f"<{len(frames) // 2}h", frames))


@pytest.mark.parametrize(("rate", "channels"), [(8000, 1), (16000, 1), (8000, 2)])
def test_the_soft_tone_lies_over_every_station_tone_until_it_is_turned_off(tmp_path, rate, channels):
    targets, env = _station(tmp_path)
    originals = [_wav(target, rate, channels, seconds=seconds) for target, seconds in zip(targets, (3, 1.8, 3, 1.8),
                                                                                           strict=True)]

    assert _tone(env, "on") == (0, {"ok": True, "supported": True, "soft": True})
    soft = targets[0].read_bytes()
    assert [target.read_bytes() for target in targets] == [soft] * 4
    tone, samples = _samples(targets[0])
    assert (tone.getframerate(), tone.getnchannels(), tone.getsampwidth()) == (rate, channels, 2)
    assert tone.getnframes() == int(1.1 * rate)
    mono = samples[::channels]
    assert samples[channels - 1::channels] == mono
    # Two notes: the second, a quarter second in, is the loud one; the end fades to silence.
    assert max(map(abs, mono)) == 16384
    assert max(map(abs, mono[: int(0.24 * rate)])) < 16384
    assert mono[0] == 0 and abs(mono[-1]) <= 1
    assert len(kept(tmp_path / "overlay")) == 4
    assert _tone(env, "status") == (0, {"ok": True, "supported": True, "soft": True})

    assert _tone(env, "off") == (0, {"ok": True, "supported": True, "soft": False})
    assert [target.read_bytes() for target in targets] == originals
    assert kept(tmp_path / "overlay") == []


def test_the_soft_tone_is_the_same_each_time(tmp_path):
    targets, env = _station(tmp_path)
    for target in targets:
        _wav(target, 8000, 1)
    assert _tone(env, "on")[0] == 0
    first = targets[0].read_bytes()
    assert _tone(env, "off")[0] == 0
    assert _tone(env, "on")[0] == 0
    assert targets[0].read_bytes() == first


def test_the_data_partition_keeps_no_tone_and_the_boot_makes_it_again(tmp_path):
    targets, env = _station(tmp_path)
    originals = [_wav(target, 8000, 2, seconds=3) for target in targets]
    assert _tone(env, "on")[0] == 0
    soft = [target.read_bytes() for target in targets]
    # Of each tone only its record line is written, none of its sound.
    assert [path.stat().st_size < 400 for path in kept(tmp_path / "overlay")] == [True] * 4

    power_off(env, *targets)
    assert [target.read_bytes() for target in targets] == originals
    assert subprocess.run([env["C300X_QML_AGENT_BIN"], "--overlay", "boot"], env=env, capture_output=True,
                          timeout=30).returncode == 0
    assert [target.read_bytes() for target in targets] == soft


@pytest.mark.parametrize(("make", "error"), [
    (lambda path: _wav(path, 8000, 1, bits=8), "busy_tone_unsupported"),
    (lambda path: _wav(path, 96000, 1), "busy_tone_unsupported"),
    (lambda path: path.write_bytes(b"not a sound"), "busy_tone_unsupported"),
    (lambda path: None, "busy_tone_missing"),
])
def test_station_tones_the_agent_cannot_match_stay_as_they_are(tmp_path, make, error):
    targets, env = _station(tmp_path)
    for target in targets:
        make(target)
    before = [target.read_bytes() if target.exists() else None for target in targets]

    assert _tone(env, "on") == (1, {"ok": False, "error": error})
    assert _tone(env, "status") == (0, {"ok": True, "supported": False, "soft": False})
    assert [target.read_bytes() if target.exists() else None for target in targets] == before
    assert kept(tmp_path / "overlay") == []


def _request(port: int, method: str = "GET", body: dict | None = None,
             path: str = "/api/v1/station/busy-tone") -> tuple[int, dict]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=None if body is None else json.dumps(body),
                           headers={**AUTH, "Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_home_assistant_reads_and_sets_the_tone_over_the_api(tmp_path):
    targets, env = _station(tmp_path)
    originals = [_wav(target, 8000, 1) for target in targets]
    api, ui, own = free_tcp_ports(3)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
        "api": {"token": TOKEN},
        "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
        "activations": {"enabled": False, "autoDiscover": False},
        "events": {"udp": {"enabled": False}}, "memos": {"enabled": False},
        "answeringMachine": {"messages": {"enabled": False}},
        "video": {"enabled": False}, "displayBridge": {"enabled": False},
        "mqtt": {"enabled": False}, "maintenance": {"enabled": False, "adminToken": "test-admin"},
        "mdns": {"enabled": False},
    }))
    with (tmp_path / "agent.log").open("w") as log:
        process = subprocess.Popen([env["C300X_QML_AGENT_BIN"], "--config", str(config)],
                                   stdout=log, stderr=log, env=env)
        try:
            wait_for_health(api)
            capabilities = _request(api, path="/api/v1/capabilities")[1]["capabilities"]
            assert capabilities["busy_tone"] == {"supported": True}
            assert _request(api) == (200, {"ok": True, "supported": True, "soft": False})
            assert _request(api, "POST", {"soft": True}) == (200, {"ok": True, "supported": True, "soft": True})
            assert [target.read_bytes() != original for target, original in zip(targets, originals,
                                                                                 strict=True)] == [True] * 4
            assert _request(api, "POST", {"soft": "yes"}) == (400, {"ok": False, "error": "invalid_soft"})
            assert _request(api, "POST", {"soft": False}) == (200, {"ok": True, "supported": True, "soft": False})
            assert [target.read_bytes() for target in targets] == originals
            for target in targets:
                target.unlink()
            assert _request(api, "POST", {"soft": True}) == (404, {"ok": False, "error": "busy_tone_missing"})
        finally:
            process.terminate()
            process.wait(timeout=5)

"""The hum notch bank of the door sound: its filters, the agent's own math and the setting."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from native_build import agent_archive, default_host_agent

from native_agent.test.smoke import (
    TOKEN,
    api_get,
    api_post,
    free_tcp_ports,
    wait_for_health,
)

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"
AUDIO = "/api/v1/video/doorbell/audio"
LEVEL = {"door_level_db": 0, "fine_gain_db": 0, "hum_filter": "off"}


def build_test(binary: Path, source: str, included: tuple[str, ...], *, sanitize: bool) -> Path:
    """A C test that includes the given modules itself; libm only as its reference."""
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    subprocess.run(
        ["cc", "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-Werror", "-pedantic",
         "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
         str(NATIVE / "test" / source),
         str(agent_archive(sanitize=sanitize, exclude=included)),
         "-Wl,--gc-sections", "-pthread", "-ldl", "-lm", "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return binary


@contextmanager
def video_agent(tmp_path_factory: pytest.TempPathFactory, tmp_path: Path) -> Iterator[int]:
    """The host agent with video on and no station behind it; yields its API port."""
    api, ui, rtsp = free_tcp_ports(3)
    config = {"listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui}, "api": {"token": TOKEN},
              "video": {"enabled": True, "rtsp": {"port": rtsp}}, "mdns": {"enabled": False},
              "mqtt": {"enabled": False}, "activations": {"autoDiscover": False},
              "events": {"udp": {"enabled": False}}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    proc = subprocess.Popen([default_host_agent(tmp_path_factory), "--config", path], cwd=tmp_path)
    try:
        wait_for_health(api)
        yield api
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def bank_binary(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("notch-bank") / "notch-bank"
    return build_test(binary, "notch_bank_test.c", ("audio_math", "audio_notch"), sanitize=request.param)


# math: the agent's own sine, cosine, logarithm and exponential against libm.
# bank: the notch count, >= 15 dB on every line, 1..3.4 kHz within 0.3 dB, rest after silence.
@pytest.mark.parametrize("case", ["math", "bank"])
def test_notch_bank(bank_binary: Path, case: str) -> None:
    result = subprocess.run([str(bank_binary), case], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "ok\n"


def test_the_agent_links_no_math_library() -> None:
    makefile = (NATIVE / "Makefile").read_text(encoding="utf-8")
    assert "-lm" not in makefile
    for name in ("audio_math", "audio_notch"):
        assert "<math.h>" not in (NATIVE / "src" / f"{name}.c").read_text(encoding="utf-8"), name


def test_the_setting_validates_and_reports(tmp_path_factory: pytest.TempPathFactory, tmp_path: Path) -> None:
    with video_agent(tmp_path_factory, tmp_path) as api:
        status = api_get(api, "/api/v1/video/doorbell/status")["bridge"]["audio_level"]
        assert status["hum_notch"] is None
        assert status["hum_notch_supported"] is True

        stored = api_post(api, AUDIO, {**LEVEL, "hum_notch": {"step_mhz": 25036, "top_hz": 651}})
        assert stored["audio_level"]["hum_notch"] == {"step_mhz": 25036, "top_hz": 651, "notches": 24}
        status = api_get(api, "/api/v1/video/doorbell/status")["bridge"]["audio_level"]
        assert status["hum_notch"] == {"step_mhz": 25036, "top_hz": 651, "notches": 24}
        for invalid in (
            {"step_mhz": 11999, "top_hz": 400},
            {"step_mhz": 25036, "top_hz": 801},
            {"step_mhz": 25036.5, "top_hz": 400},
            {"step_mhz": 25036},
            [25036, 400],
            "off",
            0,
        ):
            answer = api_post(api, AUDIO, {**LEVEL, "fine_gain_db": 3, "hum_notch": invalid}, expected_status=400)
            assert answer == {"ok": False, "error": "invalid_audio_level"}
        # A refused request changes nothing.
        status = api_get(api, "/api/v1/video/doorbell/status")["bridge"]["audio_level"]
        assert status["fine_gain_db"] == 0
        assert status["hum_notch"]["step_mhz"] == 25036
        assert api_post(api, AUDIO, {**LEVEL, "hum_notch": None})["audio_level"]["hum_notch"] is None
        api_post(api, AUDIO, {**LEVEL, "hum_notch": {"step_mhz": 12518, "top_hz": 626}})
        assert api_post(api, AUDIO, LEVEL)["audio_level"]["hum_notch"] is None

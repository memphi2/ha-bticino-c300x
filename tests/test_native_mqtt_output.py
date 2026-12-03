"""Bounded MQTT framing and nonblocking output ownership."""

import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive, sources_naming

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_mqtt_output_boundaries(tmp_path, sanitize):
    binary = tmp_path / "mqtt-output"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    result = subprocess.run(
        ["cc", "-std=c11", "-g", "-O1", "-Wall", "-Wextra", "-Werror", *flags,
         str(NATIVE / "test/mqtt_output_test.c"), str(agent_archive(sanitize=sanitize)),
         "-pthread", "-ldl", "-Wl,--wrap=send", "-o", str(binary)], capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run(
        [str(binary)], capture_output=True, text=True, timeout=60,
        env={**os.environ, "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
             "UBSAN_OPTIONS": "halt_on_error=1"},
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("case", ["slow_dns", "cancel", "deadline"])
@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_mqtt_connect_runs_beside_the_loop(tmp_path, sanitize, case):
    """getaddrinfo and connect once ran on the loop thread at every retry."""
    binary = tmp_path / "mqtt-connect"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    result = subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-g", "-O1", "-Wall", "-Wextra", "-Werror", *flags,
         "-DMQTT_RESOLVE_CONNECT_TIMEOUT_MS=2000", str(NATIVE / "test/mqtt_connect_test.c"),
         *sources_naming("MQTT_RESOLVE_CONNECT_TIMEOUT_MS"), str(agent_archive(sanitize=sanitize)),
         "-pthread", "-ldl", "-Wl,--wrap=getaddrinfo", "-o", str(binary)],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run([str(binary), case], capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_mqtt_poll_state(tmp_path, sanitize):
    binary = tmp_path / "mqtt-poll"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    result = subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-g", "-O1", "-Wall", "-Wextra", "-Werror",
         *flags, str(NATIVE / "test/mqtt_poll_test.c"), str(agent_archive(sanitize=sanitize)),
         "-pthread", "-ldl",
         "-Wl,--wrap=send", "-o", str(binary)],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run(
        [str(binary)], capture_output=True, text=True, timeout=60,
        env={**os.environ, "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
             "UBSAN_OPTIONS": "halt_on_error=1"},
    )
    assert result.returncode == 0, result.stderr

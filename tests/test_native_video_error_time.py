"""The agent reports when its last media error code was set.

Nothing clears the code until a later start succeeds, and the RTSP PLAY path
starts without clearing it, so a code without its time can belong to an
attempt hours earlier.
"""

import json
import subprocess
from pathlib import Path

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import TOKEN, api_get, free_tcp_ports, wait_for_health

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_video_status_carries_the_time_of_the_error_code(tmp_path, sanitize):
    binary = tmp_path / "probe"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    build = subprocess.run([
        "cc", "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-Werror",
        "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
        str(NATIVE / "test/video_error_time_test.c"),
        str(NATIVE / "src/video_rtsp.c"), str(NATIVE / "src/string_util.c"),
        str(NATIVE / "src/time_util.c"), "-lpthread",
        "-o", str(binary),
    ], capture_output=True, text=True, timeout=60)
    assert build.returncode == 0, build.stderr

    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "ok\n"


def test_video_status_json_reports_the_error_time() -> None:
    http = (NATIVE / "src" / "http.c").read_text(encoding="utf-8")
    body = http[
        http.index("static void handle_doorbell_video_get") :
        http.index("static void handle_doorbell_call_capture")
    ]

    assert '"\\"last_error_at\\":%s,"' in body
    assert "video_status.last_error_at," in body
    assert "last_error_at_json," in body


def test_video_status_json_carries_the_start_failures_and_the_station_dial() -> None:
    """A unit's view that starts clears last_error; the status keeps each path's own failure."""
    http = (NATIVE / "src" / "http.c").read_text(encoding="utf-8")
    body = http[
        http.index("static void handle_doorbell_video_get") :
        http.index("static void handle_doorbell_call_capture")
    ]
    failure = (NATIVE / "src" / "view_start_failure.c").read_text(encoding="utf-8")

    assert "c300x_view_start_json(config, view_start_json, sizeof(view_start_json));" in body
    assert '"\\"last_error_at\\":%s,"\n        "%s,"' in body
    assert "last_error_at_json,\n        view_start_json," in body
    status = (NATIVE / "src" / "station_view_status.c").read_text(encoding="utf-8")
    assert '"\\"station_dial\\":%s,\\"station_default\\":%s,\\"station_fallback\\":%s"' in status
    assert "c300x_station_view_json(config, out, out_len, &used)" in failure
    assert '",\\"last_start_failure\\":{\\"station\\":"' in failure
    assert '",\\"fixed\\":"' in failure


def test_video_status_reports_the_station_dial_and_no_failure_at_start(tmp_path_factory, tmp_path) -> None:
    api, ui, rtsp = free_tcp_ports(3)
    config = {"device": {"model": "C300X", "firmware": "1.7.19"},
              "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui}, "api": {"token": TOKEN},
              "video": {"enabled": True, "rtsp": {"port": rtsp}}, "mdns": {"enabled": False},
              "mqtt": {"enabled": False}, "activations": {"autoDiscover": False},
              "events": {"udp": {"enabled": False}}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    proc = subprocess.Popen([default_host_agent(tmp_path_factory), "--config", path], cwd=tmp_path)
    try:
        wait_for_health(api)
        bridge = api_get(api, "/api/v1/video/doorbell/status")["bridge"]
    finally:
        proc.terminate()
        proc.wait(timeout=5)

    # No archive on the host: the configured default address.
    assert bridge["station_dial"] == "20"
    assert bridge["station_default"] == "20"
    assert bridge["station_fallback"] is None
    assert bridge["last_start_failure"] == {"station": None, "fixed": None}
    assert bridge["last_error"] is None
    # No stream since the agent's start.
    assert bridge["first_keyframe"] is None

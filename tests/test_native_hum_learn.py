"""The hum learning: the analysis that finds the hum, its worker and its routes."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from test_native_hum_notch import build_test, video_agent

from native_agent.test.smoke import api_get, api_post

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
# The test file includes these, with its own timings and media stubs.
INCLUDED = ("audio_math", "audio_notch", "hum_analysis", "hum_tap", "hum_learn", "http_hum_learn")
LEARN = "/api/v1/video/doorbell/audio/actions/learn-hum"
LEARNING = "/api/v1/video/doorbell/audio/hum-learning"


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def learn_binary(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("hum-learn") / "hum-learn"
    return build_test(binary, "hum_learn_test.c", INCLUDED, sanitize=request.param)


# learn_25: lines at k * 25.036 Hz in speech-band noise give 25036 +- 5 mHz and the top.
# learn_12: a 12.5 Hz grid gives half the step.
# no_hum: noise, tones off the grid and a single line give no hum.
# worker: the states, its own view, a running view, a ring, no sound, the end of the agent.
# parse: the request.
@pytest.mark.parametrize("case", ["learn_25", "learn_12", "no_hum", "worker", "parse"])
def test_hum_learning(learn_binary: Path, case: str) -> None:
    result = subprocess.run([str(learn_binary), case], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "ok\n"


def test_the_learning_links_no_math_library() -> None:
    for name in ("hum_analysis", "hum_tap", "hum_learn"):
        assert "<math.h>" not in (NATIVE / "src" / f"{name}.c").read_text(encoding="utf-8"), name


def test_the_packet_path_only_copies_for_the_learning() -> None:
    """No allocation, no analysis on the media threads: the worker does both."""
    level = (NATIVE / "src" / "audio_level.c").read_text(encoding="utf-8")
    tap = (NATIVE / "src" / "hum_tap.c").read_text(encoding="utf-8")
    put = tap[tap.index("void c300x_hum_tap_put") :]
    put = put[: put.index("\n}\n")]
    assert "alloc" not in put and "hum_analysis" not in tap
    assert "hum_learn" not in level and "hum_analysis" not in level


def test_the_routes_validate_and_report(tmp_path_factory: pytest.TempPathFactory, tmp_path: Path) -> None:
    with video_agent(tmp_path_factory, tmp_path) as api:
        assert api_get(api, LEARNING) == {
            "ok": True, "hum_learning": {"state": "idle", "error": None, "seconds": 0, "result": None}}
        for invalid in ({"seconds": 9}, {"seconds": 31}, {"seconds": 20.5}, {"seconds": "20"}):
            assert api_post(api, LEARN, invalid, expected_status=400) == {"ok": False, "error": "invalid_seconds"}
        assert api_get(api, LEARNING)["hum_learning"]["state"] == "idle"

        # No station behind the host agent: the learning starts and fails on its view.
        started = api_post(api, LEARN, {"seconds": 10}, expected_status=202)
        assert started["ok"] is True
        assert started["hum_learning"]["state"] in {"running", "failed"}
        deadline = time.monotonic() + 30
        while (state := api_get(api, LEARNING)["hum_learning"])["state"] == "running":
            assert time.monotonic() < deadline
            time.sleep(0.1)
        assert state["state"] == "failed"
        assert state["error"] in {"media_start_failed", "no_audio"}
        assert state["result"] is None

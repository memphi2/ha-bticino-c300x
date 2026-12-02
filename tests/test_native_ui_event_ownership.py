"""UI waiter slot replacement must invalidate an old socket's poll result."""

import subprocess
from pathlib import Path

import pytest


def _build(tmp_path_factory, sanitize: bool, test: str) -> Path:
    native = Path(__file__).resolve().parents[1] / "native_agent"
    binary = tmp_path_factory.mktemp(test) / "ui-events"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    build = subprocess.run(
        ["cc", "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-Werror",
         "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
         "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", *flags,
         str(native / f"test/{test}.c"),
         *(str(native / f"src/{name}.c") for name in ["ui_events", "http_util", "json_util", "time_util"]),
         "-o", str(binary)],
        capture_output=True, text=True, timeout=30,
    )
    assert build.returncode == 0, build.stderr
    return binary


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def ui_event_binary(request, tmp_path_factory):
    return _build(tmp_path_factory, request.param, "ui_event_ownership_test")


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_waiter_sleeps_through_other_topics_and_is_told_its_own(tmp_path_factory, sanitize):
    """A hundred dashboard events used to wake the home page a hundred times."""
    binary = _build(tmp_path_factory, sanitize, "ui_event_topics_test")
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("case", ["overflow", "notify"])
def test_stale_ui_waiter_poll_result(ui_event_binary, case):
    result = subprocess.run([str(ui_event_binary), case],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr

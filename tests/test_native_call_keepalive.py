"""The keep-alive frames of a conversation the agent holds.

See native_agent/test/call_keepalive_test.c: the call table with the frames
and times of a captured call that Home Assistant answered.
"""

import subprocess

import pytest
from native_build import NATIVE, agent_archive

CASES = (
    "ha_call_kept",
    "none_while_ringing",
    "none_for_station_answers",
    "none_after_hangup",
    "none_without_caller_frame",
    "address_of_the_caller_frame",
    "counted",
)


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def keepalive_binary(request, tmp_path_factory):
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    binary = tmp_path_factory.mktemp("call-keepalive") / "call-keepalive"
    build = subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
            str(NATIVE / "test/call_keepalive_test.c"), str(agent_archive(sanitize=request.param)),
            "-pthread", "-ldl", "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stderr
    return binary


@pytest.mark.parametrize("case", CASES)
def test_call_keepalive(keepalive_binary, case):
    result = subprocess.run([str(keepalive_binary), case], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == f"ok {case}"

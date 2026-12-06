"""The agent's intercom call tracker against the station's frame sequences.

See native_agent/test/intercom_call_test.c: incoming, outgoing and general
calls, external calls the station placed as internal ones, a station whose
own where is the placeholder of incoming calls, two stations at the same
address calling each other (both sides as recorded), the frames that go with
every app call, and the lost end.
"""

import subprocess

import pytest
from native_build import NATIVE, agent_archive

CASES = (
    "incoming_internal_caller_late",
    "incoming_general",
    "answered_elsewhere",
    "outgoing_with_gui_frame",
    "outgoing_without_gui_frame",
    "outgoing_recorded",
    "no_intercom_call",
    "gui_channel",
    "directed_answer",
    "addressed_end",
    "external_follow",
    "collective_answer",
    "timeout_and_json",
    "outgoing_external",
    "own_where_is_placeholder",
    "foreign_open_target",
    "wrong_open_placeholder",
    "external_is_not_collective",
    "own_where_unavailable",
    "foreign_unicast_at_25",
    "held_open_age_at_25",
    "same_address_caller_answered",
    "same_address_caller_unanswered",
    "same_address_callee",
)


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def intercom_binary(request, tmp_path_factory):
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    binary = tmp_path_factory.mktemp("intercom-call") / "intercom-call"
    build = subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
            str(NATIVE / "test/intercom_call_test.c"), str(agent_archive(sanitize=request.param)),
            "-pthread", "-ldl", "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stderr
    return binary


@pytest.mark.parametrize("case", CASES)
def test_intercom_call(intercom_binary, case):
    result = subprocess.run([str(intercom_binary), case], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == f"ok {case}"

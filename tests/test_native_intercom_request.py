"""Intercom request continuations against a pipe-backed fake bus, with no network."""

import subprocess

import pytest
from native_build import NATIVE, agent_archive


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def binary(request, tmp_path_factory):
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    path = tmp_path_factory.mktemp("intercom-request") / "test"
    subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-pedantic",
            "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
            str(NATIVE / "test/intercom_request_test.c"), str(agent_archive(sanitize=request.param)),
            "-Wl,--wrap=c300x_openwebnet_execute,--wrap=c300x_http_send_json,--wrap=c300x_station_own_where",
            "-Wl,--wrap=c300x_inventory_has",
            "-pthread", "-ldl", "-o", str(path),
        ],
        check=True, timeout=120,
    )
    return path


@pytest.mark.parametrize("case", [
    "initial_calling", "newer_idle", "hangup_overlap_ack", "hangup_overlap_nack", "hangup_abandoned",
    "hangup_behind_waiter", "hangup_during_start", "hangup_door_priority",
    "foreign_open_does_not_grant_hangup",
])
def test_intercom_request(binary, case, tmp_path):
    subprocess.run([binary, case], cwd=tmp_path, check=True, timeout=10)

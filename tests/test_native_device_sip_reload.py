"""Notify only the one ready worker of the registrar program, found without a pid file."""

import select
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def binaries(tmp_path_factory, request):
    root = tmp_path_factory.mktemp("registrar")
    exe, other = root / "registrar-fixture", root / "other-fixture"
    subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
         *(["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []),
         f'-DC300X_FLEXISIP_EXE="{exe}"',
         str(NATIVE / "src/device_sip_reload.c"), str(NATIVE / "test/device_sip_reload_test.c"), "-o", str(exe)],
        check=True, timeout=30,
    )
    shutil.copy2(exe, other)
    return exe, other


@contextmanager
def registrar(exe, *mode):
    with subprocess.Popen([exe, *mode], stdout=subprocess.PIPE, bufsize=0) as process:
        try:
            assert select.select([process.stdout], [], [], 4)[0] and process.stdout.read(1) == b"!"
            yield process
        finally:
            process.kill()
            process.wait(timeout=4)


def notify(exe):
    return subprocess.run([exe, "reload"], check=False, timeout=4).returncode


def quiet(process):
    return process.poll() is None and not select.select([process.stdout], [], [], .1)[0]


def test_worker_under_its_watchdog_once(binaries):
    exe, _ = binaries
    with registrar(exe, "worker") as target:
        assert notify(exe) == 0
        assert select.select([target.stdout], [], [], 4)[0] and target.stdout.read(1) == b"R"
        assert quiet(target)
    assert notify(exe) == 1


def test_process_without_registrar_parent_is_not_the_worker(binaries):
    exe, _ = binaries
    with registrar(exe, "alone") as target:
        assert notify(exe) == 1
        assert quiet(target)


def test_other_program_or_deaf_worker(binaries):
    exe, other = binaries
    for binary, mode in ((other, "worker"), (exe, "deaf-worker")):
        with registrar(binary, mode) as target:
            assert notify(exe) == 1
            assert quiet(target)


def test_two_workers_are_refused(binaries):
    exe, _ = binaries
    with registrar(exe, "worker") as first, registrar(exe, "worker") as second:
        assert notify(exe) == 1
        assert quiet(first) and quiet(second)


def test_other_program_under_the_registrar_is_not_the_worker(binaries):
    exe, other = binaries
    with registrar(exe, "foster", str(other)) as target:
        assert notify(exe) == 1
        assert quiet(target)

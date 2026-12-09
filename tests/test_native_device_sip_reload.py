"""Notify only the exact, ready Flexisip test process named by its pidfile."""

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
    exe, other, pidfile = root / "registrar-fixture", root / "other-fixture", root / "flexisip.pid"
    subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_POSIX_C_SOURCE=200809L",
         *(["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []),
         f'-DC300X_FLEXISIP_EXE="{exe}"', f'-DC300X_FLEXISIP_PIDFILE="{pidfile}"',
         str(NATIVE / "src/device_sip_reload.c"), str(NATIVE / "test/device_sip_reload_test.c"), "-o", str(exe)],
        check=True, timeout=30,
    )
    shutil.copy2(exe, other)
    return exe, other, pidfile


@contextmanager
def worker(exe, mode):
    with subprocess.Popen([exe, mode], stdout=subprocess.PIPE, bufsize=0) as process:
        try:
            assert select.select([process.stdout], [], [], 4)[0] and process.stdout.read(1) == b"!"
            yield process
        finally:
            process.terminate()
            process.wait(timeout=4)


def notify(exe):
    return subprocess.run([exe, "reload"], check=False, timeout=4).returncode


def test_exact_worker_once(binaries):
    exe, _, pidfile = binaries
    with worker(exe, "ready") as target:
        pidfile.write_text(f"{target.pid}\n")
        assert notify(exe) == 0
        assert select.select([target.stdout], [], [], 4)[0] and target.stdout.read(1) == b"R"
        assert not select.select([target.stdout], [], [], .1)[0]
    assert notify(exe) == 1


def test_wrong_or_unready_process(binaries):
    exe, other, pidfile = binaries
    for binary, mode in ((other, "ready"), (exe, "not-ready")):
        with worker(binary, mode) as target:
            pidfile.write_text(str(target.pid))
            assert notify(exe) == 1
            assert target.poll() is None and not select.select([target.stdout], [], [], .1)[0]


def test_bad_pidfile_never_notifies(binaries):
    exe, _, pidfile = binaries
    with worker(exe, "ready") as target:
        pid = str(target.pid).encode()
        pidfile.unlink(missing_ok=True)
        assert notify(exe) == 1
        for value in (b"0", b"1", b"-1", b"9999999999999", b"", pid + b"\x00bad", pid + b"\n2\n"):
            pidfile.write_bytes(value)
            assert notify(exe) == 1
        alternate = pidfile.with_suffix(".other")
        alternate.write_bytes(pid)
        pidfile.unlink()
        pidfile.symlink_to(alternate)
        try:
            assert notify(exe) == 1
        finally:
            pidfile.unlink()
        assert not select.select([target.stdout], [], [], .1)[0]

"""C100X must never enter the incompatible C300X speaker lifecycle."""

import base64
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest
from native_build import station_agent
from test_native_announce import Lab, wav
from test_native_announce import lab as lab


@pytest.fixture(scope="module")
def binary() -> Path:
    return station_agent("C100X", "1.5.8", markers=("BtClass100",))


def test_foreign_c300x_tools_do_not_advertise_c100x_speaker_support(lab: Lab) -> None:
    # All C300X tools/profile are executable/readable in this lab. Presence
    # must not substitute for a compatible backend on the detected model.
    assert lab.call()["supported"] is False
    for action, payload in (
        ("/audio", {"offset": 0, "data": base64.b64encode(wav()).decode()}),
        ("/actions/play", {"volume": 25}),
    ):
        assert lab.call(action, payload, status=409)["error"] == "announcement_unsupported"
    assert lab.log() == []


def test_leftover_upload_never_runs_c300x_cleanup_on_c100x(lab: Lab) -> None:
    assert lab.process is not None
    lab.process.terminate()
    lab.process.wait(timeout=5)
    # Match stock C100X: missing old DSP tool means unsupported even before
    # the model guard, but startup recovery used to bypass that capability.
    (lab.dir / "zl-tool").unlink()
    (lab.dir / "announce.wav").write_bytes(wav())
    lab.restart()
    assert lab.call()["supported"] is False
    assert not (lab.dir / "announce.wav").exists()
    # Let the former deferred cleanup complete, avoiding an orphan on the
    # intentionally failing baseline run as well as checking its writes.
    time.sleep(6.5)
    assert lab.log() == []
    assert lab.call()["busy"] is False
    lab.process.terminate()
    lab.process.wait(timeout=5)
    assert lab.log() == []


@pytest.mark.parametrize("worker_name", ["c300x-announce", "c300x-announce-off"])
def test_unsupported_model_does_not_kill_legacy_worker_groups(lab: Lab, worker_name: str) -> None:
    assert lab.process is not None
    lab.process.terminate()
    lab.process.wait(timeout=5)
    # This resembles an older agent worker, but its descendants are unknown
    # to the new backend. The unsupported model must not claim ownership.
    remnant = subprocess.Popen(
        ["/bin/sh", "-c", 'printf "ready\\n"; sleep 60 & wait', worker_name,
         str(lab.dir / "announce.wav"), "0", "85"],
        start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        assert remnant.stdout is not None
        assert remnant.stdout.readline() == b"ready\n"
        lab.restart()
        assert lab.call()["supported"] is False
        assert remnant.poll() is None
        assert lab.log() == []
        lab.process.terminate()
        lab.process.wait(timeout=5)
        assert remnant.poll() is None
    finally:
        if remnant.poll() is None:
            os.killpg(remnant.pid, signal.SIGTERM)
        remnant.communicate(timeout=5)

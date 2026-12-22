"""The agent switches the codec files of the station, with isolated copies of them."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import custom_host_agent
from test_native_audio_level import STUB

STACK = "<config><enable_speex>1</enable_speex></config>\n"
LINPHONE = (
    "[sound]\nrtp_ptnum=110\nrtp_map=speex/8000/1\n"
    "[audio_codec_0]\nmime=PCMU\nrate=8000\nenabled=0\n"
    "[audio_codec_1]\nmime=speex\nrate=8000\nenabled=1\n"
)


@pytest.fixture(scope="module")
def codec_binary() -> Path:
    return custom_host_agent((f'STOCK_HOOK_SHA256="{hashlib.sha256(STUB).hexdigest()}"',))


@pytest.fixture
def device(tmp_path: Path, codec_binary: Path) -> dict[str, str]:
    agent = tmp_path / "agent"
    agent.mkdir()
    shutil.copy2(codec_binary, agent / "c300x-agent-native")
    env = {**os.environ, "C300X_AGENT_DIR": str(agent), "C300X_OVERLAY_EMULATE": "1",
           "C300X_OVERLAY_RUN": str(tmp_path / "overlay-run")}
    for key, (name, content) in {
        "C300X_AUDIO_STACK_OPEN": ("stack.xml", STACK),
        "C300X_AUDIO_LINPHONE_CONF": ("linphone.conf", LINPHONE),
        "C300X_AUDIO_STATE_HOOK": ("Audio_State.sh", STUB.decode()),
    }.items():
        path = tmp_path / name
        path.write_text(content)
        env[key] = str(path)
    return env


def _cli(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(Path(env["C300X_AGENT_DIR"]) / "c300x-agent-native"), *args],
        env=env, capture_output=True, text=True, timeout=10,
    )


def _set_pcmu_config(env: dict[str, str]) -> None:
    """Switch the codec config to PCMU. The drain patch is gone, so this only
    rewrites stack_open.xml and linphone.conf; the daemon is never touched."""

    result = _cli(env, "--audio-codec", "apply")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["state"] == "pcmu"


PCMU_STACK = "<config><enable_speex>0</enable_speex></config>\n"
PCMU_LINPHONE = (
    "[sound]\nrtp_ptnum=0\nrtp_map=PCMU/8000/1\n"
    "[audio_codec_0]\nmime=PCMU\nrate=8000\nenabled=1\n"
    "[audio_codec_1]\nmime=speex\nrate=8000\nenabled=0\n"
    "[audio_codec_2]\nmime=speex\nrate=16000\nenabled=0\n"
)


def test_firmware_3_switches_to_speex_and_back(device: dict[str, str]) -> None:
    # Firmware 3.0.6 comes with PCMU.
    stack, linphone = Path(device["C300X_AUDIO_STACK_OPEN"]), Path(device["C300X_AUDIO_LINPHONE_CONF"])
    stack.write_text(PCMU_STACK)
    linphone.write_text(PCMU_LINPHONE)
    result = _cli(device, "--audio-codec", "restore")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["state"] == "speex"
    assert stack.read_text() == PCMU_STACK.replace("<enable_speex>0", "<enable_speex>1")
    assert linphone.read_text() == (
        "[sound]\nrtp_ptnum=110\nrtp_map=speex/8000/1\n"
        "[audio_codec_0]\nmime=PCMU\nrate=8000\nenabled=0\n"
        "[audio_codec_1]\nmime=speex\nrate=8000\nenabled=1\n"
        "[audio_codec_2]\nmime=speex\nrate=16000\nenabled=0\n"
    )
    _set_pcmu_config(device)
    assert (stack.read_text(), linphone.read_text()) == (PCMU_STACK, PCMU_LINPHONE)
    assert not list((Path(device["C300X_AGENT_DIR"]) / "overlay").glob("*.overlay"))


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write a read-only directory")
@pytest.mark.parametrize("first,then", [("apply", "restore"), ("restore", "apply")])
def test_a_failed_second_write_leaves_both_files_as_they_were(
    device: dict[str, str], tmp_path: Path, first: str, then: str,
) -> None:
    # Firmware 1.7.19/2.0.2 (Speex) and 3.0.6 (PCMU): switch once, then back
    # towards the original codec with linphone.conf that cannot be written.
    stack = Path(device["C300X_AUDIO_STACK_OPEN"])
    folder = tmp_path / "linphone-folder"
    folder.mkdir()
    linphone = folder / "linphone.conf"
    if first == "restore":
        stack.write_text(PCMU_STACK)
        linphone.write_text(PCMU_LINPHONE)
    else:
        linphone.write_text(LINPHONE)
    device["C300X_AUDIO_LINPHONE_CONF"] = str(linphone)
    assert _cli(device, "--audio-codec", first).returncode == 0
    before = (stack.read_text(), linphone.read_text())
    folder.chmod(0o555)
    try:
        result = _cli(device, "--audio-codec", then)
    finally:
        folder.chmod(0o755)

    assert result.returncode != 0
    assert (stack.read_text(), linphone.read_text()) == before

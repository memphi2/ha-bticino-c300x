"""The call routing patch: the running program is known by its content."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]


class Lab:
    def __init__(self, folder: Path, binary: Path, name: str) -> None:
        self.binary = binary
        self.target = folder / "bin" / name
        self.target.parent.mkdir()
        self.store = folder / "store"
        self.env = {**os.environ, "C300X_OVERLAY_EMULATE": "1", "C300X_OVERLAY_RUN": str(folder / "run"),
                    "C300X_OVERLAY_STORE": str(self.store)}

    def run(self, action: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(self.binary), str(self.target.parent), action], env=self.env,
                              capture_output=True, text=True, timeout=20, check=False)

    def ok(self, action: str) -> str:
        result = self.run(action)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def kept(self) -> list[Path]:
        return list(self.store.glob("*.overlay"))


def build_probe(folder, *flags):
    binary = folder / "probe"
    result = subprocess.run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE", *flags,
        str(ROOT / "native_agent/test/device_routing_apply_identity_test.c"),
        str(agent_archive()), "-pthread", "-ldl", "-o", str(binary),
    ], capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr
    return binary


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    return build_probe(tmp_path_factory.mktemp("routing"))


@pytest.fixture
def lab(tmp_path, program):
    name = subprocess.check_output([program, "name"], text=True, timeout=5).strip()
    return Lab(tmp_path, program, name)


def test_unknown_display_channel_program_is_left_alone(lab):
    original = bytes(1024)
    lab.target.write_bytes(original)
    for action in ("channel-on", "channel-off"):
        result = lab.run(action)
        assert result.returncode and "not_supported" in result.stdout
        assert lab.target.read_bytes() == original and not lab.kept()


def test_the_running_program_is_compared_by_its_content(lab):
    """The kernel no longer names a running program by its path once another file lies over it."""
    shutil.copy2(lab.binary, lab.target)
    stock = lab.target.read_bytes()
    lab.env["TEST_STOCK_SHA256"] = hashlib.sha256(stock).hexdigest()
    with subprocess.Popen([lab.target], stdin=subprocess.PIPE) as process:
        try:
            assert "running=1" in lab.run("status").stdout
            # The same content in another file is as good.
            lab.target.unlink()
            lab.target.write_bytes(stock)
            assert "running=1" in lab.run("status").stdout
            lab.target.write_bytes(stock[:-1] + bytes([stock[-1] ^ 1]))
            assert "running=-1" in lab.run("status").stdout
            # A program the agent does not know, which only has the same size.
            del lab.env["TEST_STOCK_SHA256"]
            assert "running=0" in lab.run("status").stdout
        finally:
            process.terminate()
    assert "running=0" in lab.run("status").stdout


@pytest.fixture
def channel_lab(tmp_path, program):
    """A program that runs here, with the channel's four bytes near its end."""
    off, on = bytes.fromhex("3a00000a"), bytes.fromhex("00f020e3")
    head, tail = program.read_bytes(), b"tail"
    stock, active = head + off + tail, head + on + tail
    hashes = [hashlib.sha256(data).hexdigest() for data in (stock, active)]
    folder = tmp_path / "channel"
    folder.mkdir()
    probe = build_probe(folder, "-DC300X_DISPLAY_CHANNEL_TEST_PROFILES="
                        f'{{{len(head)}, 0x3a, {{"{hashes[0]}", "{hashes[1]}"}}}},')
    lab = Lab(folder, probe, subprocess.check_output([probe, "name"], text=True, timeout=5).strip())
    lab.env["TEST_STOCK_SHA256"] = hashes[0]
    lab.target.write_bytes(stock)
    lab.target.chmod(0o755)
    return lab, stock, active


def test_the_video_channel_is_switched_and_given_back_whole(channel_lab):
    lab, stock, active = channel_lab
    for _ in range(2):
        lab.ok("channel-on")
        assert lab.target.read_bytes() == active
        assert lab.kept()
    lab.ok("channel-off")
    assert lab.target.read_bytes() == stock
    assert not lab.kept()


def test_a_running_program_from_before_a_channel_change_is_seen(channel_lab):
    """Otherwise nothing says that the station still needs a restart."""
    lab, stock, _active = channel_lab
    lab.ok("channel-on")
    running = lab.target.with_name("running")
    shutil.copy2(lab.target, running)
    with subprocess.Popen([running], stdin=subprocess.PIPE) as process:
        try:
            assert "running=1 channel=active" in lab.run("status").stdout
            lab.ok("channel-off")
            assert "running=-1 channel=unconfirmed" in lab.run("status").stdout
        finally:
            process.terminate()

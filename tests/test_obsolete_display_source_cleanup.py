"""The shell installer's cleanup removes only an exact regular source file."""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _cleanup(remote_dir):
    line = next(line for line in (ROOT / "scripts/install_c300x_device.sh").read_text().splitlines()
                if line.startswith('ssh_cmd "if [ -L ') and "C300XEnergyDistribution.qml" in line)
    return subprocess.run(
        ["bash", "-s", "--", str(remote_dir)],
        input='REMOTE_DIR=$1\nssh_cmd() { sh -c "$1"; }\n' + line,
        capture_output=True, text=True, timeout=5,
    )


def test_only_exact_old_source_removed_and_idempotent(tmp_path):
    qml = tmp_path / "custom agent/qml"
    qml.mkdir(parents=True)
    old = qml / "C300XEnergyDistribution.qml"
    old.write_text("old distribution")
    for name in ("HomePage.qml", "MemoPage.qml", "user.qml", "C300XEnergyDistribution.qml.user"):
        (qml / name).write_text("keep")
    for _ in range(2):
        result = _cleanup(qml.parent)
        assert result.returncode == 0, result.stderr
        assert not old.exists()
    assert {path.name: path.read_text() for path in qml.iterdir()} == dict.fromkeys(
        ("HomePage.qml", "MemoPage.qml", "user.qml", "C300XEnergyDistribution.qml.user"), "keep"
    )


@pytest.mark.parametrize("kind", ["symlink", "dangling", "directory", "parent-symlink"])
def test_unsafe_cleanup_targets_refused_without_following(tmp_path, kind):
    agent = tmp_path / "agent"
    qml = agent / "qml"
    qml.mkdir(parents=True)
    old = qml / "C300XEnergyDistribution.qml"
    victim = tmp_path / "stock.qml"
    victim.write_text("keep stock")
    if kind == "directory":
        old.mkdir()
    elif kind == "parent-symlink":
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / old.name).write_text("keep outside")
        qml.rmdir()
        qml.symlink_to(outside, target_is_directory=True)
    else:
        old.symlink_to(victim if kind == "symlink" else tmp_path / "missing")
    result = _cleanup(agent)
    assert result.returncode != 0
    assert victim.read_text() == "keep stock"
    if kind == "parent-symlink":
        assert old.read_text() == "keep outside"
    elif kind == "directory":
        assert old.is_dir()
    else:
        assert old.is_symlink()

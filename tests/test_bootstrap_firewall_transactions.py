"""Exercise bootstrap firewall transactions without touching a device or firewall."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from native_build import default_host_agent
from test_native_self_test_firewall import _block as route_block

SCRIPT = Path(__file__).resolve().parents[1] / "native_agent/scripts/bootstrap_firewall.sh"
AGENT: dict[str, Path] = {}
ORIGINAL = "#!/bin/sh\n# Firmware rules\niptables -P INPUT DROP\n"


@pytest.fixture(scope="module", autouse=True)
def agent(tmp_path_factory: pytest.TempPathFactory) -> Path:
    AGENT["binary"] = default_host_agent(tmp_path_factory)
    return AGENT["binary"]


def _agent(tmp_path: Path) -> Path:
    folder = tmp_path / "agent"
    folder.mkdir(exist_ok=True)
    if not (folder / "c300x-agent-native").exists():
        shutil.copy2(AGENT["binary"], folder / "c300x-agent-native")
    return folder


def _env(tmp_path: Path, **env: str) -> dict[str, str]:
    # A stand-in iptables records each call; -C finds no rule, -A adds it.
    tools = tmp_path / "tools"
    tools.mkdir(exist_ok=True)
    iptables = tools / "iptables"
    iptables.write_text('#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$IPTABLES_LOG"\n[ "$1" = "-A" ]\n')
    iptables.chmod(0o755)
    return {
        **os.environ,
        "C300X_IPTABLES": str(tmp_path / "iptables"),
        "C300X_AGENT_DIR": str(_agent(tmp_path)),
        "C300X_OVERLAY_EMULATE": "1",
        "C300X_OVERLAY_RUN": str(tmp_path / "overlay-run"),
        "C300X_FIREWALL_RUNTIME_PATH": f"{tools}:/bin:/usr/bin",
        "C300X_API_PORT": "8089",
        "IPTABLES_LOG": str(tmp_path / "iptables.log"),
        **env,
    }


def _run(
    tmp_path: Path, prelude: str = "", shell: list[str] | None = None, **env: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        shell or ["/bin/sh"],
        input=prelude + SCRIPT.read_text(encoding="utf-8"),
        text=True,
        capture_output=True,
        check=False,
        env=_env(tmp_path, **env),
    )


def _live(tmp_path: Path) -> Path:
    path = tmp_path / "iptables"
    path.write_text(ORIGINAL, encoding="utf-8")
    path.chmod(0o750)
    return path


@pytest.mark.parametrize(("enabled", "want_media"), [(None, True), ("0", False), ("1", True)])
def test_bootstrap_media_policy_matches_live_and_persistent_rules(tmp_path, enabled, want_media):
    # The policy is the same on every model: the script never asks which one it runs on.
    path = _live(tmp_path)
    env = {"C300X_RTSP_PORT": "7654"}
    if enabled is not None:
        env["C300X_VIDEO_ENABLED"] = enabled
    result = _run(tmp_path, **env)
    assert result.returncode == 0, result.stderr
    for rules in (path.read_text(), (tmp_path / "iptables.log").read_text()):
        assert "-A INPUT -p tcp --dport 8089" in rules
        for port in ("tcp --dport 7654", "udp --dport 40004"):
            assert (port in rules) is want_media


def _patches(tmp_path: Path) -> list[Path]:
    return list((tmp_path / "agent/overlay").glob("*.overlay"))


def test_the_block_is_laid_over_and_the_original_stays(tmp_path: Path) -> None:
    live = _live(tmp_path)
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "changed_files=1\n"
    assert live.read_text().startswith(ORIGINAL) and "--dport 8089" in live.read_text()
    assert stat.S_IMODE(live.stat().st_mode) == 0o750
    stock, = (tmp_path / "overlay-run/stock").iterdir()
    assert stock.read_text() == ORIGINAL and len(_patches(tmp_path)) == 1
    assert _run(tmp_path).stdout == "changed_files=0\n"
    # Another port: made from the original again, never from the laid over script.
    assert _run(tmp_path, C300X_API_PORT="8090").stdout == "changed_files=1\n"
    assert "8090" in live.read_text() and "8089" not in live.read_text()


@pytest.mark.parametrize("video", [True, False])
def test_the_installed_block_is_the_one_the_firewall_route_writes(tmp_path: Path, video: bool) -> None:
    """The firewall switch after an SSH installation finds its own block and writes nothing again."""
    live = _live(tmp_path)
    result = _run(tmp_path, C300X_API_PORT="8091", C300X_VIDEO_ENABLED=str(int(video)))
    assert result.stdout == "changed_files=1\n", result.stderr
    # As firewall_routes.c lays it over the original (test_native_firewall_routes_golden).
    assert live.read_text() == ORIGINAL + "\n" + route_block(video=video)
    # The route's own code finds nothing to change.
    agent = _agent(tmp_path) / "c300x-agent-native"
    again = subprocess.run([str(agent), "--firewall-bootstrap", str(live), "8091", "6554", str(int(video))],
                           env=_env(tmp_path), capture_output=True, text=True, timeout=30, check=False)
    assert (again.returncode, again.stdout) == (0, "changed_files=0\n"), again.stderr
    assert len(_patches(tmp_path)) == 1


@pytest.mark.parametrize("arguments", [["0", "6554", "1"], ["8089", "x", "1"], ["8089", "6554", "2"], ["8089"]])
def test_wrong_arguments_change_nothing(tmp_path: Path, arguments: list[str]) -> None:
    live = _live(tmp_path)
    agent = _agent(tmp_path) / "c300x-agent-native"
    result = subprocess.run([str(agent), "--firewall-bootstrap", str(live), *arguments],
                            env=_env(tmp_path), capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 2 and live.read_text() == ORIGINAL
    assert not (tmp_path / "iptables.log").exists()


def test_a_patch_that_cannot_be_kept_leaves_the_hook_alone(tmp_path: Path) -> None:
    live = _live(tmp_path)
    (_agent(tmp_path) / "overlay").write_text("in the way\n")
    result = _run(tmp_path)
    assert result.returncode != 0
    assert live.read_text() == ORIGINAL
    assert not (tmp_path / "iptables.log").exists()


def test_missing_hook_fails_and_opens_nothing(tmp_path: Path) -> None:
    # Every supported firmware has the boot hook; the installer skips the
    # bootstrap where it is missing.
    result = _run(tmp_path)

    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == "firewall: missing\n"
    assert not (tmp_path / "iptables").exists()
    assert not _patches(tmp_path)
    assert not (tmp_path / "iptables.log").exists()


def test_a_hook_that_is_no_regular_file_still_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "iptables").mkdir()

    result = _run(tmp_path)

    assert result.returncode != 0
    assert not (tmp_path / "iptables.log").exists()


def writes_the_same_block(tmp_path, shell, tools=""):
    """A second run of the shell changes nothing and its block is the reference block."""
    live = _live(tmp_path)
    result = _run(tmp_path, tools, shell=shell)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "changed_files=1\n"
    station = live.read_text()
    assert _run(tmp_path, tools, shell=shell).stdout == "changed_files=0\n"
    other = tmp_path / "other"
    other.mkdir()
    reference = _live(other)
    assert _run(other).returncode == 0
    assert station == reference.read_text()


def test_the_shell_writes_the_same_block(tmp_path):
    writes_the_same_block(tmp_path, ["/bin/sh"])

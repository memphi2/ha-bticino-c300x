"""The overlay of patches as the display script and the agent see it in a test.

Bind mounts need rights a test run does not have: the agent then only swaps
the file or folder (C300X_OVERLAY_EMULATE). `folder` stands for the station's
data partition and tmpfs together.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

from native_build import _factory, default_host_agent


def overlay_env(folder: Path) -> dict[str, str]:
    agent = str(default_host_agent(_factory()))
    return {
        "C300X_QML_AGENT_BIN": agent,
        "C300X_OVERLAY_EMULATE": "1",
        "C300X_OVERLAY_RUN": str(folder / "run"),
        "C300X_OVERLAY_STORE": str(folder / "store"),
    }


def profiled_agent(folder: Path, profile: str, agent: str | None = None) -> str:
    """The agent as the display script sees it on a station of this profile.

    The agent's own reading of the station (model file and display markers) is
    tests/test_native_device_identity.py; here it answers --device-profile with
    `profile` ("C300X ok qt4_ondisk") and runs every other request itself.
    """
    real = agent or str(default_host_agent(_factory()))
    path = folder / f"agent-{profile.replace(' ', '-')}"
    path.write_text(f'#!/bin/sh\n[ "$*" = --device-profile ] && exec echo "{profile}"\nexec "{real}" "$@"\n')
    path.chmod(0o755)
    return str(path)


def kept(folder: Path) -> list[Path]:
    """The patches that the next boot lays over."""
    return sorted((folder / "store").glob("*.overlay"))


def stock(folder: Path, target: Path) -> Path:
    """Where the original of a patched file or folder is while the patch lies over it."""
    found = [path for path in (folder / "run/stock").glob(f"*{target.name}*") if os.path.lexists(path)]
    return found[0] if found else target


def snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    """Content and mode of every file below a folder."""
    return {str(path.relative_to(root)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
            for path in root.rglob("*") if path.is_file()}


def startup_env(tmp_path: Path, *, succeeds_on: int = 2) -> tuple[dict[str, str], Path]:
    """A display that runs only after its n-th restart; each restart keeps a copy of its files."""

    commands = tmp_path / "startup-commands"
    commands.mkdir()
    observations = tmp_path / "startup-observations"
    observations.mkdir()
    scripts = {
        "killall": '#!/bin/sh\nset -eu\n'
        'count=0\n[ ! -f "$C300X_TEST_OBSERVATIONS/count" ] || '
        'count=$(cat "$C300X_TEST_OBSERVATIONS/count")\n'
        'count=$((count + 1))\n'
        'printf "%s" "$count" > "$C300X_TEST_OBSERVATIONS/count"\n'
        'cp -Rp "$C300X_QML_GUI_DIR" "$C300X_TEST_OBSERVATIONS/$count"\n',
        "pidof": '#!/bin/sh\n'
        '[ -f "$C300X_TEST_OBSERVATIONS/count" ] && '
        '[ "$(cat "$C300X_TEST_OBSERVATIONS/count")" = "$C300X_TEST_SUCCEEDS_ON" ]\n',
    }
    for name, content in scripts.items():
        path = commands / name
        path.write_text(content)
        path.chmod(0o700)
    return {
        "PATH": str(commands) + os.pathsep + os.environ["PATH"],
        "C300X_TEST_OBSERVATIONS": str(observations),
        "C300X_TEST_SUCCEEDS_ON": str(succeeds_on),
        "C300X_QML_RELOAD_GUI": "1",
        "C300X_QML_GUI_RELOAD_DELAY_SECONDS": "0",
        "C300X_QML_GUI_WRAPPER": str(tmp_path / "missing-wrapper"),
    }, observations


def power_off(env: dict[str, str], *targets: Path) -> None:
    """The mounts and the tmpfs are gone; the root file system has its originals."""
    for target in targets:
        original = Path(subprocess.run([env["C300X_QML_AGENT_BIN"], "--overlay", "stock", str(target)], env=env,
                                       capture_output=True, text=True, timeout=30, check=True).stdout.strip())
        if original != target:
            shutil.rmtree(target) if target.is_dir() else target.unlink()
            original.rename(target)
    shutil.rmtree(env["C300X_OVERLAY_RUN"], ignore_errors=True)

"""The swipe threshold of the Qt 4 display: a library the start script preloads sets it to 16 pixels."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from native_build import NATIVE, default_host_build

PRELOAD = NATIVE / "preload/swipe_threshold.c"
STAND_IN = NATIVE / "test/swipe_threshold_test.c"
FLAGS = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE"]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The library, a stand-in for Qt's GUI library and a display program linked against it."""
    out = tmp_path_factory.mktemp("swipe-threshold")
    paths = {"library": out / "swipe.so", "qt": out / "libQtGuiE.so.4", "display": out / "display"}
    for command in (
        ["gcc", *FLAGS, "-fPIC", "-shared", str(PRELOAD), "-o", str(paths["library"]), "-ldl"],
        ["gcc", *FLAGS, "-DQT_STUB", "-fPIC", "-shared", "-Wl,-soname,libQtGuiE.so.4", str(STAND_IN),
         "-o", str(paths["qt"])],
        ["gcc", *FLAGS, str(STAND_IN), str(paths["qt"]), f"-Wl,-rpath,{out}", "-o", str(paths["display"])],
    ):
        subprocess.run(command, check=True, capture_output=True, text=True)
    return paths


def _run(program: list[str], library: Path | None) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key != "LD_PRELOAD"}
    if library is not None:
        env["LD_PRELOAD"] = str(library)
    return subprocess.run(program, capture_output=True, text=True, env=env, timeout=30, check=False)


def test_the_display_program_gets_a_threshold_of_16_pixels(built: dict[str, Path]) -> None:
    assert _run([str(built["display"])], None).stdout == "4\n"
    result = _run([str(built["display"])], built["library"])
    assert (result.returncode, result.stdout, result.stderr) == (0, "16\n", "")


def test_a_program_without_qt_runs_as_without_the_library(built: dict[str, Path]) -> None:
    """Programs the display program starts inherit the variable."""
    result = _run(["sh", "-c", "echo ran"], built["library"])
    assert (result.returncode, result.stdout, result.stderr) == (0, "ran\n", "")


@pytest.fixture(scope="module")
def agent(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    build = default_host_build(tmp_path_factory)
    return build / "host/c300x-agent-native", build / "host/c300x-swipe-threshold.so"


def test_the_agent_writes_the_library_it_carries_once(agent: tuple[Path, Path], tmp_path: Path) -> None:
    program, library = agent
    target = tmp_path / "c300x-swipe-threshold.so"
    first = subprocess.run([str(program), "--display-touch", "library", str(target)],
                           capture_output=True, text=True, timeout=30, check=False)
    assert (first.returncode, first.stdout) == (0, '{"ok":true,"changed":true}\n')
    assert target.read_bytes() == library.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o644
    inode = target.stat().st_ino
    again = subprocess.run([str(program), "--display-touch", "library", str(target)],
                           capture_output=True, text=True, timeout=30, check=False)
    assert (again.returncode, again.stdout) == (0, '{"ok":true,"changed":false}\n')
    assert target.stat().st_ino == inode


@pytest.mark.parametrize("arguments", [[], ["library"], ["status"], ["apply"], ["library", "a", "b"]])
def test_the_agent_takes_only_a_library_path(agent: tuple[Path, Path], arguments: list[str]) -> None:
    result = subprocess.run([str(agent[0]), "--display-touch", *arguments],
                            capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 2 and result.stdout == ""


def test_a_library_that_cannot_be_written_is_reported(agent: tuple[Path, Path], tmp_path: Path) -> None:
    result = subprocess.run([str(agent[0]), "--display-touch", "library", str(tmp_path / "missing/lib.so")],
                            capture_output=True, text=True, timeout=30, check=False)
    assert (result.returncode, result.stdout) == (1, '{"ok":false,"error":"library_not_written"}\n')

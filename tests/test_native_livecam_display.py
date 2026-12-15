"""Live camera view: the player's pipe and the display plane's fail-safes."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest
from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
SCREEN = 800 * 480 * 4
# The station's decoder: takes the video from its input until that ends.
PLAYER = """#!/bin/sh
echo $$ > "$LAB/player.pid"
echo "$1" > "$LAB/player.fb"
cat > "$LAB/played"
echo end > "$LAB/player.end"
"""
# The station's global_alpha tool, as the guard calls it.
ALPHA_TOOL = """#!/bin/sh
echo "tool $*" >> "$LAB/plane.log"
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    directory = tmp_path_factory.mktemp("livecam-display")
    binary, preload = directory / "c300x-livecam-display-test", directory / "fake_livecam_fb.so"
    for command in (
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", str(NATIVE / "test/livecam_display_test.c"), str(agent_archive()),
         "-pthread", "-ldl", "-o", str(binary)],
        ["cc", "-shared", "-fPIC", str(NATIVE / "test/fake_livecam_fb.c"), "-o", str(preload), "-ldl"],
    ):
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
        assert result.returncode == 0, result.stderr
    return binary, preload


@pytest.fixture
def lab(built: tuple[Path, Path], tmp_path: Path) -> dict[str, str]:
    for name, text in (("c300x-livecam-test-player", PLAYER), ("c300x-livecam-test-alpha", ALPHA_TOOL)):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o700)
    (tmp_path / "fb1").write_bytes(b"")
    (tmp_path / "fb0").write_bytes(b"\x7f" * SCREEN)
    (tmp_path / "lcdsink").write_text("0")
    return {**os.environ, "LAB": str(tmp_path), "LD_PRELOAD": str(built[1]),
            "C300X_LIVECAM_PLAYER": str(tmp_path / "c300x-livecam-test-player"),
            "C300X_LIVECAM_ALPHA_TOOL": str(tmp_path / "c300x-livecam-test-alpha"),
            "C300X_LIVECAM_FIFO": str(tmp_path / "video.fifo"),
            "C300X_LIVECAM_GUARD_FIFO": str(tmp_path / "guard.fifo"),
            "C300X_LIVECAM_HIDDEN_FILE": str(tmp_path / "gui-hidden"),
            "C300X_LIVECAM_GUI_FB": str(tmp_path / "fb1"), "C300X_LIVECAM_VIDEO_FB": str(tmp_path / "fb0"),
            "C300X_LIVECAM_LCDSINK": str(tmp_path / "lcdsink")}


def run(built: tuple[Path, Path], lab: dict[str, str], case: str) -> list[str]:
    result = subprocess.run([str(built[0]), case], capture_output=True, text=True, timeout=30, env=lab, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def wait_for(path: Path, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} did not appear"
        time.sleep(0.01)


def unit(kind: int, size: int) -> bytes:
    return b"\0\0\0\1" + bytes([0x60 | kind]) + bytes([0x40 + kind]) * (size - 1)


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/status").read_text().split("State:")[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


def plane_log(lab: dict[str, str]) -> list[str]:
    path = Path(lab["LAB"]) / "plane.log"
    return path.read_text().splitlines() if path.exists() else []


def test_the_player_gets_the_video_from_the_first_key_frame_on(
        built: tuple[Path, Path], lab: dict[str, str]) -> None:
    said = run(built, lab, "play")
    directory = Path(lab["LAB"])

    assert said == ["start=1 again=0", "running=1 key_frames=1 dropped=0 resync=0",
                    "running=0 key_frames=1 dropped=0 resync=0"]
    # The parameter sets, the key frame and the picture after it; the picture
    # before the key frame would only have shown errors.
    assert (directory / "played").read_bytes() == unit(7, 12) + unit(8, 4) + unit(5, 3000) + unit(1, 40)
    assert (directory / "player.fb").read_text().strip() == lab["C300X_LIVECAM_VIDEO_FB"]
    # Stopped: the player is gone at once and its pipe is removed.
    assert not alive(int((directory / "player.pid").read_text()))
    assert not (directory / "player.end").exists()
    assert not (directory / "video.fifo").exists()


def test_a_player_that_falls_behind_loses_pictures_but_never_holds_the_agent(
        built: tuple[Path, Path], lab: dict[str, str]) -> None:
    directory = Path(lab["LAB"])
    (directory / "c300x-livecam-test-player").write_text('#!/bin/sh\necho $$ > "$LAB/player.pid"\nsleep 30\n')

    started = time.monotonic()
    said = run(built, lab, "stall")

    assert time.monotonic() - started < 5
    # Twelve key frames of 200 KiB into a pipe of 1 MiB: five went in whole.
    assert said[1] == "running=1 key_frames=5 dropped=7 resync=1"
    # After a loss, pictures wait for the next key frame; parameter sets go on.
    assert said[2] == "running=1 key_frames=5 dropped=7 resync=1"
    assert not alive(int((directory / "player.pid").read_text()))


def test_a_player_that_ends_by_itself_is_noticed(built: tuple[Path, Path], lab: dict[str, str]) -> None:
    (Path(lab["LAB"]) / "c300x-livecam-test-player").write_text("#!/bin/sh\nexit 3\n")

    assert run(built, lab, "exit")[1] == "running=0 key_frames=0 dropped=0 resync=1"


def test_the_player_ends_when_the_agent_is_gone(built: tuple[Path, Path], lab: dict[str, str]) -> None:
    run(built, lab, "player-left")

    # Nobody holds the pipe's writing end any more: the video simply ends.
    wait_for(Path(lab["LAB"]) / "player.end")


def test_the_gui_is_hidden_only_under_guard_and_shown_again(built: tuple[Path, Path], lab: dict[str, str]) -> None:
    said = run(built, lab, "plane")

    assert said == ["available=1 unarmed_hide=0", "arm=1 again=0 armed=1", "hide=1 hidden=1 marker=1",
                    "seen=1 busy=0", "seen=0", "hidden=0 marker=0 armed=1", "armed=0"]
    # Transparent, then opaque again, both by the agent; the guard that was
    # ended on purpose did nothing.
    assert plane_log(lab) == ["alpha 1 0", "alpha 1 255"]
    assert (Path(lab["LAB"]) / "fb0").read_bytes() == b"\0" * SCREEN
    assert not (Path(lab["LAB"]) / "guard.fifo").exists()


def test_guard_restores_after_failed_show(built, lab):
    run(built, {**lab, "TEST_SHOW_FAILS": "1"}, "plane")
    assert plane_log(lab) == ["alpha 1 0", "tool 1 1 255"]


def test_the_guard_shows_the_gui_when_the_agent_is_gone(built: tuple[Path, Path], lab: dict[str, str]) -> None:
    assert run(built, lab, "plane-left") == ["arm=1", "hide=1"]

    deadline = time.monotonic() + 5
    while plane_log(lab) != ["alpha 1 0", "tool 1 1 255"]:
        assert time.monotonic() < deadline, plane_log(lab)
        time.sleep(0.01)
    # The next agent finds the marker and makes sure once more.
    assert run(built, lab, "recover") == ["marker=0"]
    assert plane_log(lab) == ["alpha 1 0", "tool 1 1 255", "alpha 1 255"]


def test_an_agent_start_without_a_marker_leaves_the_plane_alone(
        built: tuple[Path, Path], lab: dict[str, str]) -> None:
    assert run(built, lab, "recover") == ["marker=0"]
    assert plane_log(lab) == []


def test_a_plane_that_cannot_be_changed_is_not_reported_hidden(
        built: tuple[Path, Path], lab: dict[str, str]) -> None:
    (Path(lab["LAB"]) / "alpha-fails").write_text("")

    said = run(built, lab, "plane")

    assert said[2] == "hide=0 hidden=0 marker=0"
    assert plane_log(lab) == []


def test_a_marker_stays_while_the_plane_cannot_be_set_back(built: tuple[Path, Path], lab: dict[str, str]) -> None:
    directory = Path(lab["LAB"])
    (directory / "gui-hidden").write_text("")
    (directory / "alpha-fails").write_text("")

    assert run(built, lab, "recover") == ["marker=1"]
    (directory / "alpha-fails").unlink()
    assert run(built, lab, "recover") == ["marker=0"]
    assert plane_log(lab) == ["alpha 1 255"]


def test_the_stations_own_video_is_recognised(built: tuple[Path, Path], lab: dict[str, str]) -> None:
    (Path(lab["LAB"]) / "lcdsink").write_text("1")

    assert run(built, lab, "plane")[3] == "seen=1 busy=1"

"""The swipe threshold of the Qt 4 display follows the Display patch through its start script.

The start script laid over with the full Display patch preloads the library the
agent carries into the display program; nothing of the station's display
library is laid over any more.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from native_build import default_host_build
from overlay_lab import kept, stock

from tests.test_qml_patch_gui_in_place import PatchedStation
from tests.test_qml_patch_gui_reload import WRAPPER, _settled, _wait_for
from tests.test_qml_patch_script import RESTORES


class SwipeStation(PatchedStation):
    """A Qt 4 station whose agent notes every call of the display script."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.library = root / "agent/c300x-swipe-threshold.so"
        self.agent_calls = root / "agent-calls"
        real = super().script_env()["C300X_QML_AGENT_BIN"]
        self.agent = root / "agent-logging"
        self.agent.write_text(f'#!/bin/sh\necho "$*" >> "{self.agent_calls}"\nexec "{real}" "$@"\n')
        self.agent.chmod(0o755)

    def script_env(self, *, qt5: bool = False, **env: str) -> dict[str, str]:
        return super().script_env(qt5=qt5, **{"C300X_QML_AGENT_BIN": str(self.agent), **env})

    def ok(self, action: str, **env: str) -> None:
        result = self.run(action, **env)
        assert result.returncode == 0, result.stderr

    def preload_line(self) -> list[str]:
        return [line for line in self.wrapper.read_text().splitlines() if line.startswith("LD_PRELOAD=")]

    def touch_calls(self) -> list[str]:
        calls = self.agent_calls.read_text().splitlines() if self.agent_calls.exists() else []
        return [call for call in calls if call.startswith("--display-touch")]


@pytest.fixture
def station(tmp_path: Path) -> Iterator[SwipeStation]:
    result = SwipeStation(tmp_path)
    yield result
    result.stop_all()


def test_the_display_patch_preloads_the_library_and_takes_it_off_again(
        station: SwipeStation, tmp_path_factory: pytest.TempPathFactory) -> None:
    station.ok("apply", C300X_QML_RELOAD_GUI="0")
    lines = station.preload_line()
    assert lines == [f"LD_PRELOAD='{station.library}'\"${{LD_PRELOAD:+ $LD_PRELOAD}}\" ./bin/gui/BtClass &"]
    built = default_host_build(tmp_path_factory) / "host/c300x-swipe-threshold.so"
    assert station.library.read_bytes() == built.read_bytes()
    # Only the pages and the start script are laid over; no library of the station.
    assert len(kept(station.store)) == 2
    assert all(call.startswith("--display-touch library ") for call in station.touch_calls())

    # Without the full patch the start script stays, for the restart in place, without the library.
    station.ok("restore", C300X_QML_RELOAD_GUI="0")
    assert "c300x_again" in station.wrapper.read_text() and station.preload_line() == []
    station.ok("apply", C300X_QML_RELOAD_GUI="0")
    assert len(station.preload_line()) == 1
    for action in RESTORES:
        station.ok(action, C300X_QML_RELOAD_GUI="0")
    assert station.wrapper.read_text() == WRAPPER and kept(station.store) == []
    assert stock(station.store, station.wrapper).read_text() == WRAPPER


@pytest.mark.parametrize("shell", ["/bin/sh", "/bin/bash"])
def test_the_display_program_starts_with_the_library_ahead_of_the_preloads_it_has(
        station: SwipeStation, shell: str) -> None:
    station.wrapper.write_text(WRAPPER.replace("#!/bin/sh", f"#!{shell}", 1))
    station.ok("apply", C300X_QML_RELOAD_GUI="0")
    other = station.root / "other.so"
    other.write_bytes(station.library.read_bytes())
    station.boot(LD_PRELOAD=str(other))
    starts = [event for event in station.events() if event.startswith("start ")]
    assert len(starts) == 1 and starts[0].split(" ", 2)[2] == f"{station.library} {other}"


def test_a_start_script_without_the_library_brings_it_with_a_restart(station: SwipeStation) -> None:
    """The pages are as wanted, the start script is the station's own: as after the takeover of 3.7.0."""
    station.ok("apply", C300X_QML_RELOAD_GUI="0")
    subprocess.run([str(station.agent), "--overlay", "drop", str(station.wrapper)],
                   env=station.script_env(), check=True)
    station.boot()
    assert station.calls() == []
    station.ok("apply")
    assert len(station.preload_line()) == 1
    assert station.calls() == ["killall BtClass"]
    assert _wait_for(lambda: any(event.startswith(f"start {pid} {station.library}")
                                 for event in station.events() for pid in station.running()))


def test_a_changed_library_brings_the_agents_one_with_a_restart(station: SwipeStation) -> None:
    station.ok("apply", C300X_QML_RELOAD_GUI="0")
    station.library.write_bytes(b"an older library")
    station.boot()
    station.ok("apply")
    assert station.library.read_bytes() != b"an older library"
    assert station.calls() == ["killall BtClass"]


def test_a_display_that_does_not_start_with_the_library_gets_the_start_script_from_before(
        station: SwipeStation) -> None:
    station.ok("apply", C300X_QML_RELOAD_GUI="0")
    station.ok("restore", C300X_QML_RELOAD_GUI="0")
    before = station.wrapper.read_text()
    station.boot()
    # The display program ends at every start with a preloaded library.
    station.crashes.write_text("9")
    result = station.run("apply")
    assert result.returncode == 0, result.stderr
    assert station.wrapper.read_text() == before and station.preload_line() == []
    assert _settled(station)
    assert station.events()[-1].endswith(" plain")

"""Request counts of the display pages, measured on the files as installed.

Each test patches a stand-in skin with the real patch script and then runs the
generated home page functions and the real display libraries in node against a
counting XMLHttpRequest. Nothing here talks to a station.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_qml_patch_script import ROOT, _run_qml_patch, _write_original_gui

HARNESS = ROOT / "tests/qml/display_load.cjs"
LAYOUTS = pytest.mark.parametrize("layout", ["1", "0"], ids=["stock", "side_by_side"])


def _measure(tmp_path: Path, layout: str, scenario: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    gui = tmp_path / "gui"
    gui.mkdir()
    _write_original_gui(gui)
    _run_qml_patch(
        tmp_path, gui, tmp_path / "backup", "apply",
        env_overrides={"C300X_QML_DYNAMIC_HOME_PAGE": layout},
    )
    result = subprocess.run(
        [node, str(HARNESS), str(gui), scenario],
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@LAYOUTS
def test_return_to_home_reads_each_count_once(tmp_path: Path, layout: str) -> None:
    # The vendor TabView calls aboutToShow() and then sets visible; a refresh
    # in both sent each unread read twice and dropped the first answers. The
    # watch tells the page when it stands, and the page reads once then.
    counts = _measure(tmp_path, layout, "home-return")
    assert counts == {
        "handshakes": 1, "messages": 1, "memos": 1, "state": 1, "forwarded": 1, "long_polls": 1,
        "dashboard": 0, "not_modified": 0, "total": 5,
    }


@LAYOUTS
def test_every_page_open_asks_home_assistant_once(tmp_path: Path, layout: str) -> None:
    # Each library kept an event revision of its own, stale whenever the other
    # one had watched: the agent answered such a long poll at once, the page
    # took that for a change and read everything a second time.
    opens = _measure(tmp_path, layout, "page-opens")
    shown = opens.pop("shown")
    assert shown == {"unread": [1, 2], "buttons": [True, True], "alarm_state": "disarmed", "dashboard_pages": 1}
    assert len(opens) == 7
    for name, counts in opens.items():
        assert counts["forwarded"] == 1, name
        assert counts["handshakes"] == 1 and counts["long_polls"] == 1, name
        home = name.endswith("home") or name == "home_first"
        assert (counts["messages"], counts["memos"]) == ((1, 1) if home else (0, 0)), name
        assert counts["total"] == (5 if home else 3), name
    # A dashboard that is opened again asks with the revision it holds.
    assert opens["home_to_dashboard"]["not_modified"] == 0
    assert opens["alarm_to_dashboard"]["not_modified"] == 1


@LAYOUTS
def test_home_page_falls_back_and_reads_again_after_an_outage(tmp_path: Path, layout: str) -> None:
    result = _measure(tmp_path, layout, "home-outage")
    assert result["outage"]["total"] == 0, "a lost long poll is not answered with a request"
    assert result["during"] == {"unread": [-1, -1], "retry": [True, 1000]}
    assert result["back"]["total"] == 5 and result["back"]["forwarded"] == 1
    assert result["unread"] == [1, 2]


@LAYOUTS
def test_home_page_sleeps_through_dashboard_events(tmp_path: Path, layout: str) -> None:
    # Home Assistant reports every change of a dashboard entity. The home page
    # shows none of that, and used to answer each report with a new long poll.
    result = _measure(tmp_path, layout, "idle-events")
    home = result["home"]
    assert (home["total"], home["woken"], home["waiting"]) == (0, 0, 1)
    # The pages that show these entities still read once per report.
    for name in ("dashboard", "alarm"):
        assert (result[name]["forwarded"], result[name]["long_polls"], result[name]["woken"]) == (100, 100, 100)
    # Its own topic reaches the home page after a hundred foreign ones.
    own = result["home_own"]
    assert (own["messages"], own["memos"], own["forwarded"], own["long_polls"]) == (1, 1, 0, 1)


@LAYOUTS
def test_each_page_is_woken_for_its_own_topics_only(tmp_path: Path, layout: str) -> None:
    result = _measure(tmp_path, layout, "page-events")
    woken = {name: sorted(key.split(":")[1] for key, counts in result.items()
                          if key.startswith(name + ":") and counts[2] == 1)
             for name in ("home", "dashboard", "alarm")}
    assert woken == {
        "home": ["answering_machine.messages", "assist", "display_bridge.state", "memos", "notifications"],
        "dashboard": ["alarm", "display_bridge.state", "media.closed", "notifications"],
        "alarm": ["alarm", "display_bridge.state", "notifications"],
    }
    # What it reads then: [to Home Assistant, local counts, long polls].
    assert result["home:notifications"] == [1, 0, 1] and result["home:memos"] == [0, 2, 1]
    assert result["dashboard:alarm"] == [1, 0, 1] and result["alarm:alarm"] == [1, 0, 1]
    assert all(counts == [0, 0, 0] for counts in result.values() if counts[2] == 0)


@LAYOUTS
def test_home_page_does_not_watch_while_the_screen_is_off(tmp_path: Path, layout: str) -> None:
    result = _measure(tmp_path, layout, "home-screen")
    assert result["off"]["total"] == 0 and result["waiting_off"] == 0, "the long poll ends with the screen"
    assert result["dark"]["total"] == 0, "nothing is read for events while the screen is off"
    # One read of everything when the screen comes back, whatever was missed.
    for wake in ("on", "on_again"):
        counts = result[wake]
        assert (counts["handshakes"], counts["forwarded"], counts["messages"], counts["memos"],
                counts["long_polls"], counts["total"]) == (1, 1, 1, 1, 1, 5), wake
    assert result["waiting_on"] == 1
    assert result["dark_switch"]["total"] == 0
    assert result["unread"] == [1, 2]

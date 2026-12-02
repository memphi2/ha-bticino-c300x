"""The outdoor unit a station-path view dials when no unit was named.

Field defect (C300X 1.7.19): the station path always dialed 20, the only
unit was at 21, the station's view request found nobody and its call process
declined the agent's INVITE with 481. The station path dials the station's
default unit; only after that one did not answer, and while nothing shows
a unit at the default address, it falls back to another unit the station
knows, and keeps that across agent restarts. See
native_agent/test/station_view_unit_test.c.
"""

import os
import subprocess
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
SOURCES = (
    "station_view_unit.c", "station_view_learn.c", "station_view_evidence.c", "station_view_rule.c", "station_view_store.c", "outdoor_units.c", "media_unit.c", "station_archive.c", "archive_xml.c",
    "door_contact.c", "json_util.c", "json_parse.c", "string_util.c", "file_io.c", "sha256.c",
)


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_station_view_dials_a_unit_of_the_station(sanitize: bool, tmp_path: Path) -> None:
    binary = tmp_path / "station-view-unit"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    curl = os.environ.get("CURL_INCLUDE_DIR")
    includes = ["-idirafter", curl] if curl else []
    build = subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
            "-D_POSIX_C_SOURCE=200809L", '-DC300X_ARCHIVE_XML_PATH="doors.xml"',
            '-DC300X_CONF_XML_PATH="station.xml"', *includes, *flags,
            str(NATIVE / "test/station_view_unit_test.c"), *(str(NATIVE / "src" / name) for name in SOURCES),
            "-lpthread", "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stderr

    conf = ("<configuratore><setup><vdes><communication><p_default><dev>2</dev><address>{}</address></p_default>"
            "</communication></vdes></setup></configuratore>")
    only_21 = '<archive><obj id="10050" cid="10050" dev="2"><ist where="1"/></obj></archive>'
    # Each phase is a new process: the agent restarted, its state files kept.
    for phase in ("rule", "learn", "restart", "old_file", "restart_other_default", "rang", "known_restart", "viewed",
                  "known_restart"):
        if phase == "old_file":
            (tmp_path / "station-view-fallback").write_text("20 21 21\n")
        if phase == "restart_other_default":
            (tmp_path / "station.xml").write_text(conf.format(2))
        if phase in {"rang", "viewed"}:
            (tmp_path / "station.xml").write_text(conf.format(0))
            (tmp_path / "doors.xml").write_text(only_21)
            (tmp_path / "station-view-default-known").unlink(missing_ok=True)
        if phase == "known_restart":
            (tmp_path / "station-view-fallback").write_text("20 21\n")
        result = subprocess.run([str(binary), phase], cwd=tmp_path, capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f"{phase}: {result.stderr}"
        assert result.stdout == "ok\n"

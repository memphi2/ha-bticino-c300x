"""The outdoor unit a station-path view dials when no unit was named.

Field defect (C300X 1.7.19): the station path always dialed 20, the only
unit was at 21, the station's view request found nobody and its call process
declined the agent's INVITE with 481. See
native_agent/test/station_view_unit_test.c.
"""

import os
import subprocess
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
SOURCES = (
    "station_view_unit.c", "outdoor_units.c", "media_unit.c", "station_archive.c", "archive_xml.c",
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

    result = subprocess.run([str(binary)], cwd=tmp_path, capture_output=True, text=True, timeout=10)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "ok\n"

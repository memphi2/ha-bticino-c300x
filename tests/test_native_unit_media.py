"""An outdoor unit without a camera: the agent learns it and views it with audio only."""

import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_native_unit_media(sanitize: bool, tmp_path: Path) -> None:
    native = Path(__file__).resolve().parents[1] / "native_agent"
    output = tmp_path / "unit-media"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    curl = os.environ.get("CURL_INCLUDE_DIR")
    includes = ["-idirafter", curl] if curl else []
    subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
            "-D_POSIX_C_SOURCE=200809L", *includes, *flags,
            '-DC300X_ARCHIVE_XML_PATH="doors.xml"', '-DC300X_CONF_XML_PATH="station.xml"',
            str(native / "src/http_calls.c"),
            str(native / "test/unit_media_test.c"), str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl",
            "-Wl,--wrap=c300x_monotonic_ms", "-Wl,--wrap=c300x_media_bridge_status", "-Wl,--wrap=c300x_media_scoped_call_state", "-o", str(output),
        ],
        check=True, capture_output=True, timeout=60,
    )
    result = subprocess.run(
        [str(output)], cwd=tmp_path, capture_output=True, text=True, timeout=20,
        env={**os.environ, "TMPDIR": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"

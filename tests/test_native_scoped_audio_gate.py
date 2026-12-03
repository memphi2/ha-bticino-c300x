"""A fixed view's door audio goes out only while the view is admitted."""

import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_native_fixed_view_audio_stops_when_admission_ends(sanitize: bool, tmp_path: Path) -> None:
    native = Path(__file__).resolve().parents[1] / "native_agent"
    output = tmp_path / "scoped-audio-gate"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    curl = os.environ.get("CURL_INCLUDE_DIR")
    includes = ["-idirafter", curl] if curl else []
    subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
            "-D_POSIX_C_SOURCE=200809L", *includes, *flags,
            str(native / "test/scoped_audio_gate_test.c"), str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl",
            "-pthread", "-o", str(output),
        ],
        check=True, capture_output=True, timeout=30,
    )
    result = subprocess.run([str(output)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

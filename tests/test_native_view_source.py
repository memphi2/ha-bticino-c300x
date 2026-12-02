"""The running view's source in the agent's status: one fixed path, or none."""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_native_view_source_names_one_fixed_path_or_none(sanitize: bool, tmp_path: Path) -> None:
    native = Path(__file__).resolve().parents[1] / "native_agent"
    output = tmp_path / "view-source"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    curl = os.environ.get("CURL_INCLUDE_DIR")
    includes = ["-idirafter", curl] if curl else []
    subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
            "-D_POSIX_C_SOURCE=200809L", *includes, *flags,
            str(native / "src/media_view_source.c"), str(native / "src/json_util.c"), str(native / "src/json_parse.c"),
            str(native / "test/view_source_test.c"), "-o", str(output),
        ],
        check=True, capture_output=True, timeout=30,
    )
    subprocess.run([str(output)], check=True, capture_output=True, timeout=10)

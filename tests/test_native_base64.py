"""The one base64 decoder keeps the rules of the three it replaced."""

import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_base64_modes(tmp_path: Path, sanitize: bool) -> None:
    binary = tmp_path / "media-base64"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE", *flags,
         str(NATIVE / "test/media_base64_test.c"), str(agent_archive(sanitize=sanitize)), "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=10)

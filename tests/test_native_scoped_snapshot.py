"""Bounded H.264 snapshot assembly, independent of the transport replay."""

import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_native_scoped_snapshot(sanitize: bool, tmp_path: Path) -> None:
    native = Path(__file__).resolve().parents[1] / "native_agent"
    output = tmp_path / "scoped-snapshot"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", *flags,
            str(native / "test/scoped_snapshot_test.c"), str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl",
            "-o", str(output),
        ],
        check=True, capture_output=True, timeout=15,
    )
    subprocess.run([str(output)], check=True, capture_output=True, timeout=10)

"""After an agent update the agent writes the firewall blocks again, per family."""

import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_only_the_changed_enabled_and_patched_families_are_written_again(tmp_path: Path, sanitize: bool) -> None:
    binary = tmp_path / "firewall-reapply"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    build = subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", *flags, str(NATIVE / "test/firewall_reapply_test.c"),
         str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert build.returncode == 0, build.stderr
    work = tmp_path / "work"
    work.mkdir()

    result = subprocess.run([str(binary), str(work)], capture_output=True, text=True, timeout=30, check=False,
                            env={**os.environ, "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
                                 "UBSAN_OPTIONS": "halt_on_error=1"})

    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr

"""wifi.powerSave counts when the agent compares saved configs."""

import os
import subprocess
from pathlib import Path

from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1] / "native_agent"


def test_wifi_power_save_is_part_of_the_persisted_config(tmp_path: Path) -> None:
    binary = tmp_path / "config_persisted_wifi"
    result = subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", "-Wall", "-Wextra",
         "-Werror", "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         str(ROOT / "test/config_persisted_wifi_test.c"), str(agent_archive(sanitize=True)),
         "-pthread", "-ldl", "-o", str(binary)], capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    # The archive's objects report undefined behaviour and go on; stop at the first, as the test's own file does.
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30,
                            env={**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "ok"

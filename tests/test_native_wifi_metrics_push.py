"""Wi-Fi connection and power save changes push the metrics sample."""

import os
import subprocess
from pathlib import Path

from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]


def test_wifi_state_changes_push_and_signal_changes_wait(tmp_path: Path) -> None:
    binary = tmp_path / "wifi_metrics_push"
    subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         str(ROOT / "native_agent/test/wifi_metrics_push_test.c"),
         str(agent_archive(sanitize=True)), "-pthread", "-ldl", "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    # The archive's objects report undefined behaviour and go on; stop at the first, as the test's own file does.
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30,
                            env={**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "ok"

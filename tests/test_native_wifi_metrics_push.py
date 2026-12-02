"""Wi-Fi connection and power save changes push the metrics sample."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_wifi_state_changes_push_and_signal_changes_wait(tmp_path: Path) -> None:
    binary = tmp_path / "wifi_metrics_push"
    src = ROOT / "native_agent/src"
    subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         str(ROOT / "native_agent/test/wifi_metrics_push_test.c"),
         str(src / "system_metrics_monitor.c"), str(src / "system_metrics_watchdog.c"),
         "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "ok"

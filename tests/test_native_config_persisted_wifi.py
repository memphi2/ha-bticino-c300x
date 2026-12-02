"""wifi.powerSave counts when the agent compares saved configs."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "native_agent"


def test_wifi_power_save_is_part_of_the_persisted_config(tmp_path: Path) -> None:
    binary = tmp_path / "config_persisted_wifi"
    result = subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", "-Wall", "-Wextra",
         "-Werror", "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
         *(str(ROOT / source) for source in [
             "test/config_persisted_wifi_test.c", "src/config.c", "src/json_util.c",
             "src/json_parse.c", "src/string_util.c", "src/device_detect.c", "src/file_io.c",
             "src/sha256.c",
         ]), "-o", str(binary)], capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "ok"

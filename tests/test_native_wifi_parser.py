"""Bounds of the nl80211 reply parser under ASan and UBSan."""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_nl80211_parser_stays_inside_replies_and_takes_only_kernel_replies(tmp_path: Path) -> None:
    binary = tmp_path / "wifi_nl80211_test"
    subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", "-fsanitize=address,undefined",
         "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
         str(ROOT / "native_agent/test/wifi_nl80211_test.c"), "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
    if result.returncode == 77:
        pytest.skip(result.stderr.strip())
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "ok"

"""Ringer replies and route lines as a C100X user reported them, through the agent's own parsers."""

import subprocess
from pathlib import Path

from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]


def test_reported_ringer_values_and_companion_route_preservation(tmp_path):
    binary = tmp_path / "field-report"
    subprocess.run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
        "-D_POSIX_C_SOURCE=200809L", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
        str(ROOT / "tests/fixtures/c100x_field_report.c"),
        str(agent_archive()), "-pthread", "-ldl",
        "-o", str(binary),
    ], check=True, capture_output=True, text=True, timeout=30)
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=5)

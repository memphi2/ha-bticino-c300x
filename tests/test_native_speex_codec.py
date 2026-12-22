"""The agent's Speex frame encoder and decoder, run against the host's Speex library."""

import ctypes.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_speex_frames_encode_and_decode(tmp_path: Path) -> None:
    if not ctypes.util.find_library("speex"):
        pytest.skip("the host has no Speex library")
    binary = tmp_path / "speex-codec"
    subprocess.run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
        "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
        str(ROOT / "native_agent/test/speex_codec_test.c"), "-pthread", "-ldl", "-o", str(binary),
    ], check=True, capture_output=True, text=True, timeout=60)
    result = subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=10)
    assert result.stdout.strip() == "speex/8000: 20 production encode/decode frames, 160 samples each"

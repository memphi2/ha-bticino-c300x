"""Exercise HTTP and HTTPS callback parsing without networking."""

import subprocess
from pathlib import Path

from native_build import agent_archive


def test_native_callback_url_parser(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1] / "native_agent"
    binary = tmp_path / "callback-url-test"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-D_POSIX_C_SOURCE=200809L",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-pedantic",
            str(root / "test/callback_url_test.c"),
            str(agent_archive()), "-pthread", "-ldl",
            "-o",
            str(binary),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True)

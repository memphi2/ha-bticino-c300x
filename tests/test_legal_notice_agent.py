"""The notice the package ships for the native agent stays true to its build."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_notice_describes_the_agent_link_the_makefile_does():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    makefile = (ROOT / "native_agent" / "Makefile").read_text(encoding="utf-8")

    # No glibc start-up file: the project's own entry point replaces it.
    assert "-nostartfiles" in makefile
    assert "arm_start.o" in makefile
    assert (ROOT / "native_agent" / "src" / "arm_start.S").is_file()
    assert "-nostartfiles" in notice and "native_agent/src/arm_start.S" in notice

    # The station's own C library is linked dynamically and not shipped.
    assert "-l:libc.so.6" in makefile
    assert "linked dynamically" in notice and "neither shipped" in notice

    # What is statically included from outside, and under which terms.
    assert "libgcc" in notice and "GCC Runtime Library Exception 3.1" in notice


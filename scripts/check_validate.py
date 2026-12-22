#!/usr/bin/env python3
"""Run the same validation gates as the main CI job."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The ARMHF checks rebuild the whole agent; one compile per CPU.
MAKE_JOBS = f"-j{os.cpu_count() or 1}"


@dataclass(frozen=True)
class ValidationStep:
    """One ordered validation command."""

    name: str
    command: tuple[str, ...]
    cwd: Path = ROOT


def main() -> int:
    """Run the full local validation sequence."""

    steps: list[ValidationStep] = [
        ValidationStep("TurboJPEG runtime", (sys.executable, "scripts/check_turbojpeg.py")),
        ValidationStep("Repository checks", (sys.executable, "scripts/check_repo.py")),
        ValidationStep(
            "Legal/provenance audit",
            (sys.executable, "scripts/check_legal_audit.py"),
        ),
        ValidationStep("Native agent ARMHF stack check", ("make", "-C", "native_agent", "armhf-stack-check", MAKE_JOBS)),
    ]

    steps.extend(
        [
            ValidationStep("Quality scale checks", (sys.executable, "scripts/check_quality_scale.py")),
            ValidationStep("Ruff", (sys.executable, "-m", "ruff", "check", ".")),
            ValidationStep("Python tests and coverage ratchet", (sys.executable, "scripts/check_coverage.py")),
            ValidationStep("Python typing ratchet", (sys.executable, "scripts/check_typing.py")),
        ]
    )

    for step in steps:
        returncode = _run_step(step)
        if returncode:
            return returncode
    _write("Validation passed")
    return 0


def _run_step(step: ValidationStep) -> int:
    _write(f"\n==> {step.name}")
    _write(f"$ {_format_command(step.command)}")
    env = os.environ.copy()
    for name in ("C300X_DEVICE_SYSROOT", "C300X_ABI_SYSROOTS"):
        env.pop(name, None)
    return subprocess.run(step.command, cwd=step.cwd, env=env, check=False).returncode


def _format_command(command: Sequence[str]) -> str:
    return " ".join(command)


def _write(message: str) -> None:
    sys.stdout.write(f"{message}\n")
    sys.stdout.flush()


if __name__ == "__main__":
    sys.exit(main())

"""Build the host agent once per test run, as a program and as a library.

Many test modules start the unmodified agent, and each module that imports
one of their fixtures built it again into a directory of its own: the same
compile nineteen times per run. The first caller builds it below the run's shared temporary
directory; every other module, and every pytest-xdist worker, waits on the
lock and reuses that tree. Callers only read it: anything they compile or
write goes into a directory of their own.

The C tests link their own file against `agent_archive()`, the objects of such
a build without main, instead of naming the agent sources they reach.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"
# Make reads these from the environment; a different value is a different build.
_BUILD_ENVIRONMENT = ("CC", "CFLAGS", "LDFLAGS", "CPATH", "CURL_INCLUDE_DIR", "MAKEFLAGS")
# The Makefile's flags, one section per function and object: a test that links
# with --gc-sections then needs only what the code it runs reaches, also when
# it leaves a module out. No version: the sources' own "0.0.0-dev" stands.
_ARCHIVE_CFLAGS = (
    "-std=c11 -O2 -g -Wall -Wextra -Werror -pedantic -D_DEFAULT_SOURCE -D_POSIX_C_SOURCE=200809L "
    "-ffunction-sections -fdata-sections"
)
# The sanitizers the C tests compile their own file with.
_SANITIZERS = " -fsanitize=address,undefined -fno-omit-frame-pointer"


# Set once per run by tests/conftest.py, so a C test needs no fixture to find the archive.
_run_factory: pytest.TempPathFactory | None = None


def use_run_directories(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Remember where this run keeps its shared builds."""

    global _run_factory
    _run_factory = tmp_path_factory


# Callers wait on the build's lock meanwhile, so it may take more than one core.
_JOBS = max(2, (os.cpu_count() or 2) // 2)


def _run_directory(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The temporary directory all workers of this run share."""

    base = tmp_path_factory.getbasetemp()
    return base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base


def _host_build(tmp_path_factory: pytest.TempPathFactory, name: str, arguments: tuple[str, ...]) -> Path:
    """Build `make all` once per run and flag set; return the build directory."""

    key = hashlib.sha256(
        json.dumps(
            [{name: os.environ.get(name) for name in _BUILD_ENVIRONMENT}, arguments], sort_keys=True
        ).encode()
    ).hexdigest()[:12]
    directory = _run_directory(tmp_path_factory) / f"native-{name}-build-{key}"
    with open(f"{directory}.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        complete = directory / ".complete"
        if not complete.exists():
            directory.mkdir(exist_ok=True)
            result = subprocess.run(
                ["make", "-C", str(NATIVE), f"BUILD_DIR={directory}", *arguments, f"-j{_JOBS}", "all"],
                capture_output=True, text=True, timeout=600, check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            complete.touch()
    return directory


def default_host_build(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a build directory of `make all` with the Makefile's own flags."""

    return _host_build(tmp_path_factory, "default", ())


def default_host_agent(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return the agent executable of the shared default build."""

    return default_host_build(tmp_path_factory) / "host/c300x-agent-native"


def agent_archive(*, sanitize: bool = False, exclude: Iterable[str] = ()) -> Path:
    """Return a static library of every agent module but main.

    A C test names its own file and this archive; the linker takes the modules
    the test reaches, so a module added under native_agent/src needs no entry
    in any test. `sanitize` selects objects built with ASan and UBSan, for a
    test compiled with them. `exclude` names modules (without ".c") the test
    replaces with definitions of its own; such a test links with
    -Wl,--gc-sections. Give the archive after the test's sources.
    """

    assert _run_factory is not None, "tests/conftest.py passes the run's temporary directories"
    build = _host_build(
        _run_factory, "sanitized" if sanitize else "archive",
        (f"CFLAGS={_ARCHIVE_CFLAGS}{_SANITIZERS if sanitize else ''}",),
    )
    left_out = sorted({"main", *exclude})
    objects = sorted(path for path in (build / "host").glob("*.o") if path.stem not in left_out)
    missing = set(left_out) - {path.stem for path in (build / "host").glob("*.o")}
    assert not missing, f"no agent module named {sorted(missing)}"
    suffix = "" if left_out == ["main"] else "-without-" + hashlib.sha256(" ".join(left_out).encode()).hexdigest()[:12]
    archive = build / f"libagent{suffix}.a"
    with open(f"{archive}.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not archive.exists():
            partial = archive.with_suffix(".partial")
            partial.unlink(missing_ok=True)
            result = subprocess.run(
                ["ar", "rcs", str(partial), *map(str, objects)], capture_output=True, text=True, timeout=120, check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            partial.replace(archive)
    return archive


def sources_naming(*macros: str, exclude: Iterable[str] = ()) -> list[str]:
    """Return the agent sources that read one of the macros a test overrides.

    The archive's objects carry the Makefile's values. A test that points a
    path or a timeout elsewhere with -D compiles these files itself, before the
    archive, so every reader of the macro, also one added later, gets its value.
    """

    left_out = {"main", *exclude}
    found = [
        str(path) for path in sorted((NATIVE / "src").glob("*.c"))
        if path.stem not in left_out and any(macro in path.read_text(encoding="utf-8") for macro in macros)
    ]
    assert found, f"no agent source reads {macros}"
    return found

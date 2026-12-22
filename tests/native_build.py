"""Build the host agent once per test run, as a program and as a library.

Many test modules start the unmodified agent, and each module that imports
one of their fixtures built it again into a directory of its own: the same
compile nineteen times per run. The first caller builds it below the run's shared temporary
directory; every other module, and every pytest-xdist worker, waits on the
lock and reuses that tree. Callers only read it: anything they compile or
write goes into a directory of their own.

The C tests link their own file against `agent_archive()`, the objects of such
a build without main, instead of naming the agent sources they reach. A test
that runs the whole agent with a macro of its own takes `custom_host_agent()`:
main and the modules that read the macro compiled with it, the rest from the
archive. `station_agent()` is the agent as it finds itself on one station
model and firmware.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
from collections.abc import Iterable, Sequence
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


def _factory() -> pytest.TempPathFactory:
    assert _run_factory is not None, "tests/conftest.py passes the run's temporary directories"
    return _run_factory


def host_build(name: str, *arguments: str) -> Path:
    """Return a build directory of `make all` with these make arguments, built once per run.

    For a test that changes the build in a way no macro covers (one module's
    flags); `custom_host_agent()` costs less where a macro does.
    """

    return _host_build(_factory(), name, arguments)


def _archive_build(sanitize: bool) -> Path:
    return _host_build(
        _factory(), "sanitized" if sanitize else "archive",
        (f"CFLAGS={_ARCHIVE_CFLAGS}{_SANITIZERS if sanitize else ''}",),
    )


def agent_archive(*, sanitize: bool = False, exclude: Iterable[str] = ()) -> Path:
    """Return a static library of every agent module but main.

    A C test names its own file and this archive; the linker takes the modules
    the test reaches, so a module added under native_agent/src needs no entry
    in any test. `sanitize` selects objects built with ASan and UBSan, for a
    test compiled with them. `exclude` names modules (without ".c") the test
    replaces with definitions of its own; such a test links with
    -Wl,--gc-sections. Give the archive after the test's sources.
    """

    build = _archive_build(sanitize)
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


def custom_host_agent(
    defines: Sequence[str] = (), *, sanitize: bool = False, sources: Sequence[str | Path] = (),
    link: Sequence[str] = (), directory: Path | None = None,
) -> Path:
    """Return the agent program built with the test's own macros, stand-ins and linker options.

    `defines` are what follows -D (NAME=value). main.c and every module that
    reads one of these macros are compiled with them, with the archive's flags;
    every other module comes from agent_archive(sanitize=...), and the display
    preload libraries are linked in as `make all` does. `sources` are test files compiled
    alongside (stand-ins), `link` linker options such as -Wl,--wrap=send.

    The program is <directory>/host/c300x-agent-native, where `make all` puts
    it. Without `directory` it is built once per run and argument set, below
    the run's shared directory; a test whose values differ per process (its
    pid, a directory of its own) gives a directory of its own.
    """

    build = _archive_build(sanitize)
    archive = agent_archive(sanitize=sanitize)
    macros = [define.split("=", 1)[0] for define in defines]
    readers = sources_naming(*macros) if macros else []
    command = [
        "cc", *_ARCHIVE_CFLAGS.split(), *(_SANITIZERS.split() if sanitize else ()),
        *(["-idirafter", os.environ["CURL_INCLUDE_DIR"]] if os.environ.get("CURL_INCLUDE_DIR") else []),
        *(f"-D{define}" for define in defines),
        str(NATIVE / "src/main.c"), *readers, *map(str, sources),
        str(build / "host/qrc_overlay_blob.o"), str(build / "host/swipe_threshold_blob.o"), str(archive),
        "-pthread", "-ldl", *link,
    ]

    def compile_into(target: Path) -> Path:
        program = target / "host/c300x-agent-native"
        program.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [*command, "-o", str(program)], capture_output=True, text=True, timeout=600, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return program

    if directory is not None:
        return compile_into(directory)
    key = hashlib.sha256(json.dumps(command).encode()).hexdigest()[:12]
    shared = _run_directory(_factory()) / f"native-agent-{key}"
    with open(f"{shared}.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        complete = shared / ".complete"
        if not complete.exists():
            compile_into(shared)
            complete.touch()
    return shared / "host/c300x-agent-native"


def station_agent(
    model: str, firmware: str, *, markers: Iterable[str] = (), sanitize: bool = False, defines: Sequence[str] = (),
) -> Path:
    """Return the agent as it finds itself on a station of this model and firmware.

    Its model file (dbfiles_ws.xml) and the display program markers it looks
    for (BtClass100 of the C100X, libQt5Core.so.5 of firmware 3.0.x) lie in a
    directory of the run, read-only to the tests; `markers` names the ones
    that exist. `defines` are further macros, as for custom_host_agent().
    Built once per run, identity and defines.
    """

    present = sorted(set(markers))
    assert set(present) <= {"BtClass100", "libQt5Core.so.5"}, present
    key = hashlib.sha256(json.dumps([model, firmware, present]).encode()).hexdigest()[:12]
    station = _run_directory(_factory()) / f"native-station-{key}"
    with open(f"{station}.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (station / ".complete").exists():
            station.mkdir(exist_ok=True)
            (station / "dbfiles_ws.xml").write_text(
                f"<root><webserver_type>{model}</webserver_type><ver_webserver>{firmware}</ver_webserver></root>\n",
                encoding="utf-8",
            )
            for marker in present:
                (station / marker).touch()
            (station / ".complete").touch()
    return custom_host_agent(
        (
            f'C300X_DEVICE_INFO_XML="{station / "dbfiles_ws.xml"}"',
            f'C300X_C100X_DISPLAY_MARKER="{station / "BtClass100"}"',
            f'C300X_QT5_DISPLAY_MARKER="{station / "libQt5Core.so.5"}"',
            *defines,
        ),
        sanitize=sanitize,
    )

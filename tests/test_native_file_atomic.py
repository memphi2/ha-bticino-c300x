"""One helper for "write a temporary file, sync it, rename it into place".

outdoor_units.c, station_view_store.c and door_contact.c each had the same
sequence, display_qt5.c a fourth with a file mode; the station's files, the
camera note, the overlay images and the copied binaries had more. file_atomic.c
is the one they share: the file mode, a private temporary file and a synced
directory are what differs between them.
"""

import re
import subprocess

import pytest
from native_build import NATIVE, agent_archive

SRC = NATIVE / "src"
USERS = ("outdoor_units.c", "station_view_store.c", "door_contact.c", "display_qt5.c", "device_file.c",
         "camera_running.c", "overlay_image.c", "file_io.c")


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_atomic_write(tmp_path, sanitize):
    binary = tmp_path / "file_atomic"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    build = subprocess.run(
        ["cc", "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-Werror", "-pedantic", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", *flags, str(NATIVE / "test/file_atomic_test.c"),
         str(agent_archive(sanitize=sanitize)), "-o", str(binary)],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stderr
    work = tmp_path / "work"
    work.mkdir()
    result = subprocess.run([str(binary)], cwd=work, capture_output=True, text=True, timeout=30)
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr
    assert sorted(path.name for path in work.iterdir()) == ["lines", "taken", "whole"]


def test_the_writers_use_the_helper():
    for name in USERS:
        source = (SRC / name).read_text(encoding="utf-8")
        assert '#include "file_atomic.h"' in source, name
        assert "rename(" not in source and "fsync(" not in source, name
    helper = (SRC / "file_atomic.c").read_text(encoding="utf-8")
    close = helper[helper.index("int c300x_atomic_close("):helper.index("int c300x_write_atomic(")]
    order = [close.index(step) for step in ("fflush(file)", "fchmod(", "fsync(fileno(file))", "fclose(file)", "rename(temp, path)")]
    assert order == sorted(order)
    assert re.search(r'snprintf\(temp, temp_len, "%s\.tmp", path\)', helper)
    assert "(void)unlink(temp);" in close

"""One stat shim for the station's C library instead of a private one per file.

The station's glibc has no stat, fstat or lstat symbol, so on ARM the agent
asks the kernel. Nineteen sources each carried their own #ifdef __arm__ block
for it; native_agent/src/file_stat.h is the one they share now.
"""

import re
import subprocess

from native_build import NATIVE

SRC = NATIVE / "src"
PROBE = r"""
#include "file_stat.h"
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
int main(int argc, char **argv)
{
    c300x_file_stat by_path, by_fd, by_link;
    struct stat libc;
    int fd;
    assert(argc == 3);
    assert(c300x_path_stat(argv[1], &by_path) == 0 && stat(argv[1], &libc) == 0);
    assert(S_ISREG(by_path.st_mode) && by_path.st_size == 5 && by_path.st_ino == libc.st_ino);
    fd = open(argv[1], O_RDONLY);
    assert(fd >= 0 && c300x_fd_stat(fd, &by_fd) == 0 && by_fd.st_ino == libc.st_ino && by_fd.st_dev == libc.st_dev);
    assert(c300x_link_stat(argv[2], &by_link) == 0 && S_ISLNK(by_link.st_mode));
    assert(c300x_path_stat(argv[2], &by_path) == 0 && S_ISREG(by_path.st_mode));
    assert(c300x_path_stat("missing", &by_path) != 0 && c300x_link_stat("missing", &by_link) != 0);
    assert(c300x_fd_stat(-1, &by_fd) != 0);
    puts("ok");
    return 0;
}
"""


def test_the_shim_answers_like_the_c_library(tmp_path):
    (tmp_path / "probe.c").write_text(PROBE)
    (tmp_path / "file").write_text("hello")
    (tmp_path / "link").symlink_to("file")
    subprocess.run(
        ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic", "-D_DEFAULT_SOURCE", "-I", str(SRC),
         str(tmp_path / "probe.c"), "-o", str(tmp_path / "probe")],
        check=True, capture_output=True, text=True,
    )
    result = subprocess.run(
        [str(tmp_path / "probe"), "file", "link"], cwd=tmp_path, capture_output=True, text=True, timeout=10,
    )
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr


def test_no_source_asks_the_kernel_for_stat_on_its_own():
    """fstatat has no shared helper: its two users keep their own call."""
    raw = re.compile(r"SYS_(?:l|f)?stat64\b|struct stat64\b")
    own = {
        path.name for path in sorted(SRC.glob("*.[ch]"))
        if raw.search(path.read_text(encoding="utf-8").replace("SYS_fstatat64", ""))
    }
    assert own == {"file_stat.h", "display_touch.c"}
    touch = (SRC / "display_touch.c").read_text(encoding="utf-8")
    assert "SYS_stat64" not in touch and "SYS_fstat64" not in touch and "SYS_lstat64" not in touch


def test_the_c_library_calls_stay_inside_the_shim():
    """A direct stat(), fstat() or lstat() links on the host and fails to start on the station."""
    call = re.compile(r"(?<![\w.>])(?:stat|fstat|lstat)\s*\(")
    users = {
        path.name for path in sorted(SRC.glob("*.c"))
        if call.search(re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S))
    }
    assert users == set()

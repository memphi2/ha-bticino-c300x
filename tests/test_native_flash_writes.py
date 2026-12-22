"""Files the agent saves on the station's data partition go out in few large writes.

The partition is mounted sync with data=journal: each write call is its own journal commit.
"""

import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]

# Counts the write calls of one save from the kernel's own tally.
TALLY = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "file_io.h"
#include "overlay_image.h"

static unsigned long long write_calls(void)
{
    char line[128];
    unsigned long long calls = 0;
    FILE *io = fopen("/proc/self/io", "r");
    assert(io != NULL);
    while (fgets(line, sizeof(line), io) != NULL) {
        if (sscanf(line, "syscw: %llu", &calls) == 1) {
            break;
        }
    }
    fclose(io);
    return calls;
}
"""

COPY = TALLY + r"""
int main(int argc, char **argv)
{
    assert(argc == 3);
    unsigned long long before = write_calls();
    assert(copy_binary_file(argv[1], argv[2], 0644));
    printf("%llu\n", write_calls() - before);
    return 0;
}
"""

# A kept page patch of 24 pages of 12 KB, each changed in every byte: as large
# as the changes to the station's pages get.
SAVE = TALLY + r"""
int main(int argc, char **argv)
{
    static unsigned char page[12288], original[12288];
    struct c300x_overlay_image image;
    assert(argc == 2);
    memset(page, 'x', sizeof(page));
    memset(original, 'y', sizeof(original));
    c300x_overlay_image_init(&image, "/home/bticino/bin/gui/skins/default", 1);
    for (int i = 0; i < 24; i++) {
        struct c300x_overlay_record *record = c300x_overlay_image_add(&image);
        assert(record != NULL);
        snprintf(record->name, sizeof(record->name), "Page%d.qml", i);
        memset(record->stock, 'b', 64);
        record->stock[64] = '\0';
        memset(record->sha, 'a', 64);
        record->sha[64] = '\0';
        record->mode = 0644;
        record->data = page;
        record->len = sizeof(page);
        record->original = original;
        record->original_len = sizeof(original);
    }
    unsigned long long before = write_calls();
    assert(c300x_overlay_image_save(argv[1], &image));
    printf("%llu\n", write_calls() - before);
    c300x_overlay_image_free(&image);
    return 0;
}
"""


def _build(tmp_path: Path, name: str, program: str) -> Path:
    source = tmp_path / f"{name}.c"
    source.write_text(program)
    binary = tmp_path / name
    result = subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", "-Wall", "-Wextra", "-Werror", "-O2",
         f"-I{ROOT / 'native_agent/src'}", str(source), str(agent_archive()), "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return binary


@pytest.fixture(autouse=True)
def _write_tally() -> None:
    if not Path("/proc/self/io").exists():
        pytest.skip("no per-process write tally")


def test_a_copied_update_file_needs_few_writes(tmp_path: Path) -> None:
    # On a station a 112 KB script copied in 4 KB writes cost 2176 sectors (1.06 MB) of flash.
    binary = _build(tmp_path, "copy-writes", COPY)
    original = tmp_path / "qml_patch.sh"
    original.write_bytes(bytes(range(256)) * 448)
    target = tmp_path / "agent/qml_patch.sh"
    result = subprocess.run([str(binary), str(original), str(target)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert target.read_bytes() == original.read_bytes()
    assert int(result.stdout) <= 2


def test_a_kept_page_patch_is_saved_in_few_writes(tmp_path: Path) -> None:
    # On a station a display change saved a 300 KB page patch for 3184 sectors (1.6 MB) of flash.
    binary = _build(tmp_path, "save-writes", SAVE)
    target = tmp_path / "default.overlay"
    result = subprocess.run([str(binary), str(target)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert target.stat().st_size > 24 * 12288
    assert int(result.stdout) <= 6

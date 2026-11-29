from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cpu_usage_uses_elapsed_idle_budget(tmp_path: Path) -> None:
    source = tmp_path / "metrics_cpu.c"
    source.write_text(
        r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static long now, cpus = 1;
static const char *row;
static FILE *fake_open(const char *path, const char *mode)
{
    return strcmp(path, "/proc/stat") == 0
        ? fmemopen((void *)row, strlen(row), mode) : NULL;
}
static int fake_clock(clockid_t id, struct timespec *out)
{
    (void)id;
    *out = (struct timespec){ .tv_sec = now };
    return 0;
}
static long fake_sysconf(int key)
{
    return key == _SC_NPROCESSORS_ONLN ? cpus : (key == _SC_CLK_TCK ? 100 : -1);
}
#define fopen fake_open
#define clock_gettime fake_clock
#define sysconf fake_sysconf
#include "system_metrics.c"

static void check(const char *first, const char *second, long next_cpus, double expected)
{
    struct system_metrics_sample a, b;
    now = 100;
    cpus = 1;
    row = first;
    c300x_system_metrics_read_sample(&a, NULL);
    assert(!a.has_cpu_usage);
    now += 30;
    cpus = next_cpus;
    row = second;
    c300x_system_metrics_read_sample(&b, &a);
    if (expected < 0) {
        assert(!b.has_cpu_usage);
    } else {
        assert(b.has_cpu_usage);
        assert(b.cpu_usage_percent > expected - 0.01 && b.cpu_usage_percent < expected + 0.01);
    }
}

int main(void)
{
    /* The station reported 3237 summed ticks over exactly 3000 wall ticks. */
    check("cpu 23899 1214 20088 446169 462 0 887 0",
          "cpu 24113 1219 20207 449068 462 0 887 0", 1, 3.3666667);
    check("cpu 100 0 0 10000 20", "cpu 154 0 0 12936 30", 1, 1.8);
    check("cpu 100 0 0 10000 20", "cpu 2950 0 0 10150 20", 1, 95.0);
    check("cpu 100 0 0 10000 20", "cpu 101 0 0 13001 20", 1, 0.0);
    check("cpu 100 0 0 10000 20", "cpu 101 0 0 13200 20", 1, -1.0);
    check("cpu 100 0 0 10000 20", "cpu 154 0 0 12946 20", 2, -1.0);
    check("cpu 100 0 0 10000 20", "cpu 999 0 0 100 20", 1, -1.0);
    return 0;
}
""",
        encoding="utf-8",
    )
    src = ROOT / "native_agent" / "src"
    binary = tmp_path / "metrics_cpu"
    subprocess.run(
        ["gcc", "-D_GNU_SOURCE", "-std=c11", "-Wall", "-Wextra", "-Werror",
         "-I", str(src), str(source), str(src / "string_util.c"), "-o", str(binary)],
        check=True,
    )
    subprocess.run([str(binary)], check=True)

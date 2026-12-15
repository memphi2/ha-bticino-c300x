from __future__ import annotations

import subprocess
from pathlib import Path

from native_build import agent_archive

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
    return strcmp(path, "/proc/uptime") == 0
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
    check("425.52 383.03", "455.52 412.46", 1, 1.9);
    check("100.00 100.00", "130.00 101.50", 1, 95.0);
    check("100.00 100.00", "130.00 130.01", 1, 0.0);
    check("100.00 100.00", "130.00 132.00", 1, -1.0);
    check("100.00 100.00", "130.00 129.00", 2, -1.0);
    check("100.00 100.00", "130.00 1.00", 1, -1.0);
    check("invalid", "130.00 129.00", 1, -1.0);
    return 0;
}
""",
        encoding="utf-8",
    )
    src = ROOT / "native_agent" / "src"
    binary = tmp_path / "metrics_cpu"
    subprocess.run(
        ["gcc", "-D_GNU_SOURCE", "-std=c11", "-Wall", "-Wextra", "-Werror",
         "-I", str(src), str(source), str(agent_archive(exclude=("system_metrics",))),
         "-pthread", "-ldl", "-o", str(binary)],
        check=True,
    )
    subprocess.run([str(binary)], check=True)

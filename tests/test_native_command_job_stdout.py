"""A command of the agent can write to a descriptor of the caller.

The microphone capture sends the recorder's output straight to the client's
socket. The command gets that one descriptor as its standard output and no
other descriptor of the agent.
"""

import subprocess
from pathlib import Path

from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]


def test_a_command_writes_to_the_callers_descriptor_and_inherits_no_other(tmp_path):
    script = tmp_path / "list-fds.sh"
    script.write_text(
        "#!/bin/sh\n"
        'for fd in /proc/$$/fd/*; do printf "%s=%s " "${fd##*/}" "$(readlink "$fd" | sed "s/:.*/:/")"; done\n'
        "exit 7\n"
    )
    script.chmod(0o755)
    binary = tmp_path / "command-job-stdout-test"
    result = subprocess.run(
        [
            "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
            "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
            str(ROOT / "native_agent/test/command_job_stdout_test.c"),
            str(agent_archive()), "-pthread", "-ldl",
            "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run([str(binary), str(script)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

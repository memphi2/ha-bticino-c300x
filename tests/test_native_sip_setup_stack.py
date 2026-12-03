"""The view set-up's SIP reply buffer is on the heap, not in a 24 KB stack frame.

send_sip_setup had the request, the reply and the SDP on its stack: 24,208 of
the 24,576 bytes the stack check allows on the station, so that the next local
variable would have failed the build. The reply (8,192 bytes, with the
station's SDES keys) is allocated for the set-up and wiped before it is freed.
"""

import subprocess

import pytest
from native_build import NATIVE, agent_archive

FRAME_LIMIT = 17_000
FLAGS = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L"]


def test_the_setup_no_longer_needs_the_old_frame(tmp_path):
    """Host frames are not the station's, but the reply buffer is 8 KB on both."""
    subprocess.run(
        ["cc", *FLAGS, "-fstack-usage", "-c", str(NATIVE / "src/media_bridge.c"), "-o", str(tmp_path / "media_bridge.o")],
        check=True, capture_output=True, text=True, timeout=180,
    )
    frames = {}
    for line in (tmp_path / "media_bridge.su").read_text().splitlines():
        name, size, _kind = line.rsplit("\t", 2)
        frames[name.rsplit(":", 1)[1]] = int(size)
    setup = {name: size for name, size in frames.items() if "sip_setup" in name}
    assert setup, sorted(frames)
    assert max(setup.values()) <= FRAME_LIMIT, setup


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_a_refused_allocation_fails_the_setup_and_the_reply_is_wiped(tmp_path, sanitize):
    binary = tmp_path / "sip_setup_memory"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    result = subprocess.run(
        ["cc", *FLAGS, "-g", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", *flags,
         str(NATIVE / "test/sip_setup_memory_test.c"),
         str(agent_archive(sanitize=sanitize, exclude=("media_bridge",))),
         "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stderr
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
    assert (result.returncode, result.stdout) == (0, "ok\n"), result.stderr


def test_the_reply_is_wiped_before_it_is_freed():
    source = (NATIVE / "src/media_bridge.c").read_text(encoding="utf-8")
    wrapper = source[source.index("static bool ondemand_sip_setup("):source.index("static void close_home_call_fds_locked")]
    call = wrapper.index("send_sip_setup(bridge, generation, devaddr, tvcc, response)")
    wipe = wrapper.index("secure_zero(response, SIP_BUFFER_SIZE);")
    assert call < wipe < wrapper.index("free(response);")
    assert wrapper.count("return") == 2
    body = source[source.index("static bool send_sip_setup("):source.index("static bool ondemand_sip_setup(")]
    assert "char response[" not in body and "sizeof(response)" not in body

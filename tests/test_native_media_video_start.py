"""RTSP video starts at a keyframe: the keyframe group cache and the relay
that reads the station's stream during the on-demand takeover."""

import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
CACHE_CASES = [
    "late_join", "cap", "age", "station_group", "stale", "restart", "resume", "loss", "slow", "slow_burst", "two_sources", "malformed",
    "no_memory", "clean_start", "snow_start", "large_keyframes", "no_marker", "unknown_picture", "sps_sizes", "status",
]


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def binaries(request, tmp_path_factory):
    directory = tmp_path_factory.mktemp("media-video-start")
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    # media_video_start_test.c includes media_bridge.c and replaces its entry points.
    for name, replaced in (("media_gop_cache", ()), ("media_video_start", ("media_bridge",))):
        result = subprocess.run(
            ["cc", "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-Werror",
             "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
             "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", *flags,
             str(NATIVE / f"test/{name}_test.c"),
             str(agent_archive(sanitize=request.param, exclude=replaced)),
             "-pthread", "-ldl", "-o", str(directory / name)],
            capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 0, result.stderr
    return directory


@pytest.mark.parametrize("case", CACHE_CASES)
def test_keyframe_group_cache(binaries, case):
    result = subprocess.run([str(binaries / "media_gop_cache"), case],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_clients_start_at_the_newest_keyframe_from_the_first_media_command(binaries):
    """The first IDR arrives during the takeover's waits and fills more than
    the device's socket buffer: the first client gets it whole, a later one
    the newest IDR from the cache, both with continuous numbering."""

    result = subprocess.run([str(binaries / "media_video_start")],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_fixed_view_on_low_starts_its_own_client_at_a_picture(binaries):
    """The own client of a fixed path's view on Low takes the station's
    packets as they come: a first keyframe of noise reaches it no more, it
    starts at the second one; a start with a picture is byte for byte what
    the station sent, for a client there from the start and one that plays
    from the fifth or sixth frame."""

    result = subprocess.run([str(binaries / "media_video_start"), "low_view"],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr

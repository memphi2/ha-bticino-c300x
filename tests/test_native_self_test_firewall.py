"""The self-test counts the media ports as open when nothing filters input.

A station whose firewall was switched off (INPUT policy ACCEPT, no dropping
rule) has every port open, but the self-test only looked for the managed
block in the boot script and reported ``ipv4_media_ports_missing``, sending
the user to the firewall while live view failed for another reason. The
kernel's filter table now decides whether the script matters; a state that
cannot be read is reported as unknown, never as missing.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
BASE_FLAGS = [
    "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
    "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
    "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
]
PATCHED = (
    "#!/bin/sh\niptables -P INPUT DROP\n"
    "# c300x-native-agent firewall begin\n# c300x-native-agent firewall end\n"
)
PATCHED_V6 = (
    "#!/bin/sh\nip6tables -P INPUT DROP\n"
    "# c300x-native-agent ipv6 firewall begin\n# c300x-native-agent ipv6 firewall end\n"
)
ORIGINAL = "#!/bin/bash\niptables -F INPUT\niptables -P INPUT DROP\n"
PARTIAL = ORIGINAL + "# c300x-native-agent firewall begin\n"


def _build_self_test(tmp_path: Path) -> Path:
    binary = tmp_path / "self-test-firewall"
    subprocess.run(
        [
            "gcc", *BASE_FLAGS,
            str(NATIVE / "test/self_test_firewall_test.c"),
            str(NATIVE / "src/self_test.c"),
            str(NATIVE / "src/firmware_version.c"),
            str(NATIVE / "src/file_io.c"),
            str(NATIVE / "src/string_util.c"),
            str(NATIVE / "src/device_detect.c"),
            "-o", str(binary),
        ],
        check=True, capture_output=True, text=True,
    )
    return binary


def _script(tmp_path: Path, name: str, content: str | None) -> Path:
    path = tmp_path / name
    if content == "<directory>":
        path.mkdir()
    elif content is not None:
        path.write_text(content, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("script", "live", "ok", "reason", "talkback"),
    [
        # Firewall switched off at runtime, vendor script still on disk.
        (ORIGINAL, "off", True, "media_ports_open", "talkback_rtp_ready"),
        # Firewall script removed, nothing loaded at boot.
        (None, "off", True, "media_ports_open", "talkback_rtp_ready"),
        ("<directory>", "off", True, "media_ports_open", "talkback_rtp_ready"),
        # Filtering firewall without the managed block.
        (ORIGINAL, "on", False, "ipv4_media_ports_missing", "talkback_rtp_firewall_missing"),
        (None, "on", False, "ipv4_media_ports_missing", "talkback_rtp_firewall_missing"),
        (PARTIAL, "on", False, "ipv4_media_ports_missing", "talkback_rtp_firewall_missing"),
        # Filtering firewall with the managed block.
        (PATCHED, "on", True, "media_ports_open", "talkback_rtp_ready"),
        (PATCHED, "unknown", True, "media_ports_open", "talkback_rtp_ready"),
        # Unreadable: no finding either way.
        (ORIGINAL, "unknown", None, "ipv4_media_ports_unknown", "talkback_rtp_firewall_unknown"),
        ("<directory>", "on", None, "ipv4_media_ports_unknown", "talkback_rtp_firewall_unknown"),
    ],
    ids=[
        "off-vendor-script", "off-no-script", "off-unreadable-script",
        "filtering-original", "filtering-no-script", "filtering-partial",
        "filtering-patched", "patched-live-unknown",
        "live-unknown", "script-unreadable",
    ],
)
def test_self_test_media_ports_follow_the_live_filter(
    tmp_path: Path, script: str | None, live: str, ok: bool | None, reason: str, talkback: str
) -> None:
    binary = _build_self_test(tmp_path)
    ipv4 = _script(tmp_path, "iptables", script)

    result = subprocess.run(
        [str(binary), str(ipv4), str(tmp_path / "iptables6"), "0"],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_FILTER4": live, "C300X_TEST_FILTER6": "on"},
    )

    payload = json.loads(result.stdout)
    checks = payload["self_test"]["checks"]
    firewall = checks["firewall"]
    assert (firewall["ok"], firewall["reason"]) == (ok, reason)
    assert firewall["ipv4_filter"] == live
    assert firewall["ipv6_filter"] == "not_checked"
    assert payload["live_reads"] == 1
    assert (checks["talkback_rtp"]["ok"], checks["talkback_rtp"]["reason"]) == (ok, talkback)
    # Media user, routing, RTSP and startup are fine: the firewall decides.
    assert payload["self_test"]["ok"] is (ok is True)


@pytest.mark.parametrize(
    ("script", "live", "reason"),
    [
        (None, "off", "media_ports_open"),
        ("<original>", "off", "media_ports_open"),
        ("<original>", "on", "media_ports_open_ipv6_optional_missing"),
        ("<original>", "unknown", "media_ports_open_ipv6_optional_unknown"),
        ("<patched>", "on", "media_ports_open"),
    ],
)
def test_self_test_optional_ipv6_follows_the_live_filter(
    tmp_path: Path, script: str | None, live: str, reason: str
) -> None:
    binary = _build_self_test(tmp_path)
    ipv4 = _script(tmp_path, "iptables", PATCHED)
    contents = {"<original>": ORIGINAL.replace("iptables", "ip6tables"), "<patched>": PATCHED_V6}
    content = contents.get(script or "")
    ipv6 = _script(tmp_path, "iptables6", content)

    result = subprocess.run(
        [str(binary), str(ipv4), str(ipv6), "1"],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_FILTER4": "on", "C300X_TEST_FILTER6": live},
    )

    payload = json.loads(result.stdout)
    firewall = payload["self_test"]["checks"]["firewall"]
    assert (firewall["ok"], firewall["reason"]) == (True, reason)
    assert firewall["ipv6_filter"] == live
    assert payload["live_reads"] == 2
    assert payload["self_test"]["ok"] is True


EXPECTED_LIVE = {
    "firewall_off": "off",
    "accept_rules_only": "off",
    "vendor_filter": "on",
    "drop_policy_only": "on",
    "accept_policy_drop_rule": "on",
    "accept_policy_reject_rule": "on",
    "accept_policy_jump": "on",
    "no_filter_table": "off",
    "no_iptables_in_kernel": "off",
    "no_raw_socket": "unknown",
    "info_refused": "unknown",
    "entries_refused": "unknown",
    "table_changed_once": "off",
    "table_keeps_changing": "unknown",
    "table_too_large": "unknown",
    "no_input_hook": "unknown",
    "zero_next_offset": "unknown",
    "underflow_between_entries": "unknown",
    "target_inside_entry_header": "unknown",
    "short_standard_target": "unknown",
    "unterminated_target_name": "unknown",
    "hook_after_underflow": "unknown",
    "named_policy": "unknown",
}


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_live_filter_reads_the_kernel_filter_table(tmp_path: Path, sanitize: bool) -> None:
    binary = tmp_path / "firewall-live"
    flags = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer"] if sanitize else []
    build = subprocess.run(
        [
            "gcc", *BASE_FLAGS, "-pedantic", *flags,
            "-Wl,--wrap=socket", "-Wl,--wrap=getsockopt",
            str(NATIVE / "test/firewall_live_test.c"),
            str(NATIVE / "src/firewall_live.c"),
            "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stderr

    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)

    assert result.returncode == 0, result.stderr
    answers = dict(line.split("=", 1) for line in result.stdout.splitlines())
    expected = {
        f"{family}_{name}": state
        for family in ("v4", "v6")
        for name, state in EXPECTED_LIVE.items()
    }
    expected.update(
        classify_short_table="unknown",
        classify_underflow_outside="unknown",
        classify_bad_family="unknown",
    )
    assert answers == expected

"""The self-test's firewall verdict holds now and after the next boot.

A station whose firewall was switched off (INPUT policy ACCEPT, no dropping
rule) has every port open, but the self-test only looked for the managed
block in the boot script and reported ``ipv4_media_ports_missing``, sending
the user to the firewall while live view failed for another reason. The
verdict now follows the boot script where it filters (it closes the ports
again at the next boot, whatever the kernel holds now) and the kernel's
filter table where no script filters. A state that cannot be read is
reported as unknown, never as missing.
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
BEGIN = "# c300x-native-agent firewall begin\n"
END = "# c300x-native-agent firewall end\n"
# Shaped like the vendor scripts of 1.7.19, 2.0.2, 3.0.6 and C100X 1.5.8.
VENDOR = (
    "#!/bin/bash\niptables -F INPUT\n"
    "iptables -A INPUT -i wlan0 -m conntrack --ctstate INVALID -j DROP\n"
    "for i in 22 5061 20000; do\n"
    "\tiptables -A INPUT -p tcp -m tcp --dport $i -j ACCEPT\n"
    "done\n"
    "iptables -P INPUT DROP\niptables -F FORWARD\niptables -P FORWARD DROP\n"
    "iptables -P OUTPUT ACCEPT\n"
)
COMMENTS_ONLY = "#!/bin/sh\n# stock firewall, switched off\n\n  # iptables -P INPUT DROP\n"
SCRIPTS = {
    "patched": VENDOR + BEGIN + END,
    "vendor": VENDOR,
    "partial": VENDOR + BEGIN,
    "reject-rule": "#!/bin/sh\niptables -A INPUT -p tcp --dport 21 -j REJECT\n",
    # Lets everything in, but only a script that runs no command is judged.
    "accepting": "#!/bin/sh\niptables -F INPUT\niptables -P INPUT ACCEPT\n",
    "exit-only": "#!/bin/sh\nexit 0\n",
    "comments-only": COMMENTS_ONLY,
    "partial-comments-only": COMMENTS_ONLY + BEGIN,
    "no-script": None,
    "unreadable": "<directory>",
    # The vendor scripts are mode 0100 on all four firmwares: only root, as
    # the agent runs, reads them.
    "exec-only": "<exec-only>",
    "over-cap": "#!/bin/sh\n" + "# padding\n" * 5000,
    "restore": "#!/bin/sh\niptables-restore < /etc/iptables/iptables.rules\n",
    "sourced": "#!/bin/sh\n. /etc/firewall.d/rules\n",
}
# What the boot script decides; "live" hands the verdict to the kernel.
SCRIPT_VERDICT = {
    "patched": "open",
    "vendor": "missing",
    "partial": "missing",
    "reject-rule": "missing",
    "accepting": "missing",
    "exit-only": "missing",
    "comments-only": "live",
    "partial-comments-only": "live",
    "no-script": "live",
    "unreadable": "unknown",
    "exec-only": "missing" if os.geteuid() == 0 else "unknown",
    "over-cap": "unknown",
    "restore": "missing",
    "sourced": "missing",
}
SCRIPT_FILTER = {
    "patched": "on", "vendor": "on", "partial": "on", "reject-rule": "on",
    "accepting": "on", "exit-only": "on", "comments-only": "off",
    "partial-comments-only": "off", "no-script": "off", "unreadable": "unknown",
    "exec-only": "on" if os.geteuid() == 0 else "unknown", "over-cap": "unknown",
    "restore": "on", "sourced": "on",
}
LIVE_VERDICT = {"off": "open", "on": "missing", "unknown": "unknown"}
IPV4 = {
    "open": (True, "media_ports_open", "talkback_rtp_ready"),
    "missing": (False, "ipv4_media_ports_missing", "talkback_rtp_firewall_missing"),
    "unknown": (None, "ipv4_media_ports_unknown", "talkback_rtp_firewall_unknown"),
}
IPV6 = {
    "open": "media_ports_open",
    "missing": "media_ports_open_ipv6_optional_missing",
    "unknown": "media_ports_open_ipv6_optional_unknown",
}


@pytest.fixture(scope="module")
def self_test_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("self-test-firewall") / "self-test-firewall"
    subprocess.run(
        [
            "gcc", *BASE_FLAGS,
            str(NATIVE / "test/self_test_firewall_test.c"),
            str(NATIVE / "src/self_test.c"),
            str(NATIVE / "src/firewall_script.c"),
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
    elif content == "<exec-only>":
        path.write_text(VENDOR, encoding="utf-8")
        path.chmod(0o100)
    elif content is not None:
        path.write_text(content, encoding="utf-8")
    return path


def _expected(script: str, live: str) -> str:
    verdict = SCRIPT_VERDICT[script]
    return LIVE_VERDICT[live] if verdict == "live" else verdict


@pytest.mark.parametrize("live", ["off", "on", "unknown"])
@pytest.mark.parametrize("script", list(SCRIPTS))
def test_self_test_ipv4_media_ports_hold_after_the_next_boot(
    self_test_binary: Path, tmp_path: Path, script: str, live: str
) -> None:
    ipv4 = _script(tmp_path, "iptables", SCRIPTS[script])

    result = subprocess.run(
        [str(self_test_binary), str(ipv4), str(tmp_path / "iptables6"), "0"],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_FILTER4": live, "C300X_TEST_FILTER6": "on"},
    )

    payload = json.loads(result.stdout)
    checks = payload["self_test"]["checks"]
    firewall = checks["firewall"]
    ok, reason, talkback = IPV4[_expected(script, live)]
    assert (firewall["ok"], firewall["reason"]) == (ok, reason)
    assert (checks["talkback_rtp"]["ok"], checks["talkback_rtp"]["reason"]) == (ok, talkback)
    assert firewall["ipv4_filter"] == live
    assert firewall["ipv4_script_filter"] == SCRIPT_FILTER[script]
    assert (firewall["ipv6_filter"], firewall["ipv6_script_filter"]) == ("not_checked", "not_checked")
    assert payload["live_reads"] == 1
    # Media user, routing, RTSP and startup are fine: the firewall decides.
    assert payload["self_test"]["ok"] is (ok is True)


@pytest.mark.parametrize("live", ["off", "on", "unknown"])
@pytest.mark.parametrize("script", list(SCRIPTS))
def test_self_test_optional_ipv6_holds_after_the_next_boot(
    self_test_binary: Path, tmp_path: Path, script: str, live: str
) -> None:
    ipv4 = _script(tmp_path, "iptables", SCRIPTS["patched"])
    content = SCRIPTS[script]
    if content is not None and not content.startswith("<"):
        content = content.replace("iptables", "ip6tables").replace(
            "c300x-native-agent firewall", "c300x-native-agent ipv6 firewall"
        )
    ipv6 = _script(tmp_path, "iptables6", content)

    result = subprocess.run(
        [str(self_test_binary), str(ipv4), str(ipv6), "1"],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_FILTER4": "unknown", "C300X_TEST_FILTER6": live},
    )

    payload = json.loads(result.stdout)
    firewall = payload["self_test"]["checks"]["firewall"]
    assert (firewall["ok"], firewall["reason"]) == (True, IPV6[_expected(script, live)])
    assert firewall["ipv6_filter"] == live
    assert firewall["ipv6_script_filter"] == SCRIPT_FILTER[script]
    assert payload["live_reads"] == 2
    assert payload["self_test"]["ok"] is True


# A script is "off" only when it provably runs no command. Every way to
# hide a firewall command from a text search must read "on".
SCRIPT_TEXT = {
    b"": "off",
    b"#!/bin/sh\n# stock firewall\n": "off",
    b"#!/bin/bash \r\n\n   # indented\n\t# tab\r\n# no final newline": "off",
    b"# iptables -P INPUT DROP\n# -j REJECT\n": "off",
    b"#!/bin/sh -e\n": "on",
    b"#!/usr/sbin/iptables-restore\n# *filter\n": "on",
    b"#!/bin/sh\n#\0\n": "on",
    b"# comment\0\niptables -P INPUT DROP\n": "on",
    b"\0": "on",
    b"exit 0\n": "on",
    b"echo hello\n": "on",
    b". /etc/firewall.d/rules\n": "on",
    b"source /etc/firewall\n": "on",
    b"sh /etc/firewall\n": "on",
    b"run-parts /etc/firewall.d\n": "on",
    b"IPT=iptables; $IPT -P INPUT DROP\n": "on",
    b"f() { iptables -P INPUT DROP; }\nf\n": "on",
    b'echo "# x ; y" # iptables\n': "on",
    b"iptables -A INPUT --jump=DROP\n": "on",
    b"iptables -A INPUT -jDROP\n": "on",
    b"iptables --policy=INPUT DROP\n": "on",
    b"iptables -PINPUT DROP\n": "on",
    b"eval ipt''ables -P INPUT D''ROP\n": "on",
    b"  iptables -P INPUT DROP\n": "on",
    b"\\\n# continued\n": "on",
}


def test_boot_script_filter_is_off_only_without_a_command(tmp_path: Path) -> None:
    binary = tmp_path / "firewall-script"
    subprocess.run(
        [
            "gcc", *BASE_FLAGS, "-pedantic", "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(NATIVE / "test/firewall_script_test.c"),
            str(NATIVE / "src/firewall_script.c"),
            str(NATIVE / "src/firewall_live.c"),
            "-o", str(binary),
        ],
        check=True, capture_output=True, text=True,
    )

    answers = {
        script: subprocess.run(
            [str(binary)], input=script, check=True, capture_output=True
        ).stdout.decode().strip()
        for script in SCRIPT_TEXT
    }

    assert answers == SCRIPT_TEXT


EXPECTED_LIVE = {
    "firewall_off": "off",
    "accept_rules_only": "off",
    "vendor_filter": "on",
    "drop_policy_only": "on",
    "accept_policy_drop_rule": "on",
    "accept_policy_reject_rule": "on",
    "accept_policy_jump": "on",
    "counter_rule_accept_policy": "off",
    "counter_rule_drop_policy": "on",
    "jump_past_next_entry": "on",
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
    "next_offset_beyond_table": "unknown",
    "target_size_beyond_entry": "unknown",
    "named_target_below_header_size": "unknown",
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

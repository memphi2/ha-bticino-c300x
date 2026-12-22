"""Active IPv4 media-port verdicts and separate boot-script diagnostics."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

# The archive's objects report undefined behaviour and go on; stop at the first,
# as the tests' own files do with -fno-sanitize-recover.
HALTING = {**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"}

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
BASE_FLAGS = [
    "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
    "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
    "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
]
BEGIN = "# c300x-native-agent firewall begin\n"
END = "# c300x-native-agent firewall end\n"
PORTS = (("tcp", 8091), ("tcp", 6554), ("udp", 40004))


def _block(ipv6: bool = False, video: bool = True) -> str:
    """The managed block as firewall_routes.c and bootstrap_firewall.sh write it."""
    tool, add = ("ip6tables", "-I INPUT 1") if ipv6 else ("iptables", "-A INPUT")
    rules = [f"-p {proto} --dport {port}" for proto, port in PORTS[: 3 if video else 1]]
    if ipv6:
        rules[1:1] = ["-p tcp --sport 8091"]
        rules.insert(0, "-p ipv6-icmp")
    text = (
        f"# c300x-native-agent {'ipv6 ' if ipv6 else ''}firewall begin\n"
        "# Managed by c300x-native-agent. Opens the configured API and media ports.\n"
        f"if command -v {tool} >/dev/null 2>&1; then\n"
    )
    for rule in rules:
        text += (
            f"    if ! {tool} -C INPUT {rule} -j ACCEPT 2>/dev/null; then\n"
            f"        {tool} {add} {rule} -j ACCEPT\n    fi\n"
        )
    return text + f"fi\n# c300x-native-agent {'ipv6 ' if ipv6 else ''}firewall end\n"


BLOCK = _block()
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
    "patched": VENDOR + "<block>",
    "patched-path": VENDOR.replace("#!/bin/bash\n", "#!/bin/bash\nPATH=/usr/sbin:/sbin:/usr/bin:/bin\n") + "<block>",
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
    # The IPv4 block appends its rules: a catch-all DROP ahead of it wins.
    # The IPv6 block inserts its rules at the top of INPUT.
    "patched-drop-before": VENDOR + "iptables -A INPUT -j DROP\n<block>",
    "patched-insert-after": VENDOR + "<block>iptables -I INPUT 1 -j REJECT\n",
    "patched-unclassified": VENDOR + "echo starting\n<block>",
    # A block written while video was off opens only the API port.
    "patched-without-video": VENDOR + "<block-without-video>",
}
# What the boot script decides; "live" hands the verdict to the kernel.
SCRIPT_VERDICT = {
    "patched": "open",
    "patched-path": "unknown",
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
    # The block is there, but a rule of the station's own stops the ports:
    # applying the Firewall switch again would not help.
    "patched-drop-before": "blocked",
    "patched-insert-after": "blocked",
    "patched-unclassified": "unknown",
    "patched-without-video": "missing",
}
SCRIPT_FILTER = {
    "patched": "on", "patched-path": "on", "vendor": "on", "partial": "on", "reject-rule": "on",
    "accepting": "on", "exit-only": "on", "comments-only": "off",
    "partial-comments-only": "off", "no-script": "off", "unreadable": "unknown",
    "exec-only": "on" if os.geteuid() == 0 else "unknown", "over-cap": "unknown",
    "restore": "on", "sourced": "on", "patched-drop-before": "on",
    "patched-insert-after": "on", "patched-unclassified": "on", "patched-without-video": "on",
}
LIVE_VERDICT = {"off": "open", "on": "missing", "unknown": "unknown"}
IPV4 = {
    "open": (True, "media_ports_open", "talkback_rtp_ready"),
    "missing": (False, "ipv4_media_ports_missing", "talkback_rtp_firewall_missing"),
    "unknown": (None, "ipv4_media_ports_unknown", "talkback_rtp_firewall_unknown"),
    "blocked": (False, "ipv4_media_ports_blocked_before_block", "talkback_rtp_blocked_before_block"),
}
IPV6 = {
    "open": "media_ports_open",
    "missing": "media_ports_open_ipv6_optional_missing",
    "unknown": "media_ports_open_ipv6_optional_unknown",
    "blocked": "media_ports_open_ipv6_optional_missing",
}


@pytest.fixture(scope="module")
def self_test_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("self-test-firewall") / "self-test-firewall"
    subprocess.run(
        [
            "gcc", *BASE_FLAGS,
            str(NATIVE / "test/self_test_firewall_test.c"),
            str(agent_archive(exclude=("device_user", "device_routing"))), "-pthread", "-ldl",
            "-o", str(binary),
        ],
        check=True, capture_output=True, text=True,
    )
    return binary


def _script(tmp_path: Path, name: str, content: str | None, ipv6: bool = False) -> Path:
    path = tmp_path / name
    if content is not None:
        content = content.replace("<block>", _block(ipv6)).replace(
            "<block-without-video>", _block(ipv6, video=False)
        )
    if content == "<directory>":
        path.mkdir()
    elif content == "<exec-only>":
        path.write_text(VENDOR, encoding="utf-8")
        path.chmod(0o100)
    elif content is not None:
        path.write_text(content, encoding="utf-8")
    return path


def _expected(script: str, live: str, verdicts: dict[str, str] = SCRIPT_VERDICT) -> str:
    verdict = verdicts[script]
    return LIVE_VERDICT[live] if verdict == "live" else verdict


@pytest.mark.parametrize("live", ["off", "on", "unknown"])
@pytest.mark.parametrize("script", list(SCRIPTS))
def test_ipv4_media_readiness_follows_live_ports_not_boot_script(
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
    verdict = LIVE_VERDICT[live]
    if verdict == "missing" and SCRIPT_VERDICT[script] == "blocked":
        verdict = "blocked"
    ok, reason, talkback = IPV4[verdict]
    assert (firewall["ok"], firewall["reason"]) == (ok, reason)
    assert (checks["talkback_rtp"]["ok"], checks["talkback_rtp"]["reason"]) == (ok, talkback)
    assert firewall["ipv4_filter"] == live
    assert firewall["ipv4_script_filter"] == SCRIPT_FILTER[script]
    assert (firewall["ipv6_filter"], firewall["ipv6_script_filter"]) == ("not_checked", "not_checked")
    assert payload["live_reads"] == 1
    # Media user, routing, RTSP and startup are fine: the firewall decides.
    assert payload["self_test"]["ok"] is (ok is not False)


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
    ipv6 = _script(tmp_path, "iptables6", content, ipv6=True)

    result = subprocess.run(
        [str(self_test_binary), str(ipv4), str(ipv6), "1"],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_FILTER4": "off", "C300X_TEST_FILTER6": live},
    )

    payload = json.loads(result.stdout)
    firewall = payload["self_test"]["checks"]["firewall"]
    assert (firewall["ok"], firewall["reason"]) == (True, IPV6[_expected(script, live)])
    assert firewall["ipv6_filter"] == live
    assert firewall["ipv6_script_filter"] == SCRIPT_FILTER[script]
    assert payload["live_reads"] == 2
    assert payload["self_test"]["ok"] is True


@pytest.mark.parametrize(("content", "state"), [
    (VENDOR, "original"), (VENDOR + "<block>", "patched"), (VENDOR + BEGIN, "partial"),
    # An end marker without its begin is a block cut off as well, as the firewall route reads it.
    (VENDOR + END, "partial"), (END + VENDOR + BEGIN, "partial"), (None, "missing"),
])
def test_self_test_reads_the_block_as_the_firewall_route(
    self_test_binary: Path, tmp_path: Path, content: str | None, state: str
) -> None:
    ipv4 = _script(tmp_path, "iptables", content)
    ipv6 = _script(tmp_path, "iptables6", None if content is None else content.replace(
        "iptables", "ip6tables").replace("c300x-native-agent firewall", "c300x-native-agent ipv6 firewall"),
        ipv6=True)

    result = subprocess.run(
        [str(self_test_binary), str(ipv4), str(ipv6), "1"],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_FILTER4": "on", "C300X_TEST_FILTER6": "on"},
    )

    firewall = json.loads(result.stdout)["self_test"]["checks"]["firewall"]
    assert (firewall["ipv4_state"], firewall["ipv6_state"]) == (state, state)
    source = (NATIVE / "src/self_test.c").read_text(encoding="utf-8")
    assert "c300x_firewall_state_for_content(family, " in source and "firewall begin" not in source


@pytest.mark.parametrize("ipv6_enabled", ["0", "1"])
def test_self_test_reads_the_boot_scripts_with_video_off(
    self_test_binary: Path, tmp_path: Path, ipv6_enabled: str
) -> None:
    ipv4 = _script(tmp_path, "iptables", SCRIPTS["vendor"])
    ipv6 = _script(tmp_path, "iptables6", COMMENTS_ONLY)

    result = subprocess.run(
        [str(self_test_binary), str(ipv4), str(ipv6), ipv6_enabled],
        check=True, capture_output=True, text=True,
        env={**os.environ, "C300X_TEST_VIDEO": "0", "C300X_TEST_FILTER4": "on", "C300X_TEST_FILTER6": "on"},
    )

    payload = json.loads(result.stdout)
    firewall = payload["self_test"]["checks"]["firewall"]
    # The scripts are read either way; the kernel only with video on.
    assert firewall["ipv4_script_filter"] == "on"
    assert firewall["ipv6_script_filter"] == ("off" if ipv6_enabled == "1" else "not_checked")
    assert (firewall["ipv4_filter"], firewall["ipv6_filter"]) == ("not_checked", "not_checked")
    assert payload["live_reads"] == 0


# A script is "off" only when it provably runs no command. Every way to
# hide a firewall command from a text search must read "on".
SCRIPT_TEXT = {
    b"": "off",
    b"#!/bin/sh\n# stock firewall\n": "off",
    b"#!/bin/bash \n\n   # indented\n\t# tab\r\n# no final newline": "off",
    # The shell reads a \r as part of a word: "\r#x" is a command.
    b"#!/bin/bash\r\n# comment\n": "on",
    b"#!/bin/sh\n\r#x;iptables -P INPUT DROP\n": "on",
    b"\r\n": "on",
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
            str(agent_archive(sanitize=True)), "-pthread", "-ldl",
            "-o", str(binary),
        ],
        check=True, capture_output=True, text=True,
    )

    answers = {
        script: subprocess.run(
            [str(binary)], input=script, check=True, capture_output=True, env=HALTING,
        ).stdout.decode().strip()
        for script in SCRIPT_TEXT
    }

    assert answers == SCRIPT_TEXT


# Shaped like the 3.0.6 script: variables, loops over them, nested loops.
VENDOR_306 = (
    "#!/bin/bash\n\nLO=lo\nINTERFACES=\"wlan0\"\nTRUSTED_IFACE=usb0\n"
    "iptables -F INPUT\nfor i in $INTERFACES\ndo\n"
    "\tiptables -A INPUT -i $i -m conntrack --ctstate INVALID -j DROP\ndone\n"
    "for i in 3 4 8 11; do\n"
    "    iptables  -A INPUT -p icmp --icmp-type $i -m state --state NEW,ESTABLISHED,RELATED"
    " -m limit --limit 1/second -j ACCEPT\ndone\n"
    "iptables -A INPUT -p icmp -j DROP\niptables  -A INPUT -i $LO -j ACCEPT\n"
    "iptables -A INPUT -p tcp -m tcp --tcp-flags SYN,ACK,PSH ACK,PSH -j ACCEPT\n"
    "for j in $INTERFACES; do\n\tfor i in 554 5061; do\n"
    "\t\tiptables  -A INPUT -i $j -p tcp -m tcp --dport $i -j ACCEPT\n\tdone\ndone\n"
    "iptables -P INPUT DROP\niptables -F FORWARD\niptables -P FORWARD DROP\n"
)
# Shaped like the C100X script: DROP rules narrowed to ports.
VENDOR_C100X = (
    "#!/bin/bash\niptables -F INPUT\niptables -Z INPUT\n"
    "for port in 20000 20005 40000 40005; do\n"
    "\tiptables -A INPUT -p tcp -i usb0 --dport $port -j ACCEPT\n"
    "\tiptables -A INPUT -p tcp --dport $port -j DROP\ndone\n"
    "\tiptables -A INPUT -i wlan0 -p tcp -m tcp --dport 21 -j DROP\n"
    "iptables -P INPUT DROP\n"
)
# 1: the block's ACCEPT rules are reached, 0: an INPUT DROP or REJECT that
# could match 8091, 6554 or 40004 sits ahead of them, -1: a line the check
# cannot classify, -2: the block lacks a port's rule.
BLOCK_TEXT = {
    (VENDOR + BLOCK).encode(): 1,
    (VENDOR_306 + "\n" + BLOCK).encode(): 1,
    (VENDOR_C100X + BLOCK).encode(): 1,
    (VENDOR + BLOCK + "iptables -A INPUT -j DROP\n").encode(): 1,
    (VENDOR + BLOCK + "iptables -F FORWARD\niptables -P INPUT DROP\niptables -P OUTPUT ACCEPT\n").encode(): 1,
    b"iptables -A INPUT -i usb0 -p tcp --dport 21 -j REJECT\n" + BLOCK.encode(): 1,
    b"iptables -A INPUT -m state --state INVALID -j DROP\n" + BLOCK.encode(): 1,
    b"iptables -A INPUT -m conntrack --ctstate INVALID -j DROP\n" + BLOCK.encode(): 1,
    b"iptables -A INPUT -p icmp -j DROP\n" + BLOCK.encode(): 1,
    b"iptables -A INPUT -m multiport --dports 20,21,1000:2000 -j DROP\n" + BLOCK.encode(): 1,
    b"iptables -t filter -A INPUT -p tcp --dport 21 -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -t filter -p tcp --dport 21 -j DROP\n" + BLOCK.encode(): 1,
    b"for i in 20 21; do\n\tfor p in 40000 40005; do\n"
    b"\t\tiptables -A INPUT -p tcp --dport $p -j DROP\n\tdone\n"
    b"\tiptables -A INPUT -p tcp --dport $i -j DROP\ndone\n" + BLOCK.encode(): 1,
    b"iptables -N SSH\niptables -A SSH -j DROP\n" + BLOCK.encode(): 1,
    b"if_name=wlan0\niptables -A INPUT -i $if_name -p icmp -j DROP\n" + BLOCK.encode(): 1,
    # The xtables lock options and trailing comments change no rule.
    b"iptables -w -A INPUT -p icmp -j DROP\n" + BLOCK.encode(): 1,
    b"iptables -W 100000 -A INPUT -w 5 -p icmp -j DROP\n" + BLOCK.encode(): 1,
    b"iptables --wait --wait-interval 50 -A INPUT -p icmp -j DROP\n" + BLOCK.encode(): 1,
    b"iptables -A INPUT -p icmp -j DROP # ICMP only\n" + BLOCK.encode(): 1,
    b"for i in 21 22; do # telnet, ftp\n\tiptables -A INPUT -p tcp --dport $i -j DROP\t# no\ndone # end\n"
    + BLOCK.encode(): 1,
    b"iptables -w 5 -A INPUT -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT --wait -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -j DROP # \"\n" + BLOCK.encode(): 0,
    # A match inside the comment does not narrow the rule.
    b"iptables -A INPUT -j DROP #-p icmp\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -j DROP # --dport 21\n" + BLOCK.encode(): 0,
    # "-i -w" names an interface: -w is no lock option there.
    b"iptables -A INPUT -i -w -j DROP\n" + BLOCK.encode(): 0,
    # Same for the second value of --tcp-flags (not judged: unknown).
    b"iptables -A INPUT -p tcp --tcp-flags SYN -w -j DROP\n" + BLOCK.encode(): -1,
    # Something stops the ports ahead of the block's rules.
    b"iptables -A INPUT -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -I INPUT -j REJECT\n" + BLOCK.encode(): 0,
    b"iptables --append INPUT --jump DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -i wlan0 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -s 198.51.100.1 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -m state --state NEW -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -m state --state new -j DROP\n" + BLOCK.encode(): 0,
    # The handshake's second packet is ESTABLISHED: the connection never opens.
    b"iptables -P INPUT DROP\niptables -A INPUT -m state --state ESTABLISHED -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -m conntrack --ctstate N -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -m state ! --state ESTABLISHED -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p tcp -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p udp -m udp -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p ! icmp -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT ! -p icmp -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p udp --dport 40004 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p tcp --dport 6000:7000 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p tcp --dport 017652 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -m multiport --dports 20,8091 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p tcp ! --dport 22 -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p tcp --tcp-flags SYN SYN -j DROP\n" + BLOCK.encode(): 0,
    b"iptables -A INPUT -p tcp --sport 1024:65535 -j DROP\n" + BLOCK.encode(): 0,
    b"for i in 21 6554; do\n\tiptables -A INPUT -p tcp --dport $i -j DROP\ndone\n" + BLOCK.encode(): 0,
    (BLOCK + "iptables -I INPUT 1 -j REJECT\n").encode(): 0,
    # The -C in the block finds the earlier ACCEPT and adds nothing.
    b"iptables -A INPUT -j DROP\niptables -A INPUT -p tcp --dport 8091 -j ACCEPT\n" + BLOCK.encode(): 0,
    # The block must open every port (-2: incomplete, the switch rewrites it).
    (VENDOR + _block(video=False)).encode(): -2,
    (VENDOR + BLOCK.replace("6554", "6555")).encode(): -2,
    ("iptables -A INPUT -j DROP\n" + VENDOR.split("\n", 1)[1] + _block(video=False)).encode(): 0,
    # Lines the check cannot classify.
    b"iptables -A INPUT -j SSH\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -j RETURN\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -jDROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT --jump=DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT --jum DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -p tcp --j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT --g SSH\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -vj DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -p tcp -nj REJECT\n" + BLOCK.encode(): -1,
    b"iptables -w x -A INPUT -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -W -A INPUT -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -j DROP -W\n" + BLOCK.encode(): -1,
    b"iptables --wait=5 -A INPUT -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -w5 -A INPUT -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -w $n -A INPUT -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -j $T\n" + BLOCK.encode(): -1,
    b"iptables -A $CHAIN -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -p $P -j DROP\n" + BLOCK.encode(): -1,
    b"j=-j\niptables -A INPUT $j DROP\n" + BLOCK.encode(): -1,
    b"for x in -j; do\n\tiptables -A INPUT $x DROP\ndone\n" + BLOCK.encode(): -1,
    b"empty=\niptables -A INPUT -i $empty -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A PREROUTING -t raw -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -P PREROUTING DROP -t raw\n" + BLOCK.encode(): -1,
    (BLOCK + "iptables -A INPUT -t mangle -j DROP\n").encode(): -1,
    b"iptables -A INPUT --table mangle -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -P OUTPUT DROP\n" + BLOCK.encode(): -1,
    b"iptables -A OUTPUT -p tcp --sport 8091 -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -D INPUT 1\n" + BLOCK.encode(): -1,
    b"$IPT -A INPUT -j DROP\n" + BLOCK.encode(): -1,
    b"IPT=iptables\n" + BLOCK.encode(): -1,
    b"PATH=/nonexistent\n" + BLOCK.encode(): -1,
    b"for p in 21; do\n\tp=8091\n\tiptables -A INPUT -p tcp --dport $p -j DROP\ndone\n" + BLOCK.encode(): -1,
    b"for p in 21; do\n\tfor p in 8091; do\n\t\tiptables -A INPUT -p tcp --dport 22 -j ACCEPT\n"
    b"\tdone\n\tiptables -A INPUT -p tcp --dport $p -j DROP\ndone\n" + BLOCK.encode(): -1,
    b"for p in 21 8091; do\n\tiptables -A INPUT -p tcp --dport 22 -j ACCEPT\ndone\n"
    b"iptables -A INPUT -p tcp --dport $p -j DROP\n" + BLOCK.encode(): -1,
    b"echo hello\n" + BLOCK.encode(): -1,
    b"exit 0\n" + BLOCK.encode(): -1,
    b". /etc/firewall.d/rules\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -p tcp --dport 21 -j DROP#x\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -p tcp --dport 21 -j DROP; iptables -P INPUT DROP\n" + BLOCK.encode(): -1,
    b"iptables-restore < /etc/rules\n" + BLOCK.encode(): -1,
    b"#!/bin/sh -e\n" + BLOCK.encode(): -1,
    b"\r#x;iptables -I INPUT 1 -j DROP\n" + BLOCK.encode(): -1,
    b"iptables -A INPUT -p icmp -j DROP\r\n" + BLOCK.encode(): -1,
    (BLOCK + "iptables -F INPUT\n").encode(): -1,
    (BLOCK + "iptables -F\n").encode(): -1,
    (BLOCK + BLOCK).encode(): -1,
    BLOCK.replace("fi\n#", "#").encode(): -1,
    BLOCK.replace("        iptables -A INPUT -p tcp --dport 8091", "        iptables -I INPUT 1 -j DROP\n"
                  "        iptables -A INPUT -p tcp --dport 8091").encode(): -1,
    b"# x\0\n" + BLOCK.encode(): -1,
    b"x" + BLOCK.encode(): -1,
    BEGIN.encode(): -1,
    b"done\n" + BLOCK.encode(): -1,
    b"for i in 1 2; do\n" + BLOCK.encode() + b"done\n": -1,
    b"for i in 1 2; do\n" + BLOCK.encode(): -1,
    b"for i in 1 2 do\n" + BLOCK.encode(): -1,
    b"while true; do\n" + BLOCK.encode(): -1,
    # Loop variables follow the assignment's name rule.
    b"iptables -P INPUT DROP\nfor PATH in /nonexistent; do\n\tiptables -A INPUT -p icmp -j ACCEPT\ndone\n"
    + BLOCK.encode(): -1,
    b"x=wlan0x-jxDROP\nfor IFS in x; do\n\tiptables -A INPUT -p icmp -j ACCEPT\ndone\n"
    b"iptables -A INPUT -i $x\n" + BLOCK.encode(): -1,
    # Shell syntax errors stop the script before the block.
    b"iptables -P INPUT DROP\ndo\n" + BLOCK.encode(): -1,
    b"for i in 1; do\ndo\n\tiptables -A INPUT -p icmp -j ACCEPT\ndone\n" + BLOCK.encode(): -1,
    b"for i in 1\n\tiptables -A INPUT -p icmp -j ACCEPT\ndone\n" + BLOCK.encode(): -1,
    b"for i in 1\ndone\n" + BLOCK.encode(): -1,
    b"for i in 1; do\n\t# nothing\ndone\n" + BLOCK.encode(): -1,
    b"for i in 1\n# list ends\n\ndo\n\tiptables -A INPUT -p icmp -j ACCEPT\ndone\n" + BLOCK.encode(): 1,
    (BEGIN + "if command -v iptables >/dev/null 2>&1; then\nfi\n" + END).encode(): -1,
    BLOCK.replace("then\n        iptables -A INPUT -p tcp --dport 6554", "then\n        iptables -A INPUT -p tcp --dport 6555")
    .encode(): -1,
    # Each guard must look for the rule it wraps.
    BLOCK.replace("-C INPUT -p tcp --dport 6554", "-C INPUT -p tcp --dport 8091").encode(): -1,
    BLOCK.replace("    fi\n    if ! iptables -C INPUT -p udp", "    if ! iptables -C INPUT -p udp").encode(): -1,
    BLOCK.replace("        iptables -A INPUT -p udp --dport 40004 -j ACCEPT\n", "").encode(): -1,
    BLOCK.replace("        iptables -A INPUT -p udp", "        iptables -I INPUT 1 -p udp").encode(): -1,
    b"iptables -A INPUT" + b" -m x" * 40 + b" -j DROP\n" + BLOCK.encode(): -1,
}


def test_patched_block_is_reached_only_without_a_drop_ahead(tmp_path: Path) -> None:
    binary = tmp_path / "firewall-block"
    subprocess.run(
        [
            "gcc", *BASE_FLAGS, "-pedantic", "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(NATIVE / "test/firewall_block_test.c"),
            str(agent_archive(sanitize=True)), "-pthread", "-ldl",
            "-o", str(binary),
        ],
        check=True, capture_output=True, text=True,
    )

    def reached(family: str, script: bytes) -> int:
        result = subprocess.run([str(binary), family], input=script, check=True, capture_output=True, env=HALTING)
        return int(result.stdout)

    assert {script: reached("4", script) for script in BLOCK_TEXT} == BLOCK_TEXT
    # The IPv6 block inserts its rules, but only those -C does not find.
    ipv6 = _block(ipv6=True).encode()
    assert [
        reached("6", script)
        for script in (
            VENDOR.replace("iptables", "ip6tables").encode() + ipv6,
            b"ip6tables -A INPUT -j DROP\n" + ipv6,
            ipv6 + b"ip6tables -I INPUT 1 -j REJECT\n",
            ipv6 + b"ip6tables -A INPUT -j REJECT\n",
            BLOCK.encode(),
        )
    ] == [1, 0, 0, 1, -1]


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
    # The replies leave through filter OUTPUT; raw and mangle see both ways.
    "output_drop_policy": "unknown",
    "output_drop_rule": "unknown",
    "output_reject_rule": "unknown",
    "output_accept_rule": "off",
    "raw_mangle_accept": "off",
    "raw_drop_rule": "unknown",
    "raw_drop_policy": "unknown",
    "mangle_output_drop": "unknown",
    "mangle_mark_rule": "unknown",
    "mangle_forward_drop": "off",
    "mangle_info_refused": "unknown",
    "raw_entries_refused": "unknown",
    "input_on_raw_drop": "on",
    "no_filter_table_raw_drop": "unknown",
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
            str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl",
            "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stderr

    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10, env=HALTING)

    assert result.returncode == 0, result.stderr
    answers = dict(line.split("=", 1) for line in result.stdout.splitlines())
    expected = {
        f"{family}_{name}": state
        for family in ("v4", "v6")
        for name, state in EXPECTED_LIVE.items()
    }
    expected.update(
        media_0="1,1,1",
        media_1="1,1,0",
        media_2="1,0,1",
        media_3="-1,-1,-1",
        classify_short_table="unknown",
        classify_underflow_outside="unknown",
        classify_bad_family="unknown",
    )
    assert answers == expected

"""The firewall routes answer and write exactly what the recorded agent did.

Every route of both families (GET status, POST apply, POST restore) runs
through the unmodified host agent over HTTP for each state a station can be
in and each refusal. The recording in tests/fixtures holds, per request, the
HTTP status, the body as sent, the bytes and mode of the four files (script
and backup of both families) and the iptables/ip6tables commands the agent
ran. A change to the firewall code must leave all of it as it is. Each agent
setting is a case of its own, compared with its part of the recording.

`C300X_FIREWALL_GOLDEN_RECORD=1` writes each case's part of the recording
instead of comparing; that is only right when the routes are meant to change.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import subprocess
from http.client import HTTPConnection
from pathlib import Path

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import TOKEN, free_tcp_ports, wait_for_health

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "firewall_routes_golden.txt"
MAINTENANCE = "maintenance-token"
BUFFER = 49152  # C300X_FIREWALL_BUFFER_SIZE
STOCK = "#!/bin/sh\n# stock firewall\niptables -P INPUT DROP\n"

FAMILIES = {
    "ipv4": {
        "route": "/api/v1/maintenance/firewall", "file": "etc4/iptables", "backup": "saved4/iptables",
        "apply": "apply_firewall", "restore": "restore_firewall",
        "begin": "# c300x-native-agent firewall begin", "end": "# c300x-native-agent firewall end",
        "other": "ipv6",
    },
    "ipv6": {
        "route": "/api/v1/maintenance/ipv6-firewall", "file": "etc6/iptables6", "backup": "saved6/iptables6",
        "apply": "apply_ipv6_firewall", "restore": "restore_ipv6_firewall",
        "begin": "# c300x-native-agent ipv6 firewall begin", "end": "# c300x-native-agent ipv6 firewall end",
        "other": "ipv4",
    },
}

# What the two command stand-ins do: name -> exit status of a -C call and of every other call.
TOOLS = {"adds": (1, 0), "has_rules": (0, 0), "refuses": (1, 1), "absent": None}

# The agents: (video, ipv4 enabled, ipv6 enabled, maintenance enabled).
AGENTS = {
    "video_off": (False, True, True, True),
    "video_on": (True, True, True, True),
    "both_disabled": (False, False, False, True),
    "ipv4_only": (False, True, False, True),
    "ipv6_only": (False, False, True, True),
    "maintenance_off": (False, True, True, False),
}

GET, APPLY, RESTORE = "status", "apply", "restore"


def _block(family: str, body: str = "    true\n") -> str:
    names = FAMILIES[family]
    return f"{names['begin']}\nif command -v x >/dev/null 2>&1; then\n{body}fi\n{names['end']}\n"


def _scenarios(family: str) -> list[dict]:
    """State and requests, the same list for both families."""

    names = FAMILIES[family]
    other = names["other"]
    flow = [GET, APPLY, GET, APPLY, RESTORE, GET, RESTORE, GET]
    return [
        {"name": "round_trip", "file": STOCK, "steps": flow},
        {"name": "round_trip_rules_present", "file": STOCK, "tools": "has_rules", "steps": flow},
        {"name": "round_trip_no_tool", "file": STOCK, "tools": "absent", "steps": flow},
        {"name": "round_trip_read_only_script", "file": STOCK, "mode": 0o500, "steps": flow},
        {"name": "missing_file", "file": None, "steps": [GET, APPLY, GET, RESTORE, GET]},
        {"name": "missing_file_with_backup", "file": None, "backup": STOCK, "steps": [GET, APPLY, RESTORE, GET]},
        {"name": "empty_file", "file": "", "steps": flow},
        {"name": "no_final_newline", "file": "#!/bin/sh\niptables -F", "steps": flow},
        {"name": "blank_lines_at_end", "file": STOCK + "\n\n\n", "steps": flow},
        {"name": "crlf", "file": "#!/bin/sh\r\niptables -F\r\n", "steps": flow},
        {"name": "runtime_refused", "file": STOCK, "tools": "refuses",
         "steps": [APPLY, GET, APPLY, ("tools", "adds"), APPLY, GET, RESTORE]},
        {"name": "runtime_refused_when_applied", "file": STOCK,
         "steps": [APPLY, ("tools", "refuses"), APPLY, GET, RESTORE, GET]},
        {"name": "begin_without_end", "file": STOCK + names["begin"] + "\nif true; then\n",
         "steps": [GET, APPLY, RESTORE, GET]},
        {"name": "end_without_begin", "file": STOCK + "fi\n" + names["end"] + "\n",
         "steps": [GET, APPLY, GET, RESTORE, GET]},
        {"name": "end_before_begin", "file": names["end"] + "\n" + STOCK + names["begin"] + "\n",
         "steps": [GET, APPLY, RESTORE, GET]},
        {"name": "stale_block", "file": STOCK + "\n" + _block(family), "steps": flow},
        {"name": "stale_block_with_backup", "file": STOCK + "\n" + _block(family), "backup": STOCK, "steps": flow},
        {"name": "stale_block_in_the_middle", "file": "#!/bin/sh\n" + _block(family) + "iptables -F\n",
         "backup": "#!/bin/sh\niptables -F\n", "steps": flow},
        {"name": "indented_markers", "file": STOCK + "  " + _block(family) + "# after\n", "steps": flow},
        {"name": "block_only", "file": _block(family), "steps": [GET, RESTORE, GET, APPLY, GET]},
        {"name": "block_only_with_backup", "file": _block(family), "backup": STOCK,
         "steps": [GET, RESTORE, GET, APPLY, GET, RESTORE, GET]},
        {"name": "backup_differs", "file": STOCK + "\n" + _block(family), "backup": "#!/bin/sh\n# older\n",
         "steps": [RESTORE, GET, APPLY, RESTORE, GET]},
        {"name": "backup_differs_in_blank_lines", "file": STOCK + "\n" + _block(family), "backup": STOCK + "\n\n",
         "steps": [RESTORE, GET]},
        {"name": "empty_backup", "file": _block(family), "backup": "", "steps": [RESTORE, GET, APPLY, GET]},
        {"name": "other_family_block_before", "file": STOCK + "\n" + _block(other), "steps": flow},
        {"name": "both_blocks", "file": STOCK + "\n" + _block(other) + "\n" + _block(family), "steps": flow},
        {"name": "both_blocks_own_first", "file": STOCK + "\n" + _block(family) + "\n" + _block(other),
         "steps": flow},
        {"name": "largest_readable", "file": "#" * (BUFFER - 2) + "\n", "steps": [GET, APPLY, GET, RESTORE]},
        {"name": "too_large_to_read", "file": "#" * (BUFFER - 1) + "\n", "steps": [GET, APPLY, RESTORE, GET]},
        {"name": "no_room_for_the_block", "file": "#" * (BUFFER - 200) + "\n", "steps": [APPLY, GET, RESTORE]},
        {"name": "room_for_the_block", "file": "#" * (BUFFER - 2000) + "\n", "steps": [APPLY, GET, RESTORE, GET]},
        {"name": "script_is_a_directory", "file": "<directory>", "steps": [GET, APPLY, RESTORE]},
        {"name": "backup_is_a_directory", "file": STOCK, "backup": "<directory>", "steps": [GET, APPLY, GET, RESTORE]},
        {"name": "backup_parent_is_a_file", "file": STOCK, "backup": "<parent-is-file>",
         "steps": [GET, APPLY, GET, RESTORE, GET]},
        {"name": "unauthorized", "file": STOCK, "steps": [
            (GET, {"maintenance": None}), (APPLY, {"maintenance": None}), (RESTORE, {"maintenance": None}),
            (GET, {"maintenance": "wrong"}), (APPLY, {"maintenance": "wrong"}), (RESTORE, {"maintenance": "wrong"}),
            (GET, {"bearer": None}), (APPLY, {"bearer": None}), (RESTORE, {"bearer": "wrong"}),
            (APPLY, {"maintenance": None, "body": "{}"}), GET,
        ]},
        {"name": "confirmation", "file": STOCK, "steps": [
            (APPLY, {"body": "{}"}), (APPLY, {"body": ""}), (APPLY, {"body": None}), (APPLY, {"body": "not json"}),
            (APPLY, {"body": json.dumps({"confirm": names["restore"]})}),
            (APPLY, {"body": json.dumps({"confirm": FAMILIES[other]["apply"]})}),
            (APPLY, {"body": json.dumps({"confirm": names["apply"] + "x"})}),
            (APPLY, {"body": json.dumps({"confirm": True})}),
            (RESTORE, {"body": "{}"}), (RESTORE, {"body": json.dumps({"confirm": names["apply"]})}),
            (RESTORE, {"body": json.dumps({"confirm": FAMILIES[other]["restore"]})}),
            GET,
            (APPLY, {"body": json.dumps({"other": 1, "confirm": names["apply"]})}), GET,
        ]},
        {"name": "methods_and_paths", "file": STOCK, "steps": [
            (GET, {"method": "POST"}), (GET, {"method": "PUT"}), (GET, {"method": "DELETE"}),
            (APPLY, {"method": "GET"}), (RESTORE, {"method": "GET"}), (APPLY, {"method": "PUT"}),
            (GET, {"suffix": "/"}), (GET, {"suffix": "/actions"}), (APPLY, {"suffix": "/actions/remove"}),
            (APPLY, {"suffix": "/actions/apply/"}), (GET, {"suffix": "?x=1"}), GET,
        ]},
    ]


class Lab:
    def __init__(self, root: Path, binary: Path, agent: str) -> None:
        video, ipv4, ipv6, maintenance = AGENTS[agent]
        self.root = root
        self.api, ui, own, self.rtsp = free_tcp_ports(4)
        assert all(str(a) not in str(b) for a in (self.api, self.rtsp, 40004) for b in (self.api, self.rtsp, 40004)
                   if a != b)
        (root / "tools").mkdir()
        config = {
            "listen": {"host": "127.0.0.1", "apiPort": self.api, "uiPort": ui},
            "api": {"token": TOKEN},
            "openwebnet": {"host": "127.0.0.1", "port": own, "timeoutMs": 100},
            "maintenance": {
                "enabled": maintenance, "adminToken": MAINTENANCE,
                "firewall": {"enabled": ipv4, "path": str(root / FAMILIES["ipv4"]["file"]),
                             "backupPath": str(root / FAMILIES["ipv4"]["backup"])},
                "ipv6Firewall": {"enabled": ipv6, "path": str(root / FAMILIES["ipv6"]["file"]),
                                 "backupPath": str(root / FAMILIES["ipv6"]["backup"])},
            },
            "activations": {"enabled": False, "autoDiscover": False},
            "events": {"udp": {"enabled": False}},
            "answeringMachine": {"messages": {"enabled": False}},
            "memos": {"enabled": False}, "systemMetrics": {"enabled": False},
            "video": {"enabled": video, "rtsp": {"port": self.rtsp}}, "displayBridge": {"enabled": False},
            "mqtt": {"enabled": False}, "mdns": {"enabled": False},
        }
        (root / "config.json").write_text(json.dumps(config))
        env = {**os.environ, "C300X_FIREWALL_RUNTIME_PATH": str(root / "tools"),
               "RULE_LOG": str(root / "rules.log"),
               "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
        self.log = (root / "agent.log").open("w")
        self.process = subprocess.Popen([str(binary), "--config", "config.json"], cwd=root,
                                        stdout=self.log, stderr=self.log, env=env)
        try:
            wait_for_health(self.api)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.log.close()

    def tools(self, kind: str) -> None:
        for name in ("iptables", "ip6tables"):
            tool = self.root / "tools" / name
            tool.unlink(missing_ok=True)
            if TOOLS[kind] is None:
                continue
            check, other = TOOLS[kind]
            tool.write_text('#!/bin/sh\nprintf "%s %s\\n" "${0##*/}" "$*" >> "$RULE_LOG"\n'
                            f'[ "$1" = "-C" ] && exit {check}\nexit {other}\n')
            tool.chmod(0o700)

    def _clear(self, path: Path) -> None:
        if path.is_dir() and not path.is_symlink():
            for child in path.iterdir():
                self._clear(child)
            path.rmdir()
        else:
            path.unlink(missing_ok=True)

    def place(self, relative: str, content: str | None, mode: int | None = None) -> None:
        path = self.root / relative
        self._clear(path.parent)
        if content == "<parent-is-file>":
            path.parent.write_text("in the way\n")
            return
        path.parent.mkdir()
        if content == "<directory>":
            path.mkdir()
        elif content is not None:
            path.write_bytes(content.encode())
            path.chmod(0o755 if mode is None else mode)

    def text(self, value: str) -> str:
        return (value.replace(str(self.root), "<root>").replace(str(self.api), "<api>")
                .replace(str(self.rtsp), "<rtsp>"))

    def snapshot(self, relative: str) -> object:
        path = self.root / relative
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        if stat.S_ISDIR(info.st_mode):
            return "<directory>"
        data = path.read_bytes()
        mode = f"{stat.S_IMODE(info.st_mode):04o}"
        content = self.text(data.decode("latin-1"))
        if len(content) > 4096:
            # Too long to keep: its digest, with the ports already replaced, and the end where the block is.
            return {"mode": mode, "length": len(content),
                    "sha256": hashlib.sha256(content.encode("latin-1")).hexdigest(), "tail": content[-1600:]}
        return {"mode": mode, "content": content}

    def request(self, method: str, path: str, bearer: str | None, maintenance: str | None,
                body: str | None) -> dict:
        headers = {}
        if bearer is not None:
            headers["Authorization"] = "Bearer " + bearer
        if maintenance is not None:
            headers["X-Bticino-C300X-Maintenance-Token"] = maintenance
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn = HTTPConnection("127.0.0.1", self.api, timeout=20)
        try:
            conn.request(method, path, body=None if body is None else body.encode(), headers=headers)
            answer = conn.getresponse()
            raw = answer.read()
            return {"status": answer.status, "reason": answer.reason,
                    "content_type": answer.getheader("Content-Type"),
                    "body": self.text(raw.decode("latin-1"))}
        finally:
            conn.close()

    def writes(self) -> dict:
        answer = self.request("GET", "/api/v1/diagnostics", TOKEN, None, None)
        data = json.loads(answer["body"])
        found: dict = {}

        def walk(node: object) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in {"agent_write_count", "last_write_class", "last_write_reason"}:
                        found[key] = value
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(data)
        assert set(found) == {"agent_write_count", "last_write_class", "last_write_reason"}, answer
        return found


def _run(lab: Lab, family: str, scenario: dict) -> list[dict]:
    names = FAMILIES[family]
    other = FAMILIES[names["other"]]
    log = lab.root / "rules.log"
    lab.tools(scenario.get("tools", "adds"))
    lab.place(names["file"], scenario["file"], scenario.get("mode"))
    lab.place(names["backup"], scenario.get("backup"))
    # The other family's files must stay as they are whatever this one does.
    lab.place(other["file"], "#!/bin/sh\n# the other family\n")
    lab.place(other["backup"], None)
    untouched = [lab.snapshot(other["file"]), None]
    records = []
    for step in scenario["steps"]:
        action, options = (step, {}) if isinstance(step, str) else step
        if action == "tools":
            lab.tools(options)
            continue
        suffix = options.get("suffix", "" if action == GET else f"/actions/{action}")
        method = options.get("method", "GET" if action == GET else "POST")
        body = None if action == GET else json.dumps({"confirm": names[action]})
        if "body" in options:
            body = options["body"]
        log.write_text("")
        answer = lab.request(method, names["route"] + suffix, options.get("bearer", TOKEN),
                             options.get("maintenance", MAINTENANCE), body)
        records.append({
            "request": f"{method} {names['route']}{suffix}",
            "sent": dict(options) | ({} if body is None else {"body": body}),
            "answer": answer,
            "script": lab.snapshot(names["file"]), "backup": lab.snapshot(names["backup"]),
            "other_family_untouched": [lab.snapshot(other["file"]), lab.snapshot(other["backup"])] == untouched,
            "commands": lab.text(log.read_text()).splitlines(),
            "writes": lab.writes(),
        })
    return records


def _record(binary: Path, base: Path, agent: str) -> dict:
    """Every scenario of both families against one agent setting."""

    result: dict = {}
    root = base / agent
    root.mkdir()
    lab = Lab(root, binary, agent)
    try:
        for family in FAMILIES:
            for scenario in _scenarios(family):
                if agent not in {"video_off", "video_on"} and scenario["name"] not in {
                    "round_trip", "missing_file", "unauthorized", "confirmation", "methods_and_paths",
                    "begin_without_end",
                }:
                    continue
                result[f"{agent}/{family}/{scenario['name']}"] = _run(lab, family, scenario)
    finally:
        lab.close()
    assert lab.process.returncode == 0, (root / "agent.log").read_text()
    return result


def _compact(recorded: dict) -> str:
    """One line per request; every answer, file state and command list is written once and named by its number."""

    values: list[str] = []
    numbers: dict[str, int] = {}
    lines = []
    for name in sorted(recorded):
        for index, record in enumerate(recorded[name]):
            short = dict(record)
            for key in ("answer", "script", "backup", "commands"):
                value = json.dumps(record[key], sort_keys=True)
                if value not in numbers:
                    numbers[value] = len(values)
                    values.append(value)
                short[key] = numbers[value]
            lines.append(json.dumps({"run": name, "step": index, **short}, sort_keys=True))
    return "\n".join(["VALUES", *values, "REQUESTS", *lines]) + "\n"


def _expand(text: str) -> dict[str, list[str]]:
    """The recording's requests per run, each one line with its values written out."""

    lines = text.splitlines()
    assert lines[0] == "VALUES"
    split = lines.index("REQUESTS")
    values = [json.loads(value) for value in lines[1:split]]
    runs: dict[str, list[str]] = {}
    for line in lines[split + 1:]:
        request = json.loads(line)
        for key in ("answer", "script", "backup", "commands"):
            request[key] = values[request[key]]
        steps = runs.setdefault(request["run"], [])
        assert request["step"] == len(steps), line
        steps.append(json.dumps(request, sort_keys=True))
    return runs


def _agent(run: str) -> str:
    return run.split("/", 1)[0]


def test_the_recording_is_whole_and_compact() -> None:
    """The six cases below each compare their own agent's part of one file."""

    golden = GOLDEN.read_text(encoding="utf-8")
    runs = _expand(golden)
    assert {_agent(run) for run in runs} == set(AGENTS)
    assert sum(map(len, runs.values())) == 1392
    # Written by _compact: decoded and written again, the file stays byte for byte.
    recorded = {run: [json.loads(line) for line in steps] for run, steps in runs.items()}
    for steps in recorded.values():
        for step in steps:
            del step["run"], step["step"]
    assert _compact(recorded) == golden


@pytest.mark.parametrize("agent", AGENTS)
def test_firewall_routes_answer_and_write_what_was_recorded(tmp_path_factory, tmp_path: Path, agent: str) -> None:
    recorded = _record(default_host_agent(tmp_path_factory), tmp_path, agent)
    if os.environ.get("C300X_FIREWALL_GOLDEN_RECORD") == "1":
        # Each agent setting replaces its own runs; the lock keeps parallel cases from losing one.
        with open(GOLDEN, "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            kept = {}
            if GOLDEN.stat().st_size:
                for run, steps in _expand(GOLDEN.read_text(encoding="utf-8")).items():
                    if _agent(run) != agent:
                        kept[run] = [{key: value for key, value in json.loads(line).items()
                                      if key not in {"run", "step"}} for line in steps]
            GOLDEN.write_text(_compact(kept | recorded), encoding="utf-8")
        pytest.fail("recorded; run again without C300X_FIREWALL_GOLDEN_RECORD")
    want = {run: steps for run, steps in _expand(GOLDEN.read_text(encoding="utf-8")).items() if _agent(run) == agent}
    got = _expand(_compact(recorded))
    for run in sorted(want.keys() | got.keys()):
        for got_line, want_line in zip(got.get(run, []), want.get(run, []), strict=False):
            assert got_line == want_line
    assert got == want

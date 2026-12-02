"""The agent reads, checks, compares and saves config.json as pinned here.

tests/fixtures/agent_config_golden.json holds what the agent answered when the
file was made. The inputs below are: a file
that sets every key to a value that is not its default, a file with the token
alone, every key of both set in turn to each of VALUES, every key and every
object left out, pairs and runs of wrong keys (which one is reported), files
with keys the agent does not know, and files that are no config at all. For
each the agent's answer is the load result with its error text, every member
of the loaded structure, the bytes it saves, whether a second save changes the
file, and what c300x_config_persisted_equal says against the full file.

The loader asks the station three things, so every input is run on every
station: for the first one each key's answers are pinned apart, for the others
what differs from the first. The file is made by the agent, never by hand; a
change that alters an answer on purpose rewrites it:
    C300X_WRITE_CONFIG_GOLDEN=1 pytest tests/test_native_config_golden.py
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from native_build import NATIVE, agent_archive, sources_naming

GOLDEN = Path(__file__).parent / "fixtures/agent_config_golden.json"
OLD_FILE = Path(__file__).parent / "fixtures/agent_config_3_1_0.json"

ITEMS = [
    {"id": "gate", "name": "Gate \u00e4", "type": "lock", "addressMode": "manual", "address": "21",
     "pressCommand": "*8*19*21##", "releaseCommand": "*8*20*21##", "holdMs": 1500},
    {"id": "stairs", "name": "Stair \"light\"", "type": "stair_light", "addressMode": "auto",
     "pressCommand": "", "releaseCommand": "", "holdMs": 0},
    {"id": "scene-1", "name": "Scene", "type": "scenario", "addressMode": "manual", "address": "4#2",
     "pressCommand": "*0*1*4#2##", "releaseCommand": "", "holdMs": 250},
]

FULL = {
    "listen": {"host": "192.0.2.50", "apiPort": 18091, "uiPort": 18090, "allowLan": True},
    "api": {"token": "api \"token\" \\ \u00e9", "noAuth": True},
    "device": {"stationId": "c300x-00a1b2c3d4e5", "model": "C300X test", "firmware": "9.9.9",
               "stairLightDefaultAddress": "21"},
    "openwebnet": {"host": "127.0.0.2", "port": 20001, "timeoutMs": 3100},
    "activations": {"enabled": True, "autoDiscover": False, "items": ITEMS},
    "locks": {"releaseDelayMs": 2100, "items": {"default": {"name": "Gate\t\u00e4", "address": "4#2"}}},
    "maintenance": {
        "enabled": True, "adminToken": "admin token",
        "sshStart": {"enabled": True},
        "reboot": {"enabled": True, "delayMs": 600},
        "agentRemove": {"enabled": True, "script": "/x/remove.sh"},
        "guiReload": {"enabled": True, "script": "/x/reload.sh"},
        "qmlPatch": {"enabled": True, "script": "/x/patch.sh"},
        "firewall": {"enabled": True, "path": "/x/iptables", "backupPath": "/x/iptables.orig"},
        "ipv6Firewall": {"enabled": True, "path": "/x/iptables6", "backupPath": "/x/iptables6.orig"},
        "allowNoAuth": True,
    },
    "mdns": {"enabled": False, "name": "Door"},
    "callbacks": {"httpsEnabled": True},
    "events": {"callbackTimeoutMs": 2600, "udp": {"enabled": False, "group": "239.1.2.3", "port": 7668}},
    "mqtt": {
        "enabled": True, "host": "broker.example", "port": 1884, "username": "user",
        "password": "p\n\r\t\u0001\u001f\u007f\u00e9\u20ac", "clientId": "client", "commandHost": "127.0.0.3",
        "commandPort": 30007,
        "topics": {"command": "t/rx", "event": "t/tx", "jsonEvent": "t/json", "status": "t/status",
                   "availability": "t/lwt"},
        "qos": 0, "keepaliveSeconds": 121, "reconnectInitialSeconds": 31, "reconnectMaxSeconds": 601,
    },
    "answeringMachine": {"messages": {"enabled": False, "root": "/x/messages", "watch": False, "maxMessages": 63}},
    "systemMetrics": {"enabled": False, "watch": False, "sampleIntervalSeconds": 31, "heartbeatSeconds": 601,
                      "changePercent": 6},
    "memos": {"enabled": False, "textRoot": "/x/text", "voiceRoot": "/x/voice", "recordsDir": "/x/records",
              "watch": False, "maxMemos": 63},
    "displayBridge": {"enabled": True, "feedbackEnabled": False, "homeAssistant": {"requestTimeoutMs": 3100}},
    "wifi": {"powerSave": False},
    "video": {
        "enabled": True,
        "av": {"highResolution": False, "ringHighResolution": False},
        "rtsp": {"port": 6555, "rtpPortStart": 10002, "path": "/a", "videoPath": "/b", "recorderPath": "/c",
                 "username": "rtsp user", "password": "rtsp pass"},
        "sip": {"domain": "sip.example", "devaddr": "21", "localIp": "127.0.0.4", "localPort": 5061,
                "useTcp": False},
    },
}
MINIMAL = {"api": {"token": "t"}}

# What each key is set to in turn: every JSON type, the borders of the number
# ranges and of the buffers, and text that needs escaping.
VALUES: list[object] = [
    None, True, False, 0, 1, 4, 5, 9, 10, 63, 64, 65, 100, 101, 60000, 60001, 65535, 65536, -1, 1.5,
    2147483648, 99999999999999999999, "", "x", "10", "20", "127.0.0.1", "0.0.0.0", "::1", "/abs", "rel",
    "c300x-0123456789ab", "c300x-0123456789AB", "true", "5",
    *("a" * length for length in (7, 8, 31, 32, 63, 64, 255, 256, 1023, 1024, 5000)),
    "/" + "p" * 254, "/" + "p" * 255, "\n\r\t\"\\\u0001\u001f\u007f\u00e9\u20ac", "\u00e9" * 16, "\u00e9" * 128,
    {}, [], [1], {"a": 1}, ITEMS[:1], [{"id": "old", "name": "Old", "type": "light"}],
]

DEVICES = {
    "c300x-1.7.19": ("C300X", "1.7.19", False, False),
    "c300x-2.0.2": ("C300X", "2.0.2", False, False),
    "c300x-3.0.6": ("C300X", "3.0.6", True, False),
    "c100x-1.5.8": ("C100X", "1.5.8", True, True),
    "c300x-unknown-firmware": ("C300X", "1.9.9", False, False),
    "unknown-model": ("F454", "1.0.0", False, False),
    "unread": (None, None, False, False),
    "identity-refused": ("C300X", "1.7.19", True, False),
}


def _leaves(node: dict, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    found = []
    for key, value in node.items():
        found += _leaves(value, (*prefix, key)) if isinstance(value, dict) else [(*prefix, key)]
    return found


def _objects(node: dict, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    found = []
    for key, value in node.items():
        if isinstance(value, dict):
            found += [(*prefix, key), *_objects(value, (*prefix, key))]
    return found


LEAVES = _leaves(FULL)
OBJECTS = _objects(FULL)
WRONG: object = {}
# The files whose saved text is pinned as text; of the others, its hash.
SAVED_TEXT = ("base", "minimal", "old-3.1.0-file", "old-light-item", "unknown-keys-alone", "full-env-token")


def _with(base: dict, path: tuple[str, ...], value: object) -> dict:
    changed = copy.deepcopy(base)
    node = changed
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value
    return changed


def _without(base: dict, path: tuple[str, ...]) -> dict:
    changed = copy.deepcopy(base)
    node = changed
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    return changed


def _text(config: object) -> str:
    return json.dumps(config, ensure_ascii=False)


def _hex(data: bytes) -> str:
    return "@hex:" + data.hex()


def _named_cases() -> list[tuple[str, str, str]]:
    """The inputs whose whole answer is pinned: (name, token, content)."""

    light = _with(MINIMAL, ("activations", "items"), [
        {"id": "old", "name": "Old", "type": "light", "addressMode": "manual", "address": "10",
         "pressCommand": "*1*18*10##", "releaseCommand": "", "holdMs": 0}, ITEMS[0]])
    cases = [
        ("base", "-", _text(FULL)),
        ("full-indented", "-", json.dumps(FULL, indent=2)),
        ("full-ascii-escapes", "-", json.dumps(FULL, ensure_ascii=True)),
        ("full-env-token", "from-env", _text(FULL)),
        ("minimal", "-", _text(MINIMAL)),
        ("minimal-env-token", "from-env", _text(MINIMAL)),
        ("no-path", "-", "@nopath"),
        ("no-path-env-token", "from-env", "@nopath"),
        ("no-file", "-", "@missing"),
        ("empty-file", "-", _hex(b"")),
        ("empty-object", "-", "{}"),
        ("empty-object-env-token", "from-env", "{}"),
        ("no-auth-alone", "-", _text({"api": {"noAuth": True}})),
        ("array", "-", "[]"),
        ("cut-off", "-", _text(FULL)[:-1]),
        ("trailing-text", "-", _text(MINIMAL) + " x"),
        ("embedded-nul", "-", _hex(b'{"api": {"token": "t\x00"}}')),
        ("byte-order-mark", "-", _hex(b"\xef\xbb\xbf" + _text(MINIMAL).encode())),
        ("too-large", "-", _text(_with(MINIMAL, ("x",), "y" * (1024 * 1024)))),
        ("duplicate-key", "-", '{"api": {"token": "first", "token": "second"}}'),
        ("duplicate-object", "-", '{"api": {"token": "first"}, "api": {"token": "second"}}'),
        ("spaced", "-", '\n{ "api" :\t{ "token"\n:\r\n"t" , "noAuth" : false } ,"listen":{"apiPort" : 8191 } }\n'),
        ("number-then-text", "-", '{"api": {"token": "t"}, "openwebnet": {"timeoutMs": 12e1}}'),
        ("old-3.1.0-file", "-", OLD_FILE.read_text(encoding="utf-8")),
        ("old-listen-port", "-", _text(_with(MINIMAL, ("listen", "port"), 8191))),
        ("old-listen-port-wrong", "-", _text(_with(MINIMAL, ("listen", "port"), "x"))),
        ("old-listen-port-and-api-port", "-", _text(_with(_with(MINIMAL, ("listen", "port"), 8191),
                                                           ("listen", "apiPort"), 8192))),
        ("old-listen-port-wrong-and-api-port", "-", _text(_with(_with(MINIMAL, ("listen", "port"), "x"),
                                                                 ("listen", "apiPort"), 8192))),
        ("old-light-item", "-", _text(light)),
        ("unknown-top-level-key", "-", _text(_with(FULL, ("future",), {"a": [1, {"b": None}]}))),
        ("unknown-nested-keys", "-", _text(_with(_with(_with(FULL, ("video", "av", "host"), 5),
                                                       ("listen", "future"), "x"), ("mqtt", "topics", "extra"), []))),
        ("unknown-keys-alone", "-", _text(_with(_with(MINIMAL, ("future",), 1), ("api", "future"), [{}]))),
        ("seventeen-items", "-", _text(_with(MINIMAL, ("activations", "items"),
                                             [{**ITEMS[0], "id": f"item{index}"} for index in range(17)]))),
        ("sixteen-items", "-", _text(_with(MINIMAL, ("activations", "items"),
                                           [{**ITEMS[0], "id": f"item{index}"} for index in range(16)]))),
        ("duplicate-item-ids", "-", _text(_with(MINIMAL, ("activations", "items"), [ITEMS[0], ITEMS[0]]))),
        ("item-bad-command", "-", _text(_with(MINIMAL, ("activations", "items"),
                                              [{**ITEMS[0], "pressCommand": "*8*19"}]))),
    ]
    for stair in ("10", "11", ""):
        for roots in (True, False):
            config = _with(MINIMAL, ("device", "stairLightDefaultAddress"), stair)
            if roots:
                config = _with(config, ("activations", "discoveryRoots"), ["/a"])
            cases.append((f"stair-{stair or 'empty'}-{'with' if roots else 'without'}-discovery-roots", "-",
                          _text(config)))
    for path in LEAVES:
        cases.append(("missing/" + ".".join(path), "-", _text(_without(FULL, path))))
    for path in OBJECTS:
        cases.append(("missing/" + ".".join(path), "-", _text(_without(FULL, path))))
        for index, value in enumerate((5, "x", None, [], {}, True)):
            cases.append((f"object/{'.'.join(path)}/{index}", "-", _text(_with(FULL, path, value))))
    return [("!" + name, token, content) for name, token, content in cases]


def _bulk_cases() -> list[tuple[str, str, str]]:
    cases = []
    for label, base in (("full", FULL), ("minimal", MINIMAL)):
        for path in LEAVES:
            for index, value in enumerate(VALUES):
                cases.append((f"value/{label}/{'.'.join(path)}/{index}", "-", _text(_with(base, path, value))))
    for first, path in enumerate(LEAVES):
        run = copy.deepcopy(FULL)
        for later in LEAVES[first:]:
            run = _with(run, later, WRONG)
        cases.append(("run/" + ".".join(path), "-", _text(run)))
        for other in LEAVES[first + 1:]:
            cases.append((f"pair/{'.'.join(path)}/{'.'.join(other)}", "-",
                          _text(_with(_with(FULL, path, WRONG), other, WRONG))))
    return cases


@pytest.fixture(scope="module")
def station(tmp_path_factory):
    folder = tmp_path_factory.mktemp("config-golden")
    named, qt5, c100x = folder / "dbfiles_ws.xml", folder / "libQt5Core.so.5", folder / "BtClass100"
    curl = os.environ.get("CURL_INCLUDE_DIR", "")
    binaries = {}
    # With ASan and UBSan, and without: the second runs the many inputs of the other stations.
    for sanitize in (True, False):
        binaries[sanitize] = folder / f"probe-{'sanitized' if sanitize else 'plain'}"
        result = subprocess.run(
            ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
             "-D_POSIX_C_SOURCE=200809L",
             *(["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []),
             *([f"-idirafter{curl}"] if curl else []),
             f"-DC300X_QT5_DISPLAY_MARKER={json.dumps(str(qt5))}",
             f"-DC300X_C100X_DISPLAY_MARKER={json.dumps(str(c100x))}",
             f"-DC300X_DEVICE_INFO_XML={json.dumps(str(named))}",
             str(NATIVE / "test/config_golden_test.c"), *sources_naming("C300X_DEVICE_INFO_XML"),
             str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl", "-o", str(binaries[sanitize])],
            capture_output=True, text=True, timeout=300,
        )
        assert result.returncode == 0, result.stderr

    def run(device: str, cases: list[tuple[str, str, str]], *, sweep: bool, sanitize: bool = True) -> list[dict]:
        model, firmware, has_qt5, has_c100x = DEVICES[device]
        for path, present in ((qt5, has_qt5), (c100x, has_c100x), (named, model is not None)):
            path.unlink(missing_ok=True)
            if present:
                path.write_text(
                    f"<root><webserver_type>{model}</webserver_type><ver_webserver>{firmware}</ver_webserver></root>\n"
                    if path is named else "")
        lines = "".join(
            f"{name}\t{token}\t{_hex(content.encode()) if set(content) & set('\n\t') else content}\n"
            for name, token, content in cases)
        result = subprocess.run(
            [str(binaries[sanitize]), str(folder / "config.json")], input=lines + ("@sweep\n" if sweep else ""),
            capture_output=True, text=True, timeout=900, env={**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"},
        )
        assert result.returncode == 0 and result.stderr == "", result.stdout[-2000:] + result.stderr
        assert sorted(path.name for path in folder.iterdir() if path.name.startswith("config.json")) in (
            [], ["config.json"]), "a save left a temporary file"
        return _parse(result.stdout)

    return run


def _parse(output: str) -> list[dict]:
    records: list[dict] = []
    for line in output.splitlines():
        kind, _, rest = line.partition("\t")
        if kind == "C":
            records.append({"name": rest, "members": {}})
        elif kind == "D":
            member, _, value = rest.partition("=")
            records[-1]["members"][member] = value
        elif kind == "F":
            records[-1]["saved"] = bytes.fromhex(rest).decode("utf-8", "backslashreplace")
        elif kind == "R":
            ok, error, members, save_ok, changed, save_error, saved, resave, same, equal = rest.split("\t")
            records[-1].update(
                load=[int(ok), error], members_hash=members, save=[int(save_ok), int(changed), save_error],
                saved_hash=saved, second_save_changed=int(resave), reads_back_equal=int(same), equal_to_base=equal)
        elif kind == "E":
            member, _, answer = rest.partition("\t")
            records.append({"name": "equal/" + member, "answer": answer})
        elif kind == "B":
            records.append({"name": "equal/every-byte", "answer": rest.replace("\t", " bytes noticed, ")})
        else:
            raise AssertionError(line)
    return records


def _digest(parts: list[object]) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _answers(run, device: str) -> dict:
    """Everything the agent answers on one station.

    For the first station every key's answers are kept apart; for the others
    the many inputs are run as well, and pinned as one digest per group.
    """

    named = run(device, _named_cases(), sweep=True)
    members = {record["name"][1:]: record.get("members") for record in named}
    answers: dict = {"defaults": members["no-path"], "files": {}, "equal": {}, "values": {}, "first_reported": {}}
    for record in named:
        name = record["name"]
        if name.startswith("equal/"):
            answers["equal"][name[6:]] = record["answer"]
            continue
        # Against the full file's load or against a load without a file, whichever says it
        # shorter: a file without one key then shows that key's default.
        differing = {
            against: {key: value for key, value in record["members"].items() if members[against][key] != value}
            for against in ("base", "no-path")}
        against = min(differing, key=lambda name: len(differing[name]))
        answers["files"][name[1:]] = {
            "load": record["load"], "members_unlike": against, "members": differing[against],
            "save": record["save"],
            "saved": record.get("saved") if name[1:] in SAVED_TEXT else record["saved_hash"],
            "second_save_changed": record["second_save_changed"], "reads_back_equal": record["reads_back_equal"],
            "equal_to_base": record["equal_to_base"],
        }
    # c300x_config_persisted_equal per member: mostly "notices a change", so name the others.
    answers["equal"] = {
        "ignores": sorted(key for key, value in answers["equal"].items() if value == "11"),
        "other": {key: value for key, value in answers["equal"].items() if value not in ("00", "11")},
        "members_checked": len(answers["equal"]) - 1,
    }
    by_name = {record["name"]: record
               for record in run(device, _bulk_cases(), sweep=False, sanitize=device == next(iter(DEVICES)))}
    for label in ("full", "minimal"):
        for path in LEAVES:
            key = ".".join(path)
            errors: dict[str, list[int]] = {}
            accepted, refused = [], []
            for index in range(len(VALUES)):
                record = by_name[f"value/{label}/{key}/{index}"]
                everything = [index, record["members_hash"], record["save"], record["saved_hash"],
                              record["second_save_changed"], record["reads_back_equal"], record["equal_to_base"]]
                if record["load"][0]:
                    accepted.append(everything)
                else:
                    errors.setdefault(record["load"][1], []).append(index)
                    refused.append(everything)
            answers["values"][f"{label}/{key}"] = {
                "errors": errors, "accepted": [entry[0] for entry in accepted],
                "accepted_answers": _digest(accepted), "refused_answers": _digest(refused),
            }
    for first, path in enumerate(LEAVES):
        key = ".".join(path)
        reported: dict[str, list[str]] = {}
        for other in LEAVES[first + 1:]:
            reported.setdefault(by_name[f"pair/{key}/{'.'.join(other)}"]["load"][1], []).append(".".join(other))
        alone = by_name[f"value/full/{key}/{VALUES.index(WRONG)}"]["load"]
        assert not alone[0], f"{key} accepts the value the pairs use as a wrong one"
        own = reported.pop(alone[1], [])
        answers["first_reported"][key] = {
            "alone": alone[1], "with_every_later_key_wrong": by_name["run/" + key]["load"][1],
            "own_error_with_one_other_wrong": len(own), "the_other_key_wins": reported,
        }
    if device != next(iter(DEVICES)):
        for label in ("full", "minimal"):
            answers["values"][label] = _digest(sorted(
                (key, value) for key, value in answers["values"].items() if key.startswith(label + "/")))
        answers["values"] = {label: answers["values"][label] for label in ("full", "minimal")}
        answers["first_reported"] = {"every_key": _digest(sorted(answers["first_reported"].items()))}
    return answers


@pytest.fixture(scope="module")
def answers(station):
    return {device: _answers(station, device) for device in DEVICES}


def test_the_inputs_cover_every_member_and_every_key():
    header = (NATIVE / "src/c300x_agent.h").read_text(encoding="utf-8")
    body = re.sub(r"/\*.*?\*/", "", header.split("struct c300x_config {")[1].split("\n};")[0], flags=re.S)
    members = re.findall(r"(\w+)(?:\[\w+\])?;", body)
    probe = (NATIVE / "test/config_golden_test.c").read_text(encoding="utf-8")
    listed = re.findall(r"X\([SIU], (\w+)\)", probe.split("#define MEMBERS(X)")[1].split("#define ACTIVATION")[0])
    assert listed == [member for member in members if member != "activations"]
    # The example every station is installed from names the same keys as FULL.
    example = json.loads((NATIVE / "config.example.json").read_text(encoding="utf-8"))
    assert {".".join(path) for path in _leaves(example)} <= {".".join(path) for path in LEAVES}


def _lines(node: object, depth: int = 0) -> str:
    """JSON with one line per pinned answer, so a changed answer is one changed line."""

    if not isinstance(node, dict) or depth == 5 or not node:
        return json.dumps(node, sort_keys=True, ensure_ascii=True)
    pad = " " * (depth + 1)
    return "{\n" + ",\n".join(
        f"{pad}{json.dumps(key)}: {_lines(node[key], depth + 1)}" for key in sorted(node)) + "\n" + " " * depth + "}"


def _pinned_shape(answers: dict) -> dict:
    """The first station's answers, and for each other one what it answers differently."""

    first = next(iter(DEVICES))
    stations: dict = {first: {"answers": answers[first]}}
    for device in list(DEVICES)[1:]:
        stations[device] = {"unlike_" + first: {
            section: answer if section in ("values", "first_reported") else {
                key: answer.get(key) for key in sorted(answer.keys() | answers[first][section].keys())
                if answer.get(key) != answers[first][section].get(key)}
            for section, answer in answers[device].items()}}
    return {"values": [repr(value)[:40] for value in VALUES], "stations": stations}


def test_the_agent_answers_as_pinned(answers):
    now = json.loads(json.dumps(_pinned_shape(answers)))
    if os.environ.get("C300X_WRITE_CONFIG_GOLDEN") == "1":
        GOLDEN.write_text(_lines(now) + "\n", encoding="utf-8")
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert golden["values"] == now["values"]
    assert set(golden["stations"]) == set(DEVICES)
    for device in DEVICES:
        pinned, answered = golden["stations"][device], now["stations"][device]
        (pinned,), (answered,) = pinned.values(), answered.values()
        for section in sorted(pinned.keys() | answered.keys()):
            before, after = pinned.get(section), answered.get(section)
            differing = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
            assert not differing, (
                f"{device} {section}: {len(differing)} differ, first {differing[0]}: "
                f"pinned {before.get(differing[0])!r}, now {after.get(differing[0])!r}")
    assert golden == now


def test_the_stations_differ_where_the_loader_asks_them(answers):
    """The inputs reach the loader's three questions to the station."""

    first = answers["c300x-1.7.19"]
    assert answers["c300x-3.0.6"] != first and answers["c100x-1.5.8"] != first
    assert answers["c300x-3.0.6"] != answers["c100x-1.5.8"]


def test_a_saved_file_is_read_back_as_it_was_loaded(answers):
    """Nothing the agent accepts is lost or changed by its own save."""

    for device, station_answers in answers.items():
        for name, answer in station_answers["files"].items():
            if answer["load"][0] and answer["save"][0] == 1:
                assert answer["reads_back_equal"] == 1 and answer["second_save_changed"] == 0, (device, name)

"""The agent reads, checks, compares and saves config.json as pinned here.

tests/fixtures/agent_config_golden.json holds what the agent answered when the
file was made. On a C300X 1.7.19 the inputs are: a file that sets every key to
a value that is not its default, a file with the token alone, every key and
every object left out, files with keys the agent does not know or with the old
listen.port, and files that are no config at all. For each the agent's answer
is the load result with its error text, every member of the loaded structure,
the bytes it saves, whether a second save changes the file, and what
c300x_config_persisted_equal says against the full file. Then every key of both
files is set in turn to the border values of its row type, each member of the
full file is changed once for c300x_config_persisted_equal, and neighbouring
keys of the table, and a few runs of keys, are wrong together (which one is
reported).

The loader asks the station three things: whether the camera keeps the low
resolution, whether the display files can be patched, and whether the display
can be restarted. A few files that reach exactly these run on every station.
The file is made by the agent, never by hand; a change that alters an answer on
purpose rewrites it:
    C300X_WRITE_CONFIG_GOLDEN=1 pytest tests/test_native_config_golden.py
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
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
    "device": {"stationId": "c300x-00005e005342", "stairLightDefaultAddress": "21"},
    "openwebnet": {"host": "127.0.0.2", "port": 20001, "timeoutMs": 3100},
    "activations": {"enabled": True, "autoDiscover": False, "items": ITEMS},
    "locks": {"releaseDelayMs": 2100, "items": {"default": {"name": "Gate\t\u00e4"}}},
    "maintenance": {
        "enabled": True, "adminToken": "admin token",
        "sshStart": {"enabled": True},
        "reboot": {"enabled": True, "delayMs": 600},
        "agentRemove": {"enabled": True, "script": "/x/remove.sh"},
        "guiReload": {"enabled": True, "script": "/x/reload.sh"},
        "qmlPatch": {"enabled": True, "script": "/x/patch.sh"},
        "firewall": {"enabled": True, "path": "/x/iptables"},
        "ipv6Firewall": {"enabled": True, "path": "/x/iptables6"},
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

# The table's keys in the order of its rows: of several wrong keys the loader
# reports the first row's.
FIELD_ORDER = [
    "listen.host", "listen.apiPort", "listen.uiPort", "listen.allowLan", "api.token", "api.noAuth",
    "device.stationId", "device.stairLightDefaultAddress", "openwebnet.host",
    "openwebnet.port", "openwebnet.timeoutMs", "activations.enabled", "activations.autoDiscover", "activations.items",
    "locks.releaseDelayMs", "maintenance.enabled", "maintenance.adminToken", "maintenance.sshStart.enabled",
    "maintenance.reboot.enabled", "maintenance.reboot.delayMs", "maintenance.agentRemove.enabled",
    "maintenance.agentRemove.script", "maintenance.guiReload.enabled", "maintenance.guiReload.script",
    "maintenance.qmlPatch.enabled", "maintenance.qmlPatch.script", "maintenance.firewall.enabled",
    "maintenance.firewall.path", "maintenance.ipv6Firewall.enabled",
    "maintenance.ipv6Firewall.path", "maintenance.allowNoAuth", "mdns.enabled",
    "mdns.name", "callbacks.httpsEnabled", "events.callbackTimeoutMs", "events.udp.enabled", "events.udp.group",
    "events.udp.port", "mqtt.enabled", "mqtt.host", "mqtt.port", "mqtt.username", "mqtt.password", "mqtt.clientId",
    "mqtt.commandHost", "mqtt.commandPort", "mqtt.topics.command", "mqtt.topics.event", "mqtt.topics.jsonEvent",
    "mqtt.topics.status", "mqtt.topics.availability", "mqtt.qos", "mqtt.keepaliveSeconds",
    "mqtt.reconnectInitialSeconds", "mqtt.reconnectMaxSeconds", "answeringMachine.messages.enabled",
    "answeringMachine.messages.root", "answeringMachine.messages.watch", "answeringMachine.messages.maxMessages",
    "systemMetrics.enabled", "systemMetrics.watch", "systemMetrics.sampleIntervalSeconds",
    "systemMetrics.heartbeatSeconds", "systemMetrics.changePercent", "memos.enabled", "memos.textRoot",
    "memos.voiceRoot", "memos.recordsDir", "memos.watch", "memos.maxMemos", "locks.items.default.name",
    "displayBridge.enabled", "displayBridge.feedbackEnabled", "wifi.powerSave",
    "displayBridge.homeAssistant.requestTimeoutMs", "video.enabled", "video.av.highResolution",
    "video.av.ringHighResolution", "video.rtsp.port", "video.rtsp.rtpPortStart", "video.rtsp.path",
    "video.rtsp.videoPath", "video.rtsp.recorderPath", "video.rtsp.username", "video.rtsp.password",
    "video.sip.domain", "video.sip.devaddr", "video.sip.localIp", "video.sip.localPort", "video.sip.useTcp",
]
# Every RUN_STEP-th key is wrong together with every later one.
RUN_STEP = 10

WRONG: object = {}
# The values each key is set to in turn, by the type of its row: every JSON
# type, the borders of the number ranges and of the text buffers (32, 64 and
# 256 bytes with the end), and text that needs escaping.
COMMON: list[object] = [None, WRONG, []]
BOOLS: list[object] = [True, False, 0, 1, "true"]
NUMBERS: list[object] = [-1, 0, 1, 1.5, 4, 5, 9, 10, 64, 65, 100, 101, "5", 2147483648]
POSITIVES: list[object] = [60000, 60001]
PORTS: list[object] = [65535, 65536]
TEXTS: list[object] = [
    5, "", "21", "/abs", "\n\r\t\"\\\u0001\u001f\u007f\u00e9\u20ac", "\u00e9" * 16,
    *("a" * length for length in (31, 32, 63, 64, 255, 256)),
]
TEXT_EXTRAS: dict[str, list[object]] = {
    "listen.host": ["127.0.0.1", "0.0.0.0"],
    "device.stationId": ["c300x-0123456789ab", "c300x-0123456789AB"],
}
ITEM_VALUES: list[object] = [[1], ITEMS[:1], [{"id": "old", "name": "Old", "type": "light"}]]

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
FIRST = next(iter(DEVICES))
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
        # Written by Home Assistant up to 3.7.0, read by no one: ignored, and dropped by a save.
        ("old-device-model-and-firmware", "-", _text(_with(_with(MINIMAL, ("device", "model"), "C300X"),
                                                           ("device", "firmware"), "1.7.19"))),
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


def _station_cases() -> list[tuple[str, str, str]]:
    """Files that reach the loader's three questions to the station."""

    actions = _with(MINIMAL, ("maintenance",), {
        "enabled": True, "adminToken": "admin token",
        "qmlPatch": {"enabled": True, "script": "/x/patch.sh"},
        "guiReload": {"enabled": True, "script": "/x/reload.sh"},
    })
    cases = [
        ("minimal", MINIMAL),
        ("high-resolution-and-display-actions", _with(actions, ("video", "av", "highResolution"), True)),
        ("display-patch-without-script", _with(actions, ("maintenance", "qmlPatch", "script"), "")),
        ("display-restart-without-script", _with(actions, ("maintenance", "guiReload", "script"), "")),
    ]
    return [("!station/" + name, "-", _text(config)) for name, config in cases]


def _label(value: object) -> str:
    if isinstance(value, str) and len(value) > 8 and len(set(value)) == 1:
        return f"{json.dumps(value[0])}*{len(value)}"
    return json.dumps(value)


def _row_values(path: tuple[str, ...]) -> list[object]:
    node: object = FULL
    for key in path:
        node = node[key]  # type: ignore[index]
    if isinstance(node, bool):
        values = BOOLS
    elif isinstance(node, int):
        values = NUMBERS + (PORTS if path[-1].lower().endswith(("port", "portstart")) else POSITIVES)
    elif isinstance(node, str):
        values = TEXTS + TEXT_EXTRAS.get(".".join(path), [])
    else:
        values = ITEM_VALUES
    return COMMON + values


def _value_cases(label: str, base: dict) -> list[tuple[str, str, str]]:
    return [(f"value/{label}/{'.'.join(path)}/{_label(value)}", "-", _text(_with(base, path, value)))
            for path in LEAVES for value in _row_values(path)]


def _precedence_cases() -> list[tuple[str, str, str]]:
    cases = []
    paths = [tuple(key.split(".")) for key in FIELD_ORDER]
    for index, path in enumerate(paths):
        if index + 1 < len(paths):
            cases.append(("pair/" + FIELD_ORDER[index], "-",
                          _text(_with(_with(FULL, path, WRONG), paths[index + 1], WRONG))))
        if index % RUN_STEP == 0:
            run = FULL
            for later in paths[index:]:
                run = _with(run, later, WRONG)
            cases.append(("run/" + FIELD_ORDER[index], "-", _text(run)))
    return cases


@pytest.fixture
def station(tmp_path_factory):
    folder = tmp_path_factory.mktemp("config-golden")
    named, qt5, c100x = folder / "dbfiles_ws.xml", folder / "libQt5Core.so.5", folder / "BtClass100"
    curl = os.environ.get("CURL_INCLUDE_DIR", "")
    binary = folder / "probe"
    result = subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
         *([f"-idirafter{curl}"] if curl else []),
         f"-DC300X_QT5_DISPLAY_MARKER={json.dumps(str(qt5))}",
         f"-DC300X_C100X_DISPLAY_MARKER={json.dumps(str(c100x))}",
         f"-DC300X_DEVICE_INFO_XML={json.dumps(str(named))}",
         str(NATIVE / "test/config_golden_test.c"), *sources_naming("C300X_DEVICE_INFO_XML"),
         str(agent_archive(sanitize=True)), "-Wl,--wrap=fsync", "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr

    def probe(number: int, cases: list[tuple[str, str, str]], sweep_after: int | None) -> list[dict]:
        work = folder / f"work-{number}"
        work.mkdir(exist_ok=True)
        lines = [
            f"{name}\t{token}\t{_hex(content.encode()) if set(content) & set('\n\t') else content}\n"
            for name, token, content in cases]
        if sweep_after is not None:
            lines.insert(sweep_after, "@sweep\n")
        result = subprocess.run(
            [str(binary), str(work / "config.json")], input="".join(lines),
            capture_output=True, text=True, timeout=300, env={**os.environ, "UBSAN_OPTIONS": "halt_on_error=1"},
        )
        assert result.returncode == 0 and result.stderr == "", result.stdout[-2000:] + result.stderr
        assert sorted(path.name for path in work.iterdir() if path.name.startswith("config.json")) in (
            [], ["config.json"]), "a save left a temporary file"
        return _parse(result.stdout)

    def run(device: str, *batches: list[tuple[str, str, str]], sweep_after: int | None = None) -> list[dict]:
        """The batches on one station, side by side, each with a working file of its own;
        "@sweep" goes into the first."""

        model, firmware, has_qt5, has_c100x = DEVICES[device]
        for path, present in ((qt5, has_qt5), (c100x, has_c100x), (named, model is not None)):
            path.unlink(missing_ok=True)
            if present:
                path.write_text(
                    f"<root><webserver_type>{model}</webserver_type><ver_webserver>{firmware}</ver_webserver></root>\n"
                    if path is named else "")
        with ThreadPoolExecutor(len(batches)) as pool:
            answered = list(pool.map(probe, range(len(batches)), batches,
                                     [sweep_after, *[None] * (len(batches) - 1)]))
        return [record for records in answered for record in records]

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
        else:
            raise AssertionError(line)
    return records


def _digest(parts: list[object]) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _file_answer(record: dict, members: dict[str, dict], *, saved_text: bool) -> dict:
    """One file's whole answer; the members against the full file's load or
    against a load without a file, whichever says it shorter: a file without
    one key then shows that key's default."""

    differing = {
        against: {key: value for key, value in record["members"].items() if members[against][key] != value}
        for against in ("base", "no-path")}
    against = min(differing, key=lambda name: len(differing[name]))
    return {
        "load": record["load"], "members_unlike": against, "members": differing[against],
        "save": record["save"], "saved": record.get("saved") if saved_text else record["saved_hash"],
        "second_save_changed": record["second_save_changed"], "reads_back_equal": record["reads_back_equal"],
        "equal_to_base": record["equal_to_base"],
    }


def _answers(run) -> dict:
    """Everything the agent answers: on the first station in full, on every
    station the files that reach the loader's questions to it."""

    named, stations = _named_cases(), _station_cases()
    # Each batch starts with the full file, which the others are compared with.
    records = run(FIRST, named + stations, named[:1] + _value_cases("full", FULL),
                  named[:1] + _value_cases("minimal", MINIMAL) + _precedence_cases(), sweep_after=len(named))
    members = {record["name"][1:]: record["members"] for record in records if record["name"].startswith("!")}
    answers: dict = {"defaults": members["no-path"], "files": {}, "equal": {}, "values": {},
                     "first_reported": {}, "stations": {}}
    by_name = {record["name"]: record for record in records}
    for name, _, _ in named:
        answers["files"][name[1:]] = _file_answer(by_name[name], members, saved_text=name[1:] in SAVED_TEXT)
    # c300x_config_persisted_equal per member: mostly "notices a change", so name the others.
    equal = {record["name"][6:]: record["answer"] for record in records if record["name"].startswith("equal/")}
    answers["equal"] = {
        "ignores": sorted(key for key, value in equal.items() if value == "11"),
        "other": {key: value for key, value in equal.items() if value not in ("00", "11")},
        "members_checked": len(equal),
    }
    for device in DEVICES:
        found = records if device == FIRST else run(device, stations)
        by_station = {record["name"]: record for record in found}
        # Without the full file in the run: no comparison against it.
        answers["stations"][device] = {
            name[len("!station/"):]: {key: value for key, value in _file_answer(
                by_station[name], members, saved_text=False).items() if key != "equal_to_base"}
            for name, _, _ in stations}
    for label in ("full", "minimal"):
        for path in LEAVES:
            key = ".".join(path)
            errors: dict[str, list[str]] = {}
            accepted, refused = [], []
            for value in _row_values(path):
                record = by_name[f"value/{label}/{key}/{_label(value)}"]
                everything = [_label(value), record["members_hash"], record["save"], record["saved_hash"],
                              record["second_save_changed"], record["reads_back_equal"], record["equal_to_base"]]
                if record["load"][0]:
                    accepted.append(everything)
                else:
                    errors.setdefault(record["load"][1], []).append(_label(value))
                    refused.append(everything)
            answers["values"][f"{label}/{key}"] = {
                "errors": errors, "accepted": [entry[0] for entry in accepted],
                "accepted_answers": _digest(accepted), "refused_answers": _digest(refused),
            }
    for index, key in enumerate(FIELD_ORDER):
        alone = by_name[f"value/full/{key}/{_label(WRONG)}"]["load"]
        assert not alone[0], f"{key} accepts the value the pairs use as a wrong one"
        reported = {"alone": alone[1]}
        if index + 1 < len(FIELD_ORDER):
            reported["with_the_next_key_wrong"] = by_name["pair/" + key]["load"][1]
        if index % RUN_STEP == 0:
            reported["with_every_later_key_wrong"] = by_name["run/" + key]["load"][1]
        answers["first_reported"][key] = reported
    return answers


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
    assert sorted(FIELD_ORDER) == sorted(".".join(path) for path in LEAVES)


def _lines(node: object, depth: int = 0) -> str:
    """JSON with one line per pinned answer, so a changed answer is one changed line."""

    if not isinstance(node, dict) or depth == 3 or not node:
        return json.dumps(node, sort_keys=True, ensure_ascii=True)
    pad = " " * (depth + 1)
    return "{\n" + ",\n".join(
        f"{pad}{json.dumps(key)}: {_lines(node[key], depth + 1)}" for key in sorted(node)) + "\n" + " " * depth + "}"


def test_the_agent_answers_as_pinned(station):
    # One test for all answers: under pytest-xdist a fixture shared by several
    # tests may be computed on more than one worker.
    answers = json.loads(json.dumps(_answers(station)))
    if os.environ.get("C300X_WRITE_CONFIG_GOLDEN") == "1":
        GOLDEN.write_text(_lines(answers) + "\n", encoding="utf-8")
    _assert_stations_differ_where_the_loader_asks_them(answers)
    _assert_saved_files_read_back_as_loaded(answers)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for section in sorted(golden.keys() | answers.keys()):
        before, after = golden.get(section, {}), answers.get(section, {})
        differing = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
        assert not differing, (
            f"{section}: {len(differing)} differ, first {differing[0]}: "
            f"pinned {before.get(differing[0])!r}, now {after.get(differing[0])!r}")
    assert golden == answers


def _assert_stations_differ_where_the_loader_asks_them(answers: dict) -> None:
    """The station files reach each of the loader's three questions."""

    def answer(device: str, name: str) -> dict:
        return answers["stations"][device][name]

    # The camera keeps the low resolution on a 3.0.6, not on a 1.7.19.
    for name in ("minimal", "high-resolution-and-display-actions"):
        assert answer("c300x-3.0.6", name)["members"].get("video_av_high_resolution") == "0"
        assert answer(FIRST, name)["members"].get("video_av_high_resolution") != "0"
    # A C100X can neither patch nor restart its display: the script is not needed.
    for name in ("display-patch-without-script", "display-restart-without-script"):
        assert answer(FIRST, name)["load"][0] == 0
        assert answer("c100x-1.5.8", name)["load"] == [1, ""]


def _assert_saved_files_read_back_as_loaded(answers: dict) -> None:
    """Nothing the agent accepts is lost or changed by its own save."""

    files = [("files", name, answer) for name, answer in answers["files"].items()]
    files += [(device, name, answer) for device, cases in answers["stations"].items() for name, answer in cases.items()]
    for where, name, answer in files:
        if answer["load"][0] and answer["save"][0] == 1:
            assert answer["reads_back_equal"] == 1 and answer["second_save_changed"] == 0, (where, name)

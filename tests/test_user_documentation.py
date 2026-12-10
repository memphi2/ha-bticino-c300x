"""Focused documentation contracts for removal and WebRTC policy choices."""

from __future__ import annotations

import asyncio
import json
import posixpath
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from custom_components.bticino_c300x.camera_media.webrtc_ice_filter import (
    ice_candidate_should_pass,
)
from custom_components.bticino_c300x.const import (
    CONF_VIDEO_ENABLED,
    DEFAULT_WEBRTC_ICE_POLICY,
    WEBRTC_ICE_POLICIES,
)
from tests.test_config_flow_helpers import _options_flow
from tests.test_native_http_video_resolution import OFFERS, Offer
from tests.test_options_display_menu import _entry

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
# Links relative to docs/; a page in a subfolder links them relative to itself.
ICE_LINK = "reference.md#connection-paths-for-the-live-picture"
REMOVAL_LINK = "classe-300x/5-update-and-removal.md#remove-the-integration"
SETUP_PAGES = ("classe-300x/1-setup.md", "classe-100x/1-setup.md")
ADDRESS_GROUPS = {
    "IPv4": "192.0.2.5",
    "IPv4 link-local": "169.254.1.1",
    "IPv6 link-local": "fe80::1%eth0",
    "IPv6 ULA": "fd12::1",
    "Other IPv6": "2001:db8::1",
}


def section(document: str, heading: str) -> str:
    text = (DOCS / document).read_text(encoding="utf-8")
    return text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]


def test_support_policy_matches_latest_dated_stable_release():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    versions = re.findall(r"^## v(\d+\.\d+\.\d+) - \d{4}-\d{2}-\d{2}$", changelog, re.M)
    assert versions, "A stable release must be documented in the changelog"
    stable = versions[0]
    minor = stable.rsplit(".", 1)[0]
    support = (ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    assert f"- `{minor}.x`: current stable ({stable})" in support
    assert support.count("current stable") == 1


def relative_link(document: str, link: str) -> str:
    """``link`` (relative to docs/) as the page ``document`` writes it."""

    target, anchor = link.split("#", 1)
    return f"{posixpath.relpath(target, posixpath.dirname(document) or '.')}#{anchor}"


def flat(text: str) -> str:
    return " ".join(text.split())


def test_330_release_announces_intercom_and_outdoor_calls_without_the_monitor_dashboard():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    changes = changelog.split("## v3.3.0 -", 1)[1].split("\n## ", 1)[0]
    notes = (ROOT / ".github/release-notes/v3.3.0.md").read_text(encoding="utf-8")
    for text in (changes, notes):
        assert "**Intercom calls:**" in text
        summary = flat(text)
        for marker in ("**Outdoor units without a camera:**", "**Connected, audio only**", "HomeKit",
                       "**Outdoor unit discovery:**", "outside a doorbell ring"):
            assert marker in summary
        for marker in ("page 0", "dashboard on the station display", "dashboard renderer", "ha-c300x-dashboard"):
            assert marker not in summary.lower()


@pytest.mark.parametrize("model", ["classe-300x", "classe-100x"])
def test_pinned_entrance_guide_distinguishes_watching_from_a_call(model):
    guide = flat((DOCS / model / "2-use.md").read_text(encoding="utf-8"))
    assert "**Stream**" in guide and "**Stop**" in guide
    assert "**Answer**" in guide and "**Hang Up**" in guide
    assert "pinned card itself has no **Stream**" not in guide


@pytest.mark.parametrize("document", SETUP_PAGES)
def test_manual_card_setup_selects_the_indoor_station_camera(document):
    setup = flat(section(document, "Add the Card"))
    assert "**Doorbell camera** on the indoor station" in setup


@pytest.mark.parametrize("document", SETUP_PAGES)
def test_setup_describes_the_current_repair_and_device_picker(document):
    setup = flat(section(document, "Add the Card"))
    strings = json.loads((ROOT / "custom_components/bticino_c300x/strings.json").read_text())
    checkbox = strings["issues"]["frontend_card_setup_hint"]["fix_flow"]["step"]["confirm"]["data"]["include_unit_cards"]
    assert checkbox in setup
    assert all(label in setup for label in ("**Card type**", "**Device**", "**Outdoor entrance**"))


def test_camera_roles_are_listed_on_their_own_device_pages():
    entrances, station = section("reference.md", "Entities").split("Station entities:", 1)
    assert "| Doorbell camera |" not in entrances
    assert "| Doorbell camera |" in station
    fixed = next(row for row in entrances.splitlines() if row.startswith("| Camera |"))
    # On 1.7.19 and 2.0.2 its quality follows Live view; nothing promises Low only.
    assert "only entrance" in fixed and "**Live view**" in fixed and "Low stream" not in fixed


def test_visitor_guide_says_where_each_snapshot_is_saved():
    guide = flat(section("classe-300x/2-use.md", "Visitor Images"))
    assert "**Doorbell camera** on the indoor station" in guide
    assert "**Camera** on an outdoor unit" in guide
    assert "With **Doorbell calls** on High" in guide
    assert "same feed as its live view" in guide


def ice_rows():
    text = section("reference.md", "Connection Paths for the Live Picture")
    rows = re.findall(r"^\| ([^|]+) \| `([^`]+)` \| ([^|]+) \| ([^|]+) \|$", text, re.M)
    assert len(rows) == len(WEBRTC_ICE_POLICIES)
    assert {row[1] for row in rows} == set(WEBRTC_ICE_POLICIES)
    return {policy: (label, set() if dropped == "None" else set(dropped.split("; ")))
            for label, policy, dropped, _use in rows}


@pytest.mark.parametrize("policy", WEBRTC_ICE_POLICIES)
def test_documented_ice_choices_and_drops_match_actual_filter(policy):
    label, dropped = ice_rows()[policy]
    translations = json.loads((ROOT / "custom_components/bticino_c300x/strings.json").read_text())
    assert label == translations["selector"]["webrtc_ice_policy"]["options"][policy]
    assert dropped <= ADDRESS_GROUPS.keys()
    for group, address in ADDRESS_GROUPS.items():
        candidate = f"candidate:1 1 udp 1 {address} 5000 typ host"
        assert ice_candidate_should_pass(candidate, policy) == (group not in dropped)


def test_ice_docs_state_real_default_and_non_absolute_family_filter():
    text = " ".join(section("reference.md", "Connection Paths for the Live Picture").split())
    assert f"recommended** (`{DEFAULT_WEBRTC_ICE_POLICY}`)." in text
    for phrase in (
        "TURN relay candidates", "mDNS `.local` candidates", "unparseable candidate lines",
        "provider-to-browser", "answer SDP", "trickled candidates",
        "Browser-to-provider candidates are not filtered",
        "IPv4 only is not a guarantee of an IPv4-only connection",
        "IPv4-mapped IPv6", "not just globally routable", "not their priority",
        "does not install a device patch",
    ):
        assert phrase in text
    for policy in WEBRTC_ICE_POLICIES:
        for address in ("2001:db8::1", "fd12::1", "fe80::1"):
            assert ice_candidate_should_pass(f"candidate:1 1 udp 1 {address} 9 typ relay", policy)
        assert ice_candidate_should_pass("candidate:1 1 udp 1 camera.local 9 typ host", policy)
        assert ice_candidate_should_pass("unparseable", policy)
    assert ice_candidate_should_pass("candidate:1 1 udp 1 ::ffff:192.0.2.5 9 typ host", "ipv4_only")
    assert not ice_candidate_should_pass("candidate:1 1 udp 1 ::1 9 typ host", "prefer_ipv4_ula")


@pytest.mark.parametrize("document", [*SETUP_PAGES, "reference.md"])
def test_setup_docs_link_policy_and_removal_guides(document):
    text = (DOCS / document).read_text(encoding="utf-8")
    for link in (ICE_LINK, REMOVAL_LINK):
        if document != link.split("#")[0]:
            assert f"]({relative_link(document, link)})" in text, link
    assert "IPv4 and local IPv6 (ULA) -" in text
    assert "## Connection Paths for the Live Picture" in (DOCS / ICE_LINK.split("#")[0]).read_text()
    assert "## Remove the Integration" in (DOCS / REMOVAL_LINK.split("#")[0]).read_text()


# Rooting tools of other projects; the user pages name none of them.
ROOTING_PROJECTS = (
    "fquinto",
    "davemajor/c300x-root",
    "davemajor/bticino-c300x-usb-root",
    "daniel-sc/bticino-c100x-firmware-tools",
    "jorgeavlobo",
)
SSH_SECTION = "Enable SSH on the Station"


@pytest.mark.parametrize("document", SETUP_PAGES)
def test_setup_pages_say_ssh_root_is_needed_and_name_no_rooting_tool(document):
    rooting = flat(section(document, SSH_SECTION))
    for phrase in ("The integration needs root access to the station over SSH.",
                   "It cannot root a stock station itself",
                   "this project provides no firmware images, no tools and no rooting instructions",
                   "at your own risk and without warranty", "Flashing can brick the station",
                   "Enable nothing but SSH: no camera, MQTT or other extras."):
        assert phrase in rooting, phrase
    assert re.findall(r"\]\((https?://[^)]+)\)", rooting) == []


def test_no_separate_rooting_page_and_no_link_to_a_rooting_tool():
    assert not (DOCS / "root-access.md").exists()
    texts = [path for path in ROOT.rglob("*.md")
             if not {".git", ".venv", "node_modules"} & set(path.relative_to(ROOT).parts)]
    assert [path for path in texts if "root-access.md" in path.read_text(encoding="utf-8")] == []
    # The README sends the reader to the setup pages' SSH section.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    anchor = SSH_SECTION.lower().replace(" ", "-")
    for page in SETUP_PAGES:
        assert f"](docs/{page}#{anchor})" in readme, page
    user_pages = [ROOT / "README.md", *DOCS.glob("*.md"), *DOCS.glob("classe-*/*.md")]
    for document in user_pages:
        text = document.read_text(encoding="utf-8")
        assert not any(f"github.com/{project}" in text for project in ROOTING_PROJECTS), document.name
        if document.parent.name.startswith("classe-") and document.name == "1-setup.md":
            assert not any(project.split("/")[0] in text for project in ROOTING_PROJECTS), document.name


# The manufacturer's app is not named in user texts; CHANGELOG.md and the
# release notes keep the published history and lie outside these folders.
VENDOR_APP_NAME = re.compile(
    r"bticino[\s-]*app(?:lication)?\b|bticino['’]s\s+app\b|\bapp\s+bticino"
    r"|\bappli(?:cation|cazione)\s+bticino|\baplicaci[oó]n\s+bticino|door\s+entry\s+app",
    re.IGNORECASE,
)
# Neither "a smartphone" nor a bare "the app" stands for the manufacturer's
# app: in Home Assistant both read as Home Assistant on a phone (the Companion
# app). The Forwarding choice is named "Smartphone" and stays allowed; the
# developer pages under docs/dev/ are not user texts.
VENDOR_APP_STAND_IN = re.compile(
    r"\ba\s+smartphone\b|auf\s+dem\s+Smartphone|sur\s+le\s+smartphone"
    r"|en\s+el\s+smartphone|sullo\s+smartphone|\bthe\s+app\b",
    re.IGNORECASE,
)


def _vendor_app_texts() -> list[Path]:
    component = ROOT / "custom_components" / "bticino_c300x"
    return [
        ROOT / "README.md",
        *sorted(DOCS.rglob("*.md")),
        component / "strings.json",
        *sorted((component / "translations").glob("*.json")),
        component / "frontend" / "c300x-translations.js",
        component / "services.yaml",
        *sorted((ROOT / "blueprints").rglob("*.yaml")),
        *sorted((component / "blueprints").rglob("*.yaml")),
    ]


def test_user_texts_do_not_name_the_manufacturers_app():
    named = [f"{path.relative_to(ROOT)}: {match.group(0)!r}"
             for path in _vendor_app_texts()
             for match in VENDOR_APP_NAME.finditer(path.read_text(encoding="utf-8"))]
    assert named == []


def test_user_texts_call_the_vendor_app_the_manufacturers_app():
    ambiguous = [f"{path.relative_to(ROOT)}: {match.group(0)!r}"
                 for path in _vendor_app_texts()
                 if (DOCS / "dev") not in path.parents
                 for match in VENDOR_APP_STAND_IN.finditer(path.read_text(encoding="utf-8"))]
    assert ambiguous == []


def test_removal_docs_distinguish_entry_package_device_and_retained_data():
    text = flat(section(REMOVAL_LINK.split("#")[0], "Remove the Integration"))
    for phrase in (
        "separate operations", "does not uninstall the device agent",
        "Settings > Devices & services", "**Delete**", "**Marketplace (HA 2026.11+):**",
        "**Uninstall**", "**HACS:**", "**Remove**", "**Manual installation:**",
        "custom_components/bticino_c300x", "no other station entry still uses it",
        "actually includes their media storage", "A Home Assistant backup is not a backup of the station",
        "no longer cleaned up", "A new entry does not take over the old images",
        ".storage/bticino_c300x.snapshots.<entry_id>", "does not revoke the agent's keys",
        "does not purge", "does not erase older backup copies",
        "Do not edit `.storage` while Home Assistant is running",
    ):
        assert phrase in text, phrase
    # The evidence behind the steps stays with the developer notes.
    evidence = flat(section("dev/behaviour-details.md", "Data That Can Remain"))
    assert "HA/HACS UI sources checked on **2026-11-16**" in evidence
    assert "no removal operation was performed" in evidence
    assert text.index("backup before removing configuration") < text.index("**Delete**")
    assert text.index("**Delete**") < text.index("**Uninstall**")
    for url in (
        "https://www.home-assistant.io/common-tasks/general/#removing-an-integration-instance",
        "https://www.home-assistant.io/integrations/marketplace/#uninstalling-a-repository",
        "https://www.hacs.xyz/docs/use/repositories/dashboard/#removing-a-repository",
        "https://www.home-assistant.io/common-tasks/general/backups/",
    ):
        assert url in text


def test_agent_removal_docs_disclose_writes_backup_removal_and_reboot():
    text = flat(section(REMOVAL_LINK.split("#")[0], "Remove the Device Agent"))
    for phrase in (
        "writes to the station and restarts it", "not the same as deleting the entry",
        "no active call or recording", "only when you want the agent gone",
        "config.json", "on success, its backups",
        "restarts the station", "starts SSH",
        "keeps the agent and its backups", "Steps that already ran are not always undone",
        "not a factory reset", "does not touch Home Assistant media or backups",
        "gives fquinto's old MQTT bridge (`/etc/tcpdump2mqtt/TcpDump2Mqtt`) its start rights back",
        "its start link stays as the **Legacy MQTT bridge** switch left it",
    ):
        assert phrase in text, phrase
    script = (ROOT / "native_agent/scripts/remove_agent.sh").read_text()
    assert 'rm -rf "$AGENT_DIR" "$BACKUP_ROOT"' in script
    assert "schedule_reboot" in script


def test_three_documentation_rules_are_closed_with_evidence_only():
    rules = yaml.safe_load((ROOT / "custom_components/bticino_c300x/quality_scale.yaml").read_text())["rules"]
    for rule in ("docs-removal-instructions", "docs-installation-parameters", "docs-configuration-parameters"):
        assert rules[rule]["status"] == "done"
        assert rules[rule]["comment"]
    audit = (DOCS / "dev" / "quality-scale.md").read_text()
    assert "test_user_documentation.py" in audit
    assert f"](../{REMOVAL_LINK})" in audit
    assert f"](../{ICE_LINK})" in audit


def _c_skip(text, index):
    """The index after the string, character literal or comment at ``index``, else ``index``."""
    if text.startswith("/*", index):
        return text.index("*/", index) + 2
    if text.startswith("//", index):
        return text.index("\n", index)
    if text[index] in "\"'":
        end = index + 1
        while text[end] != text[index]:
            end += 2 if text[end] == "\\" else 1
        return end + 1
    return index


def _c_args(text, index):
    """The top-level arguments of the parenthesis at ``index`` and the index of its closing one."""
    args, depth, start = [], 0, index + 1
    while True:
        end = _c_skip(text, index)
        if end != index:
            index = end
            continue
        if text[index] in "([{":
            depth += 1
        elif text[index] in ")]}":
            depth -= 1
            if not depth:
                args.append(text[start:index])
                return [arg.strip() for arg in args], index
        elif text[index] == "," and depth == 1:
            args.append(text[start:index])
            start = index + 1
        index += 1


def _c_functions(source):
    """Every function defined in the C ``source``, by name, with its full text."""
    functions = {}
    for match in re.finditer(r"^[A-Za-z_][^;{}()\n]*?\b(\w+)\([^;{}]*?\)\s*\{", source, re.MULTILINE):
        end = match.end() - 1
        assert source[end] == "{"
        depth = 0
        while True:
            skipped = _c_skip(source, end)
            if skipped != end:
                end = skipped
                continue
            depth += {"{": 1, "}": -1}.get(source[end], 0)
            end += 1
            if not depth:
                break
        functions[match[1]] = source[match.start():end]
    return functions


def _c_function(source, name):
    """The text of the C function ``name`` defined in ``source``; fails when it is not defined there."""
    functions = _c_functions(source)
    assert name in functions, f"no C function {name}"
    return functions[name]


_C_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof"}
_ERROR_MEMBER = re.compile(r'\\"error\\"\s*:\s*\\"((?:[^"\\]|\\[^"])*)\\"')
_CODE = re.compile(r"[a-z0-9_]+")
_FORMAT = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?(?:hh|h|ll|l|z|j|t)?[a-zA-Z]")
# Calls that get a client socket without answering it.
_NO_ANSWER = {"close_agent_socket": "closes the socket and sends nothing"}


def _c_calls(text):
    """``(callee, arguments)`` of each call in the body of the C function ``text``."""
    blank = _c_blank(text)
    body = blank.index("{")
    for call in re.finditer(r"\b(\w+)\s*\(", blank[body:]):
        if call[1] not in _C_KEYWORDS:
            yield call[1], _c_args(text, body + call.end() - 1)[0]


def _c_params(text):
    """The parameter names of the C function ``text``."""
    params, _ = _c_args(text, text.index("("))
    return [re.search(r"(\w+)\s*(?:\[[^]]*\])?$", param)[1] for param in params if param not in ("", "void")]


def _c_literals(expression):
    """The string literal ``expression`` is, or the two of ``cond ? "a" : "b"``; None for anything else."""
    blank = _c_blank(expression)
    if re.fullmatch(r"[^?:]+\?[\s]*:[\s]*", blank):
        question = blank.index("?")
        colon = blank.index(":", question)
        sides = [expression[question + 1:colon], expression[colon + 1:]]
    elif blank.strip():
        return None
    else:
        sides = [expression]
    return ["".join(re.findall(r'"((?:[^"\\]|\\.)*)"', side)) for side in sides]


def _client_answers(functions, roots, resolved=None, ignore=None):
    """``(status, code)`` of each error answer a client socket gets, and the ``resolved`` helpers met.

    ``roots`` holds ``(function, socket expression)`` pairs. A call that hands the socket to a function
    of ``functions`` is followed with its arguments bound to that function's parameters. Any other call
    that gets the socket answers the client, unless ``_NO_ANSWER`` or ``ignore`` names it with a reason.
    The body of an answer, its last argument followed back through the callers, must be a string literal
    (or a ``?:`` of two), a buffer that an ``snprintf`` of the function owning it fills, or a call to a
    ``resolved`` helper whose codes the caller reads in another way. A code is the
    ``\\"error\\":\\"<code>\\"`` member of that body, or the literal given for the member's ``%s``; its
    status is the HTTP status among the other arguments. Anything else fails, so no answer goes unread.
    """
    resolved, ignore = resolved or {}, {**_NO_ANSWER, **(ignore or {})}
    answers, helpers = set(), set()

    def bound(expression, frame):
        return frame[1].get(expression, (expression, frame))

    def codes_of(literals, where):
        for code in literals:
            assert _CODE.fullmatch(code), f"{where}: the error code {code!r} is not [a-z0-9_]+"
        return literals

    def body_codes(expression, frame, where):
        expression, frame = bound(expression, frame)
        literals = _c_literals(expression)
        if literals is not None:
            return codes_of([code for literal in literals for code in _ERROR_MEMBER.findall(literal)], where)
        fills = [args for callee, args in _c_calls(functions[frame[0]]) if callee == "snprintf" and args[0] == expression]
        callee = re.match(r"(\w+)\s*\(", expression)
        if callee and callee[1] in resolved:
            helpers.add(callee[1])
            return []
        assert fills, f"{where}: the body {expression!r} is neither a literal nor a buffer built in {frame[0]}"
        codes = []
        for args in fills:
            formats = _c_literals(args[2])
            assert formats is not None and len(formats) == 1, f"{where}: the format of {expression!r} is not a literal"
            for member in _ERROR_MEMBER.finditer(formats[0]):
                if member[1] != "%s":
                    codes += codes_of([member[1]], where)
                    continue
                argument = args[3 + len(_FORMAT.findall(formats[0][:member.start(1)].replace("%%", "")))]
                argument, owner = bound(argument, frame)
                literals = _c_literals(argument)
                assert literals is not None, f"{where}: the error code {argument!r} in {owner[0]} is not a literal"
                codes += codes_of(literals, where)
        return codes

    def visit(name, fd, bindings, depth):
        assert name in functions, f"no C function {name}"
        assert depth < 16, f"{name}: the client socket is handed on too deeply"
        frame = (name, bindings)
        for callee, args in _c_calls(functions[name]):
            if fd not in args:
                continue
            if callee in functions:
                params = _c_params(functions[callee])
                visit(callee, params[args.index(fd)], {p: bound(a, frame) for p, a in zip(params, args, strict=True)}, depth + 1)
                continue
            if callee in ignore:
                continue
            where = f"{name}: {callee}({', '.join(args)})"
            codes = body_codes(args[-1], frame, where)
            if not codes:
                continue
            others = [bound(arg, frame)[0] for index, arg in enumerate(args[:-1]) if index != args.index(fd)]
            statuses = [int(status) for arg in others for status in re.findall(r"\b[1-5]\d\d\b", _c_blank(arg))]
            assert len(statuses) in (1, len(codes)), f"{where}: no literal HTTP status for {codes}"
            answers.update(zip(statuses * len(codes) if len(statuses) == 1 else statuses, codes, strict=True))

    for name, fd in roots:
        visit(name, fd, {}, 0)
    return answers, helpers


def _c_blank(text):
    """``text`` with its string and character literals and comments turned into spaces, at the same length."""
    blanked, index = [], 0
    while index < len(text):
        end = _c_skip(text, index)
        blanked.append(" " * (end - index) if end != index else text[index])
        index = max(end, index + 1)
    return "".join(blanked)


def _api_error_rows(heading):
    """``(status, code)`` of each row of the error table in the API.md section after ``heading``."""
    section = (ROOT / "native_agent/API.md").read_text().split(heading, 1)[1].split("\n### ", 1)[0]
    table = section.split("\nErrors:\n", 1)[1].strip().split("\n\n", 1)[0].splitlines()
    assert table[:2] == ["| Status | `error` | Meaning |", "| --- | --- | --- |"], heading
    rows = set()
    for line in table[2:]:
        row = re.match(r"\|\s*`?(\d{3})`?\s*\|\s*`?([a-z0-9_]+)`?\s*\|", line)
        assert row, f"unreadable error row after {heading}: {line}"
        rows.add((int(row[1]), row[2]))
    return rows


def test_the_api_lists_every_error_the_agent_update_answers_with():
    # The handler refuses a request itself, also through the send_* helpers it
    # hands its client socket to, before the install starts.
    functions = _c_functions((ROOT / "native_agent/src/http.c").read_text())
    replies, helpers = _client_answers(functions, [("handle_agent_update_apply", "client_fd")], resolved={
        "agent_update_error_json": "a failed install: the codes of its enum switch, with the status "
                                   "agent_update_error_status picks, are added below",
    })
    assert helpers == {"agent_update_error_json"}
    assert (403, "maintenance_unauthorized") in replies
    # A failed install answers agent_update_error_json(error) with the status
    # agent_update_error_status(error) picks for the same error.
    handler = functions["handle_agent_update_apply"]
    assert "agent_update_error_status(summary.error)" in handler
    assert "agent_update_error_json(summary.error)" in handler
    update = _c_functions((ROOT / "native_agent/src/agent_update.c").read_text())
    text = update["agent_update_error_json"]
    returns = re.findall(r"\breturn\b([^;]*);", _c_blank(text))
    assert returns and not any(value.strip() for value in returns), "agent_update_error_json returns a non-literal"
    install = set(_ERROR_MEMBER.findall(text))
    cases = dict(re.findall(r'(?:case (\w+)|default):\s*return "(?:[^"\\]|\\.)*?\\"error\\"\s*:\s*\\"([a-z0-9_]+)\\"',
                            text))
    assert set(cases.values()) == install
    special, status, other = re.search(r"return error == (\w+) \? (\d{3}) : (\d{3});",
                                       update["agent_update_error_status"]).groups()
    replies |= {(int(status) if error == special else int(other), code) for error, code in cases.items()}
    assert (409, "update_root_already_writable") in replies
    assert replies == _api_error_rows("`POST /api/v1/maintenance/update/apply`")
    # read_bounded_text_file also fails for a file that is empty or holds only line breaks.
    api = (ROOT / "native_agent/API.md").read_text()
    row = api.split("| `400` | `update_manifest_missing` |", 1)[1].split("\n", 1)[0]
    assert "missing, empty or only line breaks, unreadable or 8 KiB or larger" in row


def test_the_label_write_is_documented_as_the_qml_write_job_it_is():
    """The label apply/restore runs with the QML write deadline and grace
    period; no part of the developer texts may still call it synchronous."""

    label = (ROOT / "native_agent/src/device_user_label.c").read_text()
    start = label.split("int c300x_label_job_start(", 1)[1].split("\n}", 1)[0]
    assert "C300X_QML_WRITE_TIMEOUT_MS" in start and "C300X_QML_WRITE_TERM_GRACE_MS" in start
    api = " ".join((ROOT / "native_agent/API.md").read_text().split())
    architecture = " ".join((ROOT / "docs/dev/architecture.md").read_text().split())
    for stale in (
        "label apply/restore are **synchronous**", "without an execution deadline",
        "block HTTP dispatch and graceful shutdown indefinitely",
        "synchronous label transaction", "exit-status-only",
        "| Label apply/restore | none",
    ):
        assert stale not in api and stale not in architecture, stale
    assert "Label apply/restore is not: it is a QML write job" in api
    assert "| Label apply/restore (QML write jobs, see below) | 30 s |" in architecture


def test_every_display_call_follows_the_ui_port_as_the_api_says():
    api = (ROOT / "native_agent/API.md").read_text()
    listeners = api.split("## Listeners", 1)[1].split("\n## ", 1)[0]
    assert "Every display call follows `listen.uiPort`" in listeners
    assert "8090" not in listeners
    # The Display patch writes only the configured port into the pages it
    # generates; a fixed port there would not follow listen.uiPort.
    script = (ROOT / "native_agent/scripts/qml_patch.sh").read_text(encoding="utf-8")
    ports = re.findall(r'127\.0\.0\.1:(\$[a-z_]+|" [a-z_]+ "|\S*)', script)
    assert len(ports) >= 2
    assert set(ports) <= {"$feature_port", "$core_port", '" port "'}, ports
    # Device files keep 8090 only as the libraries' default until a page hands
    # them the configured base URL, and never open a fixed URL.
    adapter = ROOT / "device_qml/c100x"
    sources = [path for path in sorted((ROOT / "device_qml").rglob("*.qml"))
               + sorted((ROOT / "device_qml").rglob("*.js")) if adapter not in path.parents]
    # The C100X adapter reaches the agent on the default port only; its
    # activation refuses another UI port, as the listeners section says.
    assert "The C100X display adapter is the exception" in " ".join(listeners.split())
    activation = (ROOT / "native_agent/src/http_c100x_display_api.c").read_text()
    assert "config->ui_port != 8090" in activation
    assert "c100x_display_ui_port_unsupported" in activation
    defaults = []
    opened = []
    for path in sources:
        text = path.read_text(encoding="utf-8")
        defaults += [(path.name, line) for line in text.splitlines() if "127.0.0.1" in line]
        opened += re.findall(r"\.open\([^,]+,\s*(\S+)", text)
    opened += re.findall(r'\.open\(\\"[A-Z]+\\",\s*(\S+)', script)
    assert sorted(defaults) == [("c300x_ha.js", 'var BASE_URL = "http://127.0.0.1:8090"'),
                                ("c300x_memos.js", 'var BASE_URL = "http://127.0.0.1:8090"')]
    assert len(opened) >= 10
    assert not [first for first in opened if first.startswith(('"', '\\"'))]


def test_the_api_lists_every_error_the_picture_route_answers_with():
    picture = _c_functions((ROOT / "native_agent/src/picture_control.c").read_text())
    source = (ROOT / "native_agent/src/ringer_control.c").read_text()
    ringer = _c_functions(source)
    assert not picture.keys() & ringer.keys()
    # picture_request answers itself or hands the client to the GUI path in
    # ringer_control.c. That path keeps it as control->client_fd and answers
    # it wherever a function there passes that socket on.
    blank = _c_blank(source)
    assert len(re.findall(r"\bclient_fd\b", blank)) == len(re.findall(r"\bcontrol->client_fd\b", blank))
    roots = [("picture_request", "fd")] + [(name, "control->client_fd") for name in ringer]
    replies, helpers = _client_answers(picture | ringer, roots, ignore={
        "apply": "c300x_ringer_control_next sets it only for a ringer ack (completed=), never for a picture command",
    })
    assert not helpers
    ringer_only = {
        "ringer_gui_busy": "gui_request answers it to a ringer command; a picture command gets picture_gui_busy",
        "ringer_not_applied": "the ringer branch of c300x_ringer_control_expire",
        "ringer_gui_timeout": "the ringer branch of c300x_ringer_control_expire",
        "ringer_gui_not_applied": "the completed= branch of c300x_ringer_control_next, which answers "
                                  "the ack of a picture command as stale before",
    }
    assert set(ringer_only) <= {code for _, code in replies}
    replies = {(status, code) for status, code in replies if code not in ringer_only}
    assert {(409, "picture_gui_busy"), (504, "picture_gui_timeout"), (503, "ringer_gui_unavailable")} <= replies
    # handle_client checks every request before any route runs. A picture body
    # that is not a JSON object gets its invalid_json, never invalid_picture_control.
    http = _c_functions((ROOT / "native_agent/src/http.c").read_text())
    client = http["handle_client"]
    checks = client[client.index("if (!parse_request("):client.index("if (kind == LISTENER_API)")]
    assert client.index("if (kind == LISTENER_API)") < client.index("handle_api_request(")
    http["request_checks"] = "static void request_checks(int client_fd)\n{\n" + checks + "}"
    generic, _ = _client_answers(http, [("request_checks", "client_fd")])
    route_unknown = {"bad_request": "the request line or headers do not parse, so no route is known yet"}
    assert set(route_unknown) <= {code for _, code in generic}
    replies |= {(status, code) for status, code in generic if code not in route_unknown}
    assert (400, "invalid_json") in replies
    assert replies == _api_error_rows("### `GET`, `POST /api/v1/video/picture`")
    section = (ROOT / "native_agent/API.md").read_text().split("### `GET`, `POST /api/v1/video/picture`", 1)[1]
    unavailable = section.split("| `picture_controls_unavailable` |", 1)[1].split("\n", 1)[0]
    # picture_reply answers it when the GUI sends malformed values.
    assert "the GUI answered with missing or out-of-range values" in unavailable
    # The tvp5150 driver answers contrast from its cache and ignores I2C write
    # errors, but the write ioctl, the other re-reads and the deadline still
    # make picture_source_execute refuse and roll back a contrast write.
    text = " ".join(section.split("\nErrors:", 1)[0].split())
    assert "Once a TVP5150 contrast write ioctl succeeds, its read-back always matches" in text
    assert "a failed I2C contrast write cannot be detected" in text
    assert "Only brightness and saturation have a genuine read-back there." in text
    assert "A contrast write is still answered as not applied and rolled back when the write ioctl fails" in text
    assert "always confirmed" not in text


def test_the_api_names_the_unread_refusal_of_display_bridge_events():
    source = (ROOT / "native_agent/src/http.c").read_text()
    assert '\\"error\\":\\"invalid_unread\\"' in source
    # Only a body that carries unread is validated; any other body is accepted.
    event = _c_function((ROOT / "native_agent/src/memo_led.c").read_text(), "c300x_memo_led_event")
    presence = event.index('c300x_json_find_member(body, body + strlen(body), "unread", &value)) return 1;')
    assert presence < event.index("c300x_json_object_valid(body)")
    api = (ROOT / "native_agent/API.md").read_text()
    section = api.split("optional boolean `unread`", 1)[1].split("\n### ", 1)[0]
    refusal = " ".join(section.split("`400 invalid_unread`", 1)[1].split(";", 1)[0].split())
    condition = "when the body carries `unread` and "
    assert refusal.startswith(condition)
    cases = refusal.removeprefix(condition)
    for case in ("the topic is another one", "the value is not a boolean", "the body is not a valid JSON object"):
        assert case in cases
    assert "A body without `unread` is not checked for it." in " ".join(section.split())


def test_display_docs_name_the_home_page_button_layouts_as_the_form_does():
    strings = json.loads((ROOT / "custom_components/bticino_c300x/strings.json").read_text())
    label = strings["options"]["step"]["dashboard"]["data"]["dashboard_dynamic_homepage"]
    options = strings["selector"]["dashboard_dynamic_homepage"]["options"]
    display = section("classe-300x/3-display.md", "Enable the Display Pages")
    row = next(line for line in display.splitlines() if line.startswith(f"| **{label}** |"))
    assert f"**{options['stock']}** (default)" in row
    assert f"**{options['side_by_side']}**" in row
    assert "restarts the display once" in row
    reference = (DOCS / "reference.md").read_text(encoding="utf-8")
    row = next(line for line in reference.splitlines() if line.startswith("| Display > Display and Display patch |"))
    assert label in row
    assert "Changing the home page buttons applies it again and restarts the display once" in row


def test_the_display_docs_name_the_notice_for_an_unknown_display():
    strings = json.loads((ROOT / "custom_components/bticino_c300x/strings.json").read_text())
    # The docs name the part after the station name.
    title = strings["issues"]["device_display_unsupported"]["title"].removeprefix("{entry_title}: ")
    qt5 = section("classe-300x/3-display.md", "Firmware 3.0.6")
    assert f"**{title}**" in qt5


def test_picture_control_docs_say_tvp5150_may_need_the_ring_call_path():
    guide = (DOCS / "classe-300x/2-use.md").read_text(encoding="utf-8")
    guide = guide.split("### Picture Controls\n", 1)[1].split("\n### ", 1)[0]
    firmware = section("classe-300x/1-setup.md", "Firmware 3.0.6")
    for text in (flat(guide), flat(firmware)):
        assert "checked offline only" in text
        assert "may only work during a Ring Call" in text


def test_announcement_docs_name_each_stations_own_sound_files():
    announcements = section("classe-300x/2-use.md", "Speaker and Announcements").replace("\n", " ")
    assert "same sound parts" not in announcements
    assert "each station's own sound files" in announcements


def test_the_qt5_marker_is_named_as_the_trap_for_the_c100x_merge():
    audit = (DOCS / "dev/firmware-3.0.6-display.md").read_text(encoding="utf-8")
    trap = audit.split("## Known Trap: One Marker For Camera And Display\n", 1)[1].split("\n## ", 1)[0]
    for name in ("libQt5Core.so.5", "camera_quality.c", "qml_patch.sh", "C100X"):
        assert name in trap


def changelog_2_10_0() -> str:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    return changelog.split("## v2.10.0 - ", 1)[1].split("\n## ", 1)[0]


def test_the_3_0_6_texts_say_what_ran_on_a_station():
    """Dave ran the overlay on a 3.0.6 station (PR #126); the rest is offline only."""

    texts = {
        "CHANGELOG v2.10.0": changelog_2_10_0(),
        "v2.10.0.md": (ROOT / ".github/release-notes/v2.10.0.md").read_text(encoding="utf-8"),
        "README.md": (ROOT / "README.md").read_text(encoding="utf-8"),
        "SUPPORT.md": (ROOT / "SUPPORT.md").read_text(encoding="utf-8"),
        "3-display.md": (DOCS / "classe-300x/3-display.md").read_text(encoding="utf-8"),
        "1-setup.md": (DOCS / "classe-300x/1-setup.md").read_text(encoding="utf-8"),
    }
    for name, text in texts.items():
        flat = " ".join(text.split())
        assert "not yet tested on a device" not in flat, name
        assert "offline only" in flat, name


def test_the_way_out_of_a_restart_loop_removes_the_overlay_before_the_setting():
    """Turning the pages off while the overlay is left writes the resource file back
    (tests/test_qml_patch_qt5_overlay.py); restore-all gives the display back as shipped."""

    agent = "/home/bticino/cfg/extra/c300x-native-agent"
    for name, path in (("4-troubleshooting.md", DOCS / "classe-300x/4-troubleshooting.md"),
                       ("v2.10.0.md", ROOT / ".github/release-notes/v2.10.0.md")):
        text = path.read_text(encoding="utf-8")
        way_out = " ".join(text.split("keeps restarting", 1)[1].split("\n## ", 1)[0].split())
        rename = way_out.index(f"`mv {agent}/display-qt5.rcc {agent}/display-qt5.rcc.hang`")
        removal = way_out.index(f"`{agent}/qml_patch.sh restore-all`")
        pages_off = way_out.index("turn off **Home Assistant pages on the display**")
        assert rename < removal < pages_off, name
        for control in ("core hook Repair", "**Display patch** switch", "agent update"):
            assert control in way_out[pages_off:], (name, control)


def test_the_quarantine_texts_name_the_controls_that_retry_the_pages():
    """A quarantined overlay is retried by the switch, the core Repair or an update;
    the Display setting sync never retries it (display_patch_sync._differs)."""

    texts = {
        "3-display.md": (DOCS / "classe-300x/3-display.md").read_text(encoding="utf-8"),
        "v2.10.0.md": (ROOT / ".github/release-notes/v2.10.0.md").read_text(encoding="utf-8"),
        "CHANGELOG v2.10.0": changelog_2_10_0(),
    }
    for name, text in texts.items():
        flat = " ".join(text.split())
        assert "pplying the Display patch" not in flat, name
        assert "the **Display patch** switch on" in flat, name
        assert "saving the display settings does not" in flat, name


def test_the_outdoor_units_and_calls_texts_say_what_the_agent_does():
    # GET /outdoor-units loads the units again on every request; the count of
    # ignored caller frames is part of GET /calls, not of the diagnostics.
    routes = (ROOT / "native_agent/src/http_calls.c").read_text()
    get_units = routes.split('"/api/v1/outdoor-units") == 0 && get', 1)[1].split("return 1;", 1)[0]
    assert "load_units(hub);" in get_units and "loaded" not in get_units
    assert '\\"caller_frames_ignored\\"' in (ROOT / "native_agent/src/call_table.c").read_text()
    api = " ".join((ROOT / "native_agent/API.md").read_text().split())
    contract = " ".join((ROOT / "docs/dev/multi-outdoor-units.md").read_text().split())
    assert "when it changed" not in api
    assert "| `GET` | `/api/v1/outdoor-units` | API | None (reads the station's archive on every request). |" in api
    assert "`caller_frames_ignored` in diagnostics" not in contract
    assert "`caller_frames_ignored` in `GET /api/v1/calls`" in contract
    # Another unit's on-demand video names its full where (20#2), not the
    # plain address of its lock; no station has shown that yet.
    assert "index != hub->units.default_index ? where : scoped ? standard : NULL" in routes
    assert "`a=DEVADDR:20`" not in contract and "address used for unlock and video" not in contract
    assert "(`a=DEVADDR:20#2`, see Video); whether the station shows that unit for it is not verified" in contract


def test_the_end_frame_of_an_unanswered_bus_ring_is_no_media_close_in_the_texts():
    # A bus end frame becomes doorbell.media.closed only while a media close is
    # owed; an unanswered ring without the agent's ring leg owes none (ring
    # replay case unanswered_bus_ring_end_frame) and ends on the station's idle
    # or the ringing timeout.
    http = (ROOT / "native_agent/src/http.c").read_text()
    assert "&& !c300x_video_consume_media_closed_event(runtime->video)" in http
    table = (ROOT / "native_agent/src/call_table.h").read_text()
    assert "#define C300X_CALL_SETTLE_MS 1500" in table and "#define C300X_CALL_RINGING_TIMEOUT_MS 90000" in table
    replay = (ROOT / "native_agent/test/ring_replay_test.c").read_text()
    assert "static void unanswered_bus_ring_end_frame(void)" in replay
    api = " ".join((ROOT / "native_agent/API.md").read_text().split())
    contract = " ".join((ROOT / "docs/dev/multi-outdoor-units.md").read_text().split())
    for text in (api, contract):
        assert ("The end frame of a ring that nobody answered and that the agent has no ring leg of "
                "(only the bus rang) ends nothing: that call ends on the station's idle (1.5 s after "
                "`*#8**35*0`) or after 90 s without a change") in text


def test_a_devaddr_without_a_unit_address_is_the_agents_refusal_in_the_texts():
    # bt_answering_machine reads the number after the leading 2 with strtol: an
    # empty one is 0 and passes its check below 96. The agent refuses it.
    unit = (ROOT / "native_agent/src/media_unit.c").read_text()
    assert "devaddr[1] < '0' || devaddr[1] > '9'" in unit
    api = " ".join((ROOT / "native_agent/API.md").read_text().split())
    contract = " ".join((ROOT / "docs/dev/multi-outdoor-units.md").read_text().split())
    assert "not `2` or `296`" not in api
    assert "the station does not view (not `2…`, no unit address after the `2`" not in contract
    assert "it reads an empty number as 0. The agent refuses a DEVADDR without a unit address" in api
    assert "The agent refuses a DEVADDR without a unit address after the `2` (`2`, `2#1`)" in contract
    assert "or that the agent refuses (no unit address after the `2`)" in contract


def _heading_anchors(path: Path) -> set[str]:
    """The GitHub anchors of the headings of the Markdown file ``path``."""

    text = re.sub(r"(?ms)^```.*?^```", "", path.read_text(encoding="utf-8"))
    return {re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
            for heading in re.findall(r"(?m)^#{1,6} (.+)$", text)}


def test_the_card_documentation_link_opens_an_existing_section_of_its_model():
    """The card picker links the docs of the model; the README anchor it used to name is gone."""

    repository = "https://github.com/memphi2/ha-bticino-c300x"
    source = (ROOT / "custom_components/bticino_c300x/frontend/c300x-entity-resolver.js").read_text()
    urls = dict(re.findall(r'export const (C[13]00X)_DOCUMENTATION_URL = "([^"]+)"', source))
    assert urls.keys() == {"C300X", "C100X"}
    for model, url in urls.items():
        assert url.startswith(repository), model
        page, _, anchor = url.removeprefix(repository).partition("#")
        page = page.removeprefix("/blob/main/") or "README.md"
        assert page.startswith(f"docs/classe-{model[1:].lower()}/"), (model, page)
        assert (ROOT / page).is_file(), (model, page)
        assert anchor in _heading_anchors(ROOT / page), (model, url)


GUIDE_STEPS = ("1-setup.md", "2-use.md", "3-display.md", "4-troubleshooting.md",
               "5-update-and-removal.md")


@pytest.mark.parametrize("model", ["classe-300x", "classe-100x"])
@pytest.mark.parametrize("step", range(1, len(GUIDE_STEPS) + 1))
def test_every_guide_page_says_its_step_and_ends_with_the_next_one(model, step):
    """A reader of page 1 must see that the guide goes on, and where."""

    text = (DOCS / model / GUIDE_STEPS[step - 1]).read_text(encoding="utf-8")
    top = text.split("\n## ", 1)[0]
    assert f"**Step {step} of {len(GUIDE_STEPS)}:**" in top
    for other, name in enumerate(GUIDE_STEPS, 1):
        if other != step:
            assert f"]({name})" in top, name
    last = text.rstrip().rsplit("\n", 1)[1]
    if step < len(GUIDE_STEPS):
        assert re.fullmatch(rf"\*\*Next: \[{step + 1}\. [^]]+\]\({GUIDE_STEPS[step]}\)\*\*", last), last
    else:
        assert last == "**Back to the [overview](../../README.md#start-here)**"
    assert "start-here" in _heading_anchors(ROOT / "README.md")


def test_the_readme_lists_the_five_steps_of_each_model():
    start = (ROOT / "README.md").read_text(encoding="utf-8").split("## Start Here\n", 1)[1]
    start = start.split("\n## ", 1)[0]
    assert "five steps per model" in start
    for model in ("classe-300x", "classe-100x"):
        for name in GUIDE_STEPS:
            assert f"](docs/{model}/{name})" in start, (model, name)


def test_readme_offers_the_same_install_button_as_both_setup_guides():
    readme = (ROOT / "README.md").read_text()
    for page in SETUP_PAGES:
        setup = (DOCS / page).read_text()
        button = next(line for line in setup.splitlines() if "marketplace_repository.svg" in line)
        assert button in readme


USER_PAGES = ("README.md", "docs/reference.md", *(f"docs/{model}/{name}"
              for model in ("classe-300x", "classe-100x") for name in GUIDE_STEPS))


def test_the_private_c100x_backup_is_tester_material_not_a_setup_step():
    """The shell backup made readers of the setup page stop; testers find it in the device test."""

    device_test = section("dev/c100x-device-test.md", "Make a Private Backup")
    for fact in ("never attach them to GitHub", "presence.txt", "pretest.tar.partial",
                 "iptables-before.txt", "Do not install after a tar warning",
                 "home/bticino/bin/bt_answering_machine"):
        assert fact in device_test, fact
    assert "make-a-private-backup" in _heading_anchors(DOCS / "dev/c100x-device-test.md")
    for page in USER_PAGES:
        text = (ROOT / page).read_text(encoding="utf-8")
        assert "```sh" not in text, page
        assert "1-setup.md#make-a-private-backup" not in text, page
        assert "pretest.tar" not in text, page
    setup = (DOCS / "classe-100x/1-setup.md").read_text(encoding="utf-8")
    assert "](../dev/c100x-device-test.md#make-a-private-backup)" in setup


def test_leaving_a_beta_for_an_older_line_points_to_the_way_back():
    """3.0.x cannot load a 3.1 entry: leaving a 3.1 beta for it is not a plain reinstall."""

    page = DOCS / "classe-300x/5-update-and-removal.md"
    beta = page.read_text(encoding="utf-8").split("### Beta Versions\n", 1)[1].split("\n### ", 1)[0]
    flat = " ".join(beta.split())
    assert "To leave the beta, pick the stable release" not in flat
    assert "same line" in flat
    assert "(#going-back-from-31-to-30x)" in flat
    assert "going-back-from-31-to-30x" in _heading_anchors(page)


def test_the_blueprint_docs_name_the_devices_the_blueprints_take():
    """The strict phrase decision opens a station's or one unit's door; Door events are the units'."""

    blueprint = (ROOT / "blueprints/automation/bticino_c300x/strict_phrase_decision.yaml").read_text(encoding="utf-8")
    door = blueprint.split("\n    door:\n", 1)[1].split("\n    expected_phrase:", 1)[0]
    assert "outdoor unit" in door and "integration: bticino_c300x" in door
    assert "class C300XUnitDoorEventEntity(" in (ROOT / "custom_components/bticino_c300x/event.py").read_text()
    use = " ".join((DOCS / "classe-300x/2-use.md").read_text(encoding="utf-8").split())
    decision = use.split("The strict phrase decision", 1)[1].split(".", 1)[0]
    assert "outdoor unit" in decision
    assert "**Door** event of the station" not in use
    assert "**Door** event of one of the station's outdoor units" in use


def test_the_events_example_uses_the_entity_id_home_assistant_generates():
    # A unit device "Front gate" and its ring event, as Home Assistant names it.
    from homeassistant.util import slugify

    strings = json.loads((ROOT / "custom_components/bticino_c300x/strings.json").read_text(encoding="utf-8"))
    entity_id = f"event.{slugify('Front gate ' + strings['entity']['event']['doorbell_event']['name'])}"
    events = section("reference.md", "Events")
    ids = re.findall(r"entity_id: (event\.\S+)", events)
    assert ids and set(ids) == {entity_id}


@pytest.mark.parametrize("page", ["classe-300x/4-troubleshooting.md", "classe-100x/4-troubleshooting.md"])
def test_a_failed_video_start_is_read_from_a_fresh_diagnostics_download(page: str) -> None:
    """No entity shows the step a start failed at; the diagnostics download
    reads the agent's video status at that moment (diagnostics.py)."""

    steps = " ".join(section(page, "Stream Shows No Picture").split())
    assert "**Download diagnostics**" in steps
    assert "right after the failed attempt" in steps
    for key in ("`video_bridge`", "`last_error`", "`last_error_at`"):
        assert key in steps, key
    assert "last_media_error" not in steps
    diagnostics = (ROOT / "custom_components/bticino_c300x/diagnostics.py").read_text(encoding="utf-8")
    assert '"video_bridge": video_bridge' in diagnostics
    assert 'result["last_error"], result["last_error_at"] = media_error(bridge)' in diagnostics


@pytest.mark.parametrize(("model", "name"), [("classe-300x", "C300X"), ("classe-100x", "C100X")])
def test_each_troubleshooting_page_explains_the_untrusted_certificate_issue(model, name):
    """callback_certificate_untrusted is raised for every model (repair_issues.py)."""

    text = " ".join((DOCS / model / "4-troubleshooting.md").read_text(encoding="utf-8").split())
    assert "**Station does not trust Home Assistant's certificate**" in text
    assert "local `http://` address" in text
    assert "public certificate authority" in text
    # The agent forgets its last delivery when it restarts.
    assert "After a restart of the agent on the station, this message and the" in text
    assert "disappear until the next failed delivery shows them again" in text


@pytest.mark.parametrize(("model", "name"), [("classe-300x", "C300X"), ("classe-100x", "C100X")])
def test_each_troubleshooting_page_explains_the_missing_https_address_issue(model, name):
    """callback_address_unavailable is raised for every model (repair_issues.py)."""

    text = " ".join((DOCS / model / "4-troubleshooting.md").read_text(encoding="utf-8").split())
    assert "**Station has no local https address for Home Assistant**" in text
    assert "internal URL" in text
    # An internal URL on the external host is never derived; a manual entry is.
    assert "same host name as the external URL" in text
    assert f"by hand as **Address of Home Assistant for the {name}**" in text
    assert "used exactly as entered" in text


def test_the_address_issue_names_the_manual_way_for_an_internal_url_on_the_external_host():
    """callback_url treats an internal URL on the external host as no URL (DuckDNS, split DNS)."""

    paths = [ROOT / "custom_components/bticino_c300x/strings.json"] + sorted(
        (ROOT / "custom_components/bticino_c300x/translations").glob("*.json")
    )
    for path in paths:
        text = json.loads(path.read_text(encoding="utf-8"))["issues"][
            "callback_address_unavailable"
        ]["description"]
        assert "DuckDNS" in text, path.name


@pytest.mark.parametrize(("model", "name"), [("classe-300x", "C300X"), ("classe-100x", "C100X")])
def test_each_troubleshooting_page_explains_the_unreachable_https_issue(model, name):
    """callback_https_unreachable is raised for every model (repair_issues.py)."""

    text = " ".join((DOCS / model / "4-troubleshooting.md").read_text(encoding="utf-8").split())
    assert "**Station cannot reach Home Assistant over https**" in text
    assert "may look names up in public DNS only" in text
    assert "NAT loopback" in text


@pytest.mark.parametrize(
    ("model", "scope"),
    [
        ("classe-300x", "the other firmwares are not checked"),
        ("classe-100x", "the C100X is not checked"),
    ],
)
def test_the_public_dns_limit_names_where_it_was_proven(model, scope):
    """Only the C300X 1.7.19 resolver was read; the pages must not claim more."""

    text = " ".join((DOCS / model / "4-troubleshooting.md").read_text(encoding="utf-8").split())
    # The fixed DNS servers belong to the 1.7.19 proof, not to the unchecked firmware.
    assert "may look names up in public DNS only. This is proven on the C300X" in text
    assert (
        "proven on the C300X with firmware 1.7.19, whose DNS servers are fixed, "
        f"with no local DNS and no `.local` names; {scope}." in text
    )
    assert "there its DNS servers" not in text
    assert "looks names up in public DNS only" not in text


def test_the_callback_issue_texts_name_where_the_public_dns_limit_was_proven():
    paths = [ROOT / "custom_components/bticino_c300x/strings.json"] + sorted(
        (ROOT / "custom_components/bticino_c300x/translations").glob("*.json")
    )
    for path in paths:
        issues = json.loads(path.read_text(encoding="utf-8"))["issues"]
        for key in ("callback_address_unavailable", "callback_https_unreachable"):
            text = issues[key]["description"]
            assert "C300X" in text and "1.7.19" in text, (path.name, key)


def test_the_agent_page_names_the_libcurl_versions_read_from_the_firmware_images():
    """https_client.c maps 51 for libcurl before 7.62; the page names the shipped versions."""

    text = " ".join((DOCS / "dev" / "native-agent.md").read_text(encoding="utf-8").split())
    assert "libcurl 7.58.0 on C300X 1.7.19 and 2.0.2, 7.69.1 on C300X 3.0.6 and 7.61.0 on C100X 1.5.8" in text


def test_the_callback_field_help_excludes_an_https_internal_url_with_an_ip_address():
    """callback_url never derives an https internal URL with an IP host; the help must not promise it."""

    paths = [ROOT / "custom_components/bticino_c300x/strings.json"] + sorted(
        (ROOT / "custom_components/bticino_c300x/translations").glob("*.json")
    )
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        for step in (
            data["config"]["step"]["user"],
            data["config"]["step"]["reconfigure"],
            data["options"]["step"]["connection"],
        ):
            assert "IP" in step["data_description"]["callback_base_url"], path.name
    for page, phrase in (
        ("4-troubleshooting.md", "`https://` and names a host, not an IP address"),
        ("1-setup.md", "`https://` with a host name (an `https://` address with an IP address is not used)"),
    ):
        text = " ".join((DOCS / "classe-300x" / page).read_text(encoding="utf-8").split())
        assert phrase in text, page


def test_the_address_issue_says_when_it_disappears():
    """The address is checked again at the 300 s renewal or when the entry reloads."""

    phrases = {
        "strings.json": "at the next check within a few minutes, or at once after reloading the integration",
        "en.json": "at the next check within a few minutes, or at once after reloading the integration",
        "de.json": "bei der nächsten Prüfung innerhalb weniger Minuten oder sofort nach dem Neuladen der Integration",
        "es.json": "en la siguiente comprobación, en pocos minutos, o de inmediato al recargar la integración",
        "fr.json": "à la prochaine vérification, en quelques minutes, ou aussitôt après le rechargement de l'intégration",
        "it.json": "al controllo successivo, entro pochi minuti, o subito dopo aver ricaricato l'integrazione",
    }
    paths = [ROOT / "custom_components/bticino_c300x/strings.json"] + sorted(
        (ROOT / "custom_components/bticino_c300x/translations").glob("*.json")
    )
    assert {path.name for path in paths} == set(phrases)
    for path in paths:
        text = json.loads(path.read_text(encoding="utf-8"))["issues"][
            "callback_address_unavailable"
        ]["description"]
        assert phrases[path.name] in text, path.name
    for model in ("classe-300x", "classe-100x"):
        text = " ".join((DOCS / model / "4-troubleshooting.md").read_text(encoding="utf-8").split())
        assert (
            "Once a usable address exists, the message disappears at the next check, "
            "within about five minutes, or at once after reloading the integration."
        ) in text, model


def test_video_resolution_notes_say_which_old_values_remain():
    """Live view reads the key the Camera resolution select wrote; the SIP switches are gone."""

    text = flat(section("dev/behaviour-details.md", "Stream Settings"))
    config = (ROOT / "native_agent/src/config.c").read_text(encoding="utf-8")
    assert 'BOOL("video.av.highResolution", video_av_high_resolution, 1)' in config
    assert "sipHighModes" not in config
    assert "**Live view** (`video.av.highResolution`)" in text
    assert "The former Camera resolution select wrote the same key, so **Live view** keeps its value." in text
    assert "(`video.av.sipHighModes`) are gone and their values are dropped." in text
    assert "not carried over" not in text


# The names a text gives a setting or capability, bold or as code.
FIELDS = (
    "**Live view**", "**Doorbell calls**", "**Video resolution**", "**Camera quality (High)**",
    "**Camera quality (Low)**", "`maintenance.video_resolution_live`", "`maintenance.video_resolution_ring`",
)


def _firmwares(listed: str) -> set[str]:
    """The identities of OFFERS that the firmware list in ``listed`` covers.

    A clarifier such as "(not 1.7.17)", "not on 1.7.17 or 2.0.1" or "except
    `1.7.17` and `2.0.1`" is read as a list of its own and taken away.
    """

    version = r"`?\d+\.\d+\.(?:x|\d+)`?"
    clarifier = rf"\b(?:not|except|but not)\s+(?:on\s+)?{version}(?:\s*(?:,|and|or)\s*{version})*"
    excluded = " ".join(re.findall(clarifier, listed))
    return _covered(re.sub(clarifier, "", listed)) - _covered(excluded)


def _covered(listed: str) -> set[str]:
    patterns = re.findall(r"\d+\.\d+\.(?:x|\d+)", listed)
    return {
        name for name, offer in OFFERS.items() if any(
            offer.firmware.startswith(pattern[:-1]) if pattern.endswith("x") else offer.firmware == pattern
            for pattern in patterns
        )
    }


def _scope(text: str, field: str) -> set[str]:
    """Where ``text`` says ``field`` is offered: the firmware lists next to its name.

    Per sentence or clause that names the field: the list after the name up to
    the next field name, else the one before it, else the clause's own. The
    wording around the list does not matter.
    """

    scope: set[str] = set()
    names = "(" + "|".join(map(re.escape, FIELDS)) + ")"
    for clause in re.split(r"(?<=[.;])\s", text):
        parts = re.split(names, clause)
        for index in range(1, len(parts), 2):
            if parts[index] == field:
                scope |= _firmwares(parts[index + 1]) or _firmwares(parts[index - 1]) or _firmwares(clause)
    return scope


def _offered(field: str) -> set[str]:
    return {name for name, offer in OFFERS.items() if getattr(offer, field)}


def _row(text: str, start: str) -> str:
    rows = [line for line in text.splitlines() if line.startswith(start)]
    assert len(rows) == 1, start
    return rows[0]


def _camera_quality_section() -> str:
    """The prose of the use page's Camera Quality section, up to its first table."""

    use = (DOCS / "classe-300x/2-use.md").read_text(encoding="utf-8")
    return flat(use.split("### Camera Quality\n", 1)[1].split("\n|", 1)[0])


def test_the_device_camera_field_says_what_the_agent_decides_it_from():
    """``high_res`` exactly where the camera resolution can be switched (Live view)."""

    assert _offered("camera_switchable") == _offered("live_view")
    api = " ".join((ROOT / "native_agent/API.md").read_text(encoding="utf-8").split())
    assert "- `device.camera`: `high_res` when the camera resolution can be switched, `fixed` otherwise" in api


def test_the_video_resolution_firmware_scope_is_the_agents():
    """The firmware lists of the texts are those the agent's dispatcher offers each field on."""

    # Every field is C300X only: the texts name only C300X firmwares.
    assert all(offer.model == "C300X" for offer in OFFERS.values() if offer.live_view or offer.doorbell_calls)
    live, ring = _offered("live_view"), _offered("doorbell_calls")
    use = _camera_quality_section()
    assert (_scope(use, "**Video resolution**"), _scope(use, "**Live view**")) == (live, live)
    assert _scope(use, "**Doorbell calls**") == ring
    # Without Doorbell calls a ring call keeps the dialog's Low video.
    guide = flat((DOCS / "classe-300x/2-use.md").read_text(encoding="utf-8"))
    assert (
        "| The live picture of a ring call and its visitor image | **Doorbell calls**; Low where **Doorbell calls** "
        "is not offered |"
    ) in guide
    # An outdoor unit's Camera follows Live view where doorbell calls can be High.
    assert "| An outdoor unit's **Camera** | **Live view** on 1.7.19 and 2.0.2; Low on other versions |" in guide
    reference = (DOCS / "reference.md").read_text(encoding="utf-8")
    feature = _row(reference, "| Video resolution, 960x576 |")
    assert (_scope(feature, "**Live view**"), _scope(feature, "**Doorbell calls**")) == (live, ring)
    options = _row(reference, "| Video and audio > Video resolution ")
    assert _firmwares(_match(r"^\| Video and audio > Video resolution \(([^)]*)\) \|", options)[1]) == live
    assert _scope(options, "**Doorbell calls**") == ring
    api = flat((ROOT / "native_agent/API.md").read_text(encoding="utf-8"))
    assert _scope(api, "`maintenance.video_resolution_ring`") == ring
    notes = flat(section("dev/behaviour-details.md", "Stream Settings"))
    assert _scope(notes, "**Doorbell calls**") == ring


def _match(pattern: str, text: str) -> re.Match[str]:
    match = re.search(pattern, text)
    assert match, pattern
    return match


def test_the_camera_quality_rows_name_the_firmwares_that_offer_them():
    """The rows name the firmwares whose options menu shows each form."""

    def menu(offer: Offer) -> list[str]:
        entry = _entry()
        entry.data[CONF_VIDEO_ENABLED] = True
        maintenance = {
            "supported": True, "camera_quality": True, "camera_quality_low": offer.camera_quality_low,
            "video_resolution_live": offer.live_view, "video_resolution_ring": offer.doorbell_calls,
        }
        entry.runtime_data = SimpleNamespace(api=None, capabilities={"maintenance": maintenance})
        return asyncio.run(_options_flow(entry).async_step_video_audio())["menu_options"]

    menus = {name: menu(offer) for name, offer in OFFERS.items()}
    high = {name for name, options in menus.items() if "camera_quality_high" in options}
    low = {name for name, options in menus.items() if "camera_quality_low" in options}
    assert low == _offered("camera_quality_low")
    assert all(OFFERS[name].model == "C300X" for name in high | low)
    reference = (DOCS / "reference.md").read_text(encoding="utf-8")
    for form, offered in (("High", high), ("Low", low)):
        row = _row(reference, f"| Video and audio > Camera quality ({form}) ")
        assert _firmwares(_match(r"^\| [^|]*?\(C300X ([^)]*)\) \|", row)[1]) == offered, form
    use = _camera_quality_section()
    assert _scope(use, "**Camera quality (High)**") == high
    assert _scope(use, "**Camera quality (Low)**") == low
    notes = flat(section("dev/behaviour-details.md", "Stream Settings"))
    assert _scope(notes, "**Camera quality (High)**") == high
    assert _scope(notes, "**Camera quality (Low)**") == low
    assert "dual-stream C300X" not in reference


def test_the_texts_give_no_stream_count_as_the_reason_for_doorbell_calls():
    """The agent offers Doorbell calls by firmware version and joins the one High stream during a ring."""

    texts = {
        name: " ".join((ROOT / name).read_text(encoding="utf-8").split())
        for name in ("docs/classe-300x/2-use.md", "docs/reference.md", "docs/dev/behaviour-details.md",
                     "native_agent/API.md", "native_agent/src/c300x_agent.h",
                     "custom_components/bticino_c300x/config_flow_video_resolution.py")
    }
    for name, text in texts.items():
        for claim in ("second High stream", "sends both streams on", "dual-stream"):
            assert claim not in text, (name, claim)


def test_every_failed_readiness_check_has_a_row_and_the_route_row_offers_no_fix():
    """The failed_checks table names every check media readiness can report.

    `active_route` has no fix in Repairs: its row reads the issue's text
    instead of sending the user to run one.
    """

    from custom_components.bticino_c300x.media_readiness import (
        MEDIA_READINESS_REQUIRED_SELF_TEST_CHECKS,
    )
    from custom_components.bticino_c300x.media_setup import ACTIVE_ROUTE_CHECK

    readiness = section("classe-300x/4-troubleshooting.md", "Media Readiness")
    table = readiness.split("The `failed_checks` attribute names what is missing:", 1)[1]
    rows = {
        name: line
        for line in table.splitlines() if line.startswith("| `")
        for name in re.findall(r"`([a-z_]+)`", line.split("|")[1])
    }
    for check in ("agent_reachable", *MEDIA_READINESS_REQUIRED_SELF_TEST_CHECKS, ACTIVE_ROUTE_CHECK, "callback_url"):
        assert check in rows, check
    route = rows[ACTIVE_ROUTE_CHECK]
    assert "Run " not in route and "run the fix" not in route
    assert "**Call routing was replaced by another tool**" in route
    assert "**Call routing cannot be read**" in route


@pytest.mark.parametrize("page", ["classe-300x/4-troubleshooting.md", "classe-100x/4-troubleshooting.md"])
def test_a_refused_call_routing_is_described_by_what_is_proven(page):
    """The agent does not read a route it does not own: no claim about where rings go."""

    text = flat((DOCS / page).read_text(encoding="utf-8"))
    assert "foreign_active_route" in text and "unsupported_active_route" in text
    assert "not routed" not in text
    assert text.count("can no longer manage the call routing or check that ring calls reach Home Assistant") == 2


def test_the_developer_pages_name_the_refusal_the_agent_reports():
    """A regular route.conf is foreign_active_route (device_user.c), not unsupported_active_route."""

    test = flat((DOCS / "dev/c100x-device-test.md").read_text(encoding="utf-8"))
    assert "regular file (another tool replaced the link, for example Companion) is refused with `foreign_active_route`" in test
    assert "or a route that cannot be read, with `unsupported_active_route`" in test
    details = flat((DOCS / "dev/behaviour-details.md").read_text(encoding="utf-8"))
    assert "a regular file, for example one BTicino Companion wrote (`foreign_active_route`)" in details
    # The field report's station has a regular route.conf.
    report = flat((DOCS / "dev/c100x-field-report.md").read_text(encoding="utf-8"))
    assert "The expected self-test result is `foreign_active_route`" in report


@pytest.mark.parametrize("document", [
    ".github/release-notes/v3.1.0.md", "CHANGELOG.md", "docs/classe-300x/2-use.md", "docs/reference.md",
])
def test_assist_is_documented_as_tested_on_1_7_19(document):
    """Microphone, tones, talk key and spoken answer ran on a 1.7.19 station (2026-12-02).

    On 3.0.6 the path is the station's own memo recording route, built and
    tested offline only; the release texts of 3.1.0 keep what they said then.
    """

    text = flat((ROOT / document).read_text(encoding="utf-8")).replace("`", "")
    assert "Assist is not yet confirmed" not in text
    assert "not yet confirmed on a station, and on 3.0.6" not in text
    assert "tested on 1.7.19" in text
    if document.startswith("docs/"):
        assert "has not run" not in text
        assert "3.0.6 built from the station's own route for recording a voice memo and not yet confirmed" in text or (
            "3.0.6 its microphone path is built from the station's own route for recording a voice memo and not yet"
            " confirmed on a station" in text
        )
    else:
        assert "3.0.6 its microphone path has not run at all" in text or (
            "on 3.0.6 the microphone path has not run at all" in text
        )


def test_the_release_texts_use_the_names_and_defaults_of_the_integration():
    """A stair light of one's own is a manual function; only the Wi-Fi link rate starts disabled."""

    migration = flat((DOCS / "migrate-to-3.1.md").read_text(encoding="utf-8"))
    assert "**Stair light** activation" not in migration
    assert "add a manual function of the type **Stair light**" in migration
    notes = flat((ROOT / ".github/release-notes/v3.1.0.md").read_text(encoding="utf-8"))
    assert "**Wi-Fi link rate** (the link rate is disabled by default)" in notes


def test_transcription_is_documented_with_its_data_flow_and_the_removed_wyoming_path() -> None:
    use = " ".join((ROOT / "docs/classe-300x/2-use.md").read_text(encoding="utf-8").split())
    reference = " ".join((ROOT / "docs/reference.md").read_text(encoding="utf-8").split())
    c100x = (ROOT / "docs/classe-100x/2-use.md").read_text(encoding="utf-8")
    privacy = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    unreleased = " ".join(changelog.split("## Unreleased", 1)[1].split("\n## ", 1)[0].split())

    assert "### Transcription" in (ROOT / "docs/classe-300x/2-use.md").read_text(encoding="utf-8")
    for text in ("**Speech-to-text entity** under **Configure > AI**", "Without an entity nothing is transcribed",
                 "PRIVACY.md#transcription", "`latest_message_transcript`", "`latest_message_transcribed_at`",
                 "transcribed once", "500 characters", "60 seconds"):
        assert text in use, text
    for text in ("Speech-to-text entity (empty: off)", "`transcript` and `transcribed_at`",
                 "`latest_message_transcript`", "`expected_phrase` (required)"):
        assert text in reference, text
    assert "2-use.md#transcription" in c100x and "no answering machine" in c100x
    assert "### Transcription" in privacy and "docs/classe-300x/2-use.md#transcription" in privacy
    for text in ("speech-to-text entity under **Configure > AI**", "Breaking changes:", "`run_ring_wyoming_analysis`",
                 "**BTicino Ring capture** blueprint", "`result_path`", "`expected_phrase` is now required"):
        assert text in unreleased, text
    # Nothing a user reads today still offers the Wyoming action or blueprint.
    for path in ("docs/classe-300x/2-use.md", "docs/classe-100x/2-use.md", "docs/reference.md",
                 "docs/dev/behaviour-details.md", "docs/migrate-to-3.1.md", "PRIVACY.md", "README.md"):
        assert "wyoming" not in (ROOT / path).read_text(encoding="utf-8").lower(), path

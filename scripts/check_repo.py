#!/usr/bin/env python3
"""Local repository validation for ha-bticino-c300x."""

from __future__ import annotations

import ast
import compileall
import hashlib
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml
from check_dependency_updates import check_dependency_updates
from check_reporting import report_failures
from release_version import previous_release_tag, validate_version

ROOT = Path(__file__).resolve().parents[1]
VERSION_CONFIG_PATH = ROOT / "project-versions.json"


def _load_version_config() -> dict[str, str]:
    data = json.loads(VERSION_CONFIG_PATH.read_text(encoding="utf-8"))
    required_keys = {
        "min_homeassistant",
        "current_homeassistant",
        "python",
        "c300x_firmware",
        "integration_version",
    }
    missing = sorted(required_keys.difference(data))
    if missing:
        raise RuntimeError(f"project-versions.json is missing keys: {', '.join(missing)}")
    return {key: str(data[key]) for key in required_keys}


VERSION_CONFIG = _load_version_config()
MIN_HOME_ASSISTANT_VERSION = VERSION_CONFIG["min_homeassistant"]
CURRENT_HOME_ASSISTANT_VERSION = VERSION_CONFIG["current_homeassistant"]
PYTHON_VERSION = VERSION_CONFIG["python"]
CURRENT_RELEASE_VERSION = VERSION_CONFIG["integration_version"]
REQUIRED_ASYNCSSH_VERSION = "2.24.1"
REQUIRED_SPDX_TOOLS_VERSION = "0.8.5"
NATIVE_AGENT_VERSION_PATH = "native_agent/VERSION"
NATIVE_AGENT_BUNDLE_INPUT_PATHS = (
    "native_agent/src",
    "native_agent/scripts",
    "native_agent/qt5",
    "native_agent/preload",
    NATIVE_AGENT_VERSION_PATH,
    "native_agent/Makefile",
    "native_agent/config.example.json",
    "device_qml",
    "custom_components/bticino_c300x/device_agent/init",
    "scripts/stage_device_agent_bundle.py",
    "scripts/device_file_strip.py",
    "scripts/c100x_bundle_builder.py",
    "scripts/c100x_qml_builder.py",
)
# Bundle inputs that never reach the agent binary. Their content is carried by
# the bundle hash (stage_device_agent_bundle.py feeds qml_patch_hash into it),
# and agent_update compares that hash, so a changed display file is delivered
# without a new agent version. Requiring a bump here would mean relabelling an
# unchanged binary with the new version, which release validation forbids.
NATIVE_AGENT_BUNDLE_CONTENT_ONLY_PATHS = ("device_qml", "scripts/device_file_strip.py")


def _version_minor_prefix(version: str) -> str:
    return version.rsplit(".", maxsplit=1)[0] + "."


def _version_minor_label(version: str) -> str:
    return version.rsplit(".", maxsplit=1)[0] + ".x"
CODE_SUFFIXES = {
    ".c",
    ".h",
    ".js",
    ".py",
    ".qml",
    ".sh",
}
JWT_PREFIX = "eyJ0" + "eXAiOiJKV1Qi"
PUBLIC_REPOSITORY_URL = "https://github.com/" + "mem" + "phi2/ha-bticino-c300x"
PUBLIC_REPOSITORY_URLS = (
    PUBLIC_REPOSITORY_URL,
    "https://github.com/" + "mem" + "phi2/ha-c300x-dashboard",
    "https://github.com/" + "mem" + "phi2/ha-bticino-c3x2",
    "https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url="
    + "https%3A%2F%2Fgithub.com%2Fmem" + "phi2%2Fha-c300x-dashboard",
    f"{PUBLIC_REPOSITORY_URL}/issues",
    "https://my.home-assistant.io/redirect/marketplace_repository/?owner="
    + "mem" + "phi2&repository=ha-bticino-c300x&category=integration",
)
PUBLIC_MAINTAINER = re.compile(r"(?<![\w@])@mem" + r"phi2(?![\w-])")

DENY_PATTERNS = {
    "bearer_token": re.compile(r"Authorization:\s*Bearer\s+", re.IGNORECASE),
    "home_assistant_token": re.compile(
        rf"{JWT_PREFIX}|\b" + "LL" + r"AT\b",
        re.IGNORECASE,
    ),
    "local_user_path": re.compile(
        r"/home/" + r"olli\b|/Users" + r"/[^/\s]+"
    ),
    "personal_owner": re.compile(r"\bmem" + r"phi2\b", re.IGNORECASE),
    # Public text tells what the project does, never how station programs were taken apart.
    "analysis_narrative": re.compile(
        r"disas" + r"sembl|decom" + r"pil|\bghid" + r"ra\b|\bobj" + r"dump\b|\bIDA " + r"Pro\b|reverse[ -]engin" + r"eer"
        + r"|\b[sl]tra" + r"ce[sd]?\b|\bbin" + r"walk\b|\bhex" + r"dump\b|\bgd" + r"b\b"
        + r"|\bstrings?[ -]sea" + r"rch|\bsearch(?:ed|ing)\b[^\n]{0,60}\bstri" + r"ngs\b",
        re.IGNORECASE,
    ),
    # The maintainer's lab repository and a home router's local domain.
    # The lab checkouts next to this repository and the home router's domain.
    # The two public projects may be named, but not read as a checkout next to this one.
    "lab_material": re.compile(
        r"\bbticino" + r"-lab\b|\bc300x-fw" + r"patch\b|\.\./bticino-c[13]00x-(?:usb" + r"-root|firmware" + r"-tools)\b"
        r"|\.fri" + r"tz\.box\b",
        re.IGNORECASE,
    ),
    "private_ipv4": re.compile(
        r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})\b"
    ),
    "password_assignment": re.compile(r"\b(password|passwd|pwd)\s*[:=]\s*['\"][^'\"]+['\"]", re.IGNORECASE),
}
# Names of the test stations, their doors and locks and the home router that
# must never appear as a whole word, also not in a commit that a later commit
# undoes. Only the lowercase SHA-256 of each word is kept, so this file does
# not name them. Tests and examples use made-up names instead.
DENIED_WORD_HASHES = frozenset({
    "cd67901f9cb4c50b57de9d9893043ef7a7c2852e8684b5a32f43f3cd847382cb",
    "dec659c45775cc982c9ae80683f8d235688391d1bc150b9f5afc08bcf5d8a64a",
    "a88f942bf5c4dee2f0baaad9a7c3ef34091e84077d99e41bdcef078289c2f3d5",
    "ffa7e158c8727f00251c8ac562714b6885c0c73962f7997b2c1faaec86d1ac43",
    "1cc4a289c17b2e28d9de6e993d96faee1aa29872e7bdc562c0a40e3f31c60516",
    "c40727c66d04b725818d4579040bcc69d5cfd9b430889a1af92f02e2cdb1bde2",
    "cc86863bd5011540e7349897d7840c8eca1c4f3665d2180eceec97ba6ae21cce",
})
# Hardware addresses: six hex pairs, or the twelve digits of a station id.
# A full stop after an address ends the sentence, not the address.
MAC_ADDRESS = re.compile(r"(?<![\w:.-])([0-9a-f]{2}([:-])(?:[0-9a-f]{2}\2){4}[0-9a-f]{2})(?![\w:-]|\.\w)", re.IGNORECASE)
STATION_ID_MAC = re.compile(r"\bc300x-([0-9a-f]{12})\b", re.IGNORECASE)
# Addresses that identify no device: the usb0 gadget address of every Classe
# 300X firmware, the documentation range and counting placeholders.
SHARED_HARDWARE_ADDRESSES = frozenset({"000350810210"})
PLACEHOLDER_HARDWARE_PREFIXES = ("00005e0053", "0011223344", "000000")
IPV4_ADDRESS = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
PLACEHOLDER_IPV4 = frozenset({"1.2.3.4"})
IMAGE_SUFFIXES = frozenset({".png", ".webp", ".jpg", ".jpeg"})
# A word is a run of letters: digits, underscores and punctuation split words.
WORD = re.compile(r"[^\W\d_]+")


def has_denied_word(text: str) -> bool:
    words = {word.lower() for word in WORD.findall(text)}
    return any(hashlib.sha256(word.encode("utf-8")).hexdigest() in DENIED_WORD_HASHES for word in words)


REQUIRED_PATHS = [
    "CHANGELOG.md",
    "LICENSE",
    "NOTICE",
    "PRIVACY.md",
    "SECURITY.md",
    "SUPPORT.md",
    ".github/dependabot.yml",
    ".github/codeql/codeql-config.yml",
    ".github/workflows/codeql.yml",
    "project-versions.json",
    "custom_components/bticino_c300x/manifest.json",
    "custom_components/bticino_c300x/brand/icon.png",
    "custom_components/bticino_c300x/quality_scale.yaml",
    "custom_components/bticino_c300x/config_flow.py",
    "custom_components/bticino_c300x/discovery.py",
    "custom_components/bticino_c300x/entry_types.py",
    "custom_components/bticino_c300x/webhook.py",
    "custom_components/bticino_c300x/diagnostics.py",
    "custom_components/bticino_c300x/repair_issues.py",
    "docs/compliance/audits/current-legal-provenance.md",
    "docs/compliance/quality-scale.md",
    "docs/legal.md",
    "docs/reference.md",
    "docs/classe-300x/1-setup.md",
    "docs/classe-300x/2-use.md",
    "docs/classe-300x/3-display.md",
    "docs/classe-300x/4-troubleshooting.md",
    "docs/classe-300x/5-update-and-removal.md",
    "docs/classe-100x/1-setup.md",
    "docs/classe-100x/2-use.md",
    "docs/classe-100x/3-display.md",
    "docs/classe-100x/4-troubleshooting.md",
    "docs/classe-100x/5-update-and-removal.md",
    "scripts/check_quality_scale.py",
    "scripts/check_dependency_updates.py",
    "scripts/check_coverage.py",
    "scripts/check_frontend_lts.py",
    "scripts/check_ha_deprecations.py",
    "scripts/check_legal_audit.py",
    "scripts/check_media_contracts.py",
    "scripts/check_release_tag.py",
    "scripts/release_version.py",
    "scripts/publish_release.py",
    "scripts/check_typing.py",
    "scripts/check_validate.py",
    "scripts/update_frontend_hashes.py",
    "scripts/check_media_contract.py",
    "scripts/write_release_assets.py",
    "scripts/smoke_ha.py",
    "requirements-dev.txt",
    "requirements-dev-min-ha.txt",
    "requirements/ha-min/requirements.txt",
    "requirements/ha-current/requirements.txt",
    "hacs.json",
    "native_agent/Makefile",
    "native_agent/VERSION",
    "native_agent/API.md",
    "native_agent/README.md",
    "native_agent/config.example.json",
    "native_agent/scripts/bootstrap_firewall.sh",
    "native_agent/scripts/qml_patch.sh",
    "native_agent/src/main.c",
    "native_agent/test/smoke.py",
    "device_qml/Alarm.qml",
    "device_qml/README.md",
    "device_qml/HomeAssistant.qml",
    "device_qml/C300XRenderer.qml",
    "device_qml/C300XEnergy.qml",
    "device_qml/C300XEnergyConsumers.qml",
    "device_qml/js/c300x_energy_consumers.js",
    "device_qml/C300XPageNavigation.qml",
    "device_qml/C300XAlerts.qml",
    "device_qml/js/c300x_alerts.js",
    "device_qml/js/c300x_ringer.js",
    "device_qml/C300XAgenda.qml",
    "device_qml/C300XLeaveHome.qml",
    "device_qml/C300XChecks.qml",
    "device_qml/C300XSituations.qml",
    "device_qml/C300XOptionalPages.qml",
    "device_qml/C300XDetailControl.qml",
    "device_qml/C300XEnergyReadout.qml",
    "device_qml/C300XEnergySums.qml",
    "device_qml/C300XSettings.qml",
    "device_qml/js/c300x_energy.js",
    "device_qml/js/c300x_maintenance.js",
    "device_qml/js/c300x_ha.js",
    "device_qml/js/c300x_i18n.js",
    "device_qml/js/c300x_memos.js",
    f".github/release-notes/v{CURRENT_RELEASE_VERSION}.md",
    ".github/workflows/release.yml",
    ".github/workflows/validate.yml",
]
FORBIDDEN_GENERATED_PATHS = [
    "device_qml/HomePage.qml",
    "device_qml/MainApp.qml",
    "device_qml/MemoPage.qml",
    "package.json",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "node_modules",
]
FORBIDDEN_REPO_DIRS = {
    "dist",
    "external",
    "extracted",
    "firmware",
    "node_modules",
    "original_firmware",
    "third_party",
    "vendor",
}
FORBIDDEN_PAYLOAD_SUFFIXES = {
    ".7z",
    ".a",
    ".apk",
    ".bin",
    ".deb",
    ".ext4",
    ".fwz",
    ".gz",
    ".img",
    ".ipk",
    ".o",
    ".rpm",
    ".so",
    ".tar",
    ".tgz",
    ".xz",
    ".zip",
}


# GitHub's noreply form, also for apps such as dependabot[bot].
NOREPLY_IDENTITY = re.compile(r"(?:\d+\+)?[\w.-]+(?:\[bot\])?@users\.noreply\.github\.com|noreply@github\.com")


def missing_base(base: str) -> str:
    return f"commit history not checked: {base} is missing; fetch it (a clone of a single branch lacks it)"


def check_commit_identities(base: str = "origin/main") -> list[str]:
    """Commits not yet on the main branch carry only GitHub noreply addresses."""

    run = subprocess.run(
        ["git", "-C", str(ROOT), "log", "--format=%h %ae %ce", f"{base}..HEAD"],
        capture_output=True, text=True, check=False,
    )
    if run.returncode != 0:
        return [missing_base(base)]
    failures = []
    for line in run.stdout.splitlines():
        commit, *addresses = line.split()
        if not all(NOREPLY_IDENTITY.fullmatch(address) for address in addresses):
            failures.append(f"commit {commit} carries an address that is not a GitHub noreply address")
    return failures


def check_commit_messages(base: str = "origin/main") -> list[str]:
    """Commits not yet on the main branch tell no analysis narrative and add no denied name.

    Every added line is checked, so a name removed again by a later commit is
    still found while it stays in the history.
    """

    run = subprocess.run(
        ["git", "-C", str(ROOT), "log", "-p", "-U0", "--no-color", "--no-ext-diff",
         "--format=%x1e%h%x00%B%x00", f"{base}..HEAD"],
        capture_output=True, text=True, errors="replace", check=False,
    )
    if run.returncode != 0:
        return [missing_base(base)]
    failures: list[str] = []
    for record in run.stdout.split("\x1e")[1:]:
        commit, message, diff = (record.split("\0", 2) + ["", ""])[:3]
        failures.extend(f"commit {commit} {finding}" for finding in message_findings(message))
        added = "\n".join(line[1:] for line in diff.splitlines()
                          if line.startswith("+") and not line.startswith("+++"))
        if has_denied_word(added):
            failures.append(f"commit {commit} adds a station, door or router name (denied_word)")
        failures.extend(f"commit {commit} adds lab material or a private path or address ({name})"
                        for name in HISTORY_RULES if DENY_PATTERNS[name].search(added))
    return failures


# Rules every added line in the history must keep, as the files do.
HISTORY_RULES = ("lab_material", "local_user_path", "private_ipv4")


def message_findings(message: str) -> list[str]:
    findings = []
    if DENY_PATTERNS["analysis_narrative"].search(message):
        findings.append("message tells how station programs were analysed (analysis_narrative)")
    if has_denied_word(message):
        findings.append("message names a station, door or router (denied_word)")
    return findings


def check_staged() -> list[str]:
    """Lines about to be committed add no denied name or forbidden pattern (pre-commit hook)."""

    run = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--cached", "-U0", "--no-color", "--no-ext-diff"],
        capture_output=True, text=True, errors="replace", check=True,
    )
    added = "\n".join(line[1:] for line in run.stdout.splitlines()
                      if line.startswith("+") and not line.startswith("+++"))
    return [f"staged change: possible secret/internal value ({name})" for name in broken_text_rules(added)]


def hook(argv: list[str]) -> int:
    """Entry point of scripts/hooks: --staged, or --message FILE."""

    if argv[:1] == ["--staged"]:
        failures = check_staged()
    else:
        text = Path(argv[1]).read_text(encoding="utf-8", errors="replace")
        # git commit -v appends the diff below a scissors line; it is not part of the message.
        text = text.split("# ------------------------ >8 ------------------------", 1)[0]
        message = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
        failures = [f"commit {finding}" for finding in message_findings(message)]
    for failure in failures:
        sys.stderr.write(f"{failure}\n")
    return 1 if failures else 0


def main() -> int:
    failures: list[str] = []
    failures.extend(check_required_paths())
    failures.extend(check_forbidden_generated_paths())
    failures.extend(check_forbidden_payloads())
    failures.extend(check_tracked_runtime_artifacts())
    failures.extend(check_json_files())
    failures.extend(check_native_agent_example_config())
    failures.extend(check_forbidden_text_patterns())
    failures.extend(check_image_metadata())
    failures.extend(check_commit_identities())
    failures.extend(check_commit_messages())
    failures.extend(check_legal_hygiene())
    failures.extend(check_current_audit_snapshot())
    failures.extend(check_release_metadata())
    failures.extend(check_native_agent_version_bump())
    failures.extend(check_build_locks())
    failures.extend(check_home_assistant_deprecations())
    failures.extend(check_config_entry_typing())
    failures.extend(check_smoke_ha_versions())
    failures.extend(check_installer_dependency_pins())
    failures.extend(check_dependency_updates(ROOT))
    failures.extend(check_hacs_metadata())
    failures.extend(check_frontend_lts())
    failures.extend(check_frontend_bundle_hash())
    failures.extend(check_media_contracts())
    failures.extend(check_github_automation())
    failures.extend(check_python_runtime())
    failures.extend(check_quality_scale())
    failures.extend(check_media_contract())
    failures.extend(check_python_compile())
    failures.extend(check_native_agent())
    return report_failures(failures, "Repository validation passed")


def check_required_paths() -> list[str]:
    return [f"missing required path: {path}" for path in REQUIRED_PATHS if not (ROOT / path).exists()]


def check_forbidden_generated_paths() -> list[str]:
    failures = [
        f"forbidden generated/runtime artifact present: {path}"
        for path in FORBIDDEN_GENERATED_PATHS
        if (ROOT / path).exists()
    ]
    for path in ROOT.rglob("*"):
        parts = path.relative_to(ROOT).parts
        if _is_tooling_path(parts):
            continue
        if path.is_dir() and path.name in FORBIDDEN_REPO_DIRS:
            failures.append(
                f"forbidden foreign/runtime directory present: {relative(path)}"
            )
    return failures


def check_forbidden_payloads() -> list[str]:
    failures: list[str] = []
    for path in ROOT.rglob("*"):
        if is_ignored(path):
            continue
        relative_parts = path.relative_to(ROOT).parts
        if path.is_dir() and path.name in FORBIDDEN_REPO_DIRS:
            failures.append(f"forbidden foreign/runtime directory present: {relative(path)}")
            continue
        if path.is_file() and path.suffix.lower() in FORBIDDEN_PAYLOAD_SUFFIXES:
            failures.append(f"forbidden binary/firmware payload present: {relative(path)}")
        if (
            path.is_file()
            and len(relative_parts) > 1
            and any(part in FORBIDDEN_REPO_DIRS for part in relative_parts[:-1])
        ):
            failures.append(f"file inside forbidden foreign/runtime directory: {relative(path)}")
    return failures


def check_tracked_runtime_artifacts() -> list[str]:
    """Reject generated/runtime artifacts even if a future git add forces them in."""

    result = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        return ["unable to inspect tracked files for runtime artifacts"]
    failures: list[str] = []
    for line in result.stdout.splitlines():
        path = Path(line)
        parts = path.parts
        suffix = path.suffix.lower()
        if parts[:2] == ("native_agent", "build"):
            failures.append(f"tracked native build artifact: {line}")
        elif parts[:1] == (".artifacts",):
            failures.append(f"tracked local test artifact: {line}")
        elif suffix in FORBIDDEN_PAYLOAD_SUFFIXES:
            failures.append(f"tracked binary/firmware payload: {line}")
        elif any(part in FORBIDDEN_REPO_DIRS for part in parts):
            failures.append(f"tracked file inside forbidden runtime directory: {line}")
    return failures


def check_json_files() -> list[str]:
    failures: list[str] = []
    for path in ROOT.rglob("*.json"):
        if is_ignored(path):
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            failures.append(f"invalid JSON in {relative(path)}: {err}")
    return failures


def check_native_agent_example_config() -> list[str]:
    """Keep the shipped native-agent sample in bootstrap-safe setup mode."""

    path = ROOT / "native_agent" / "config.example.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    failures: list[str] = []
    api = config.get("api") if isinstance(config.get("api"), dict) else {}
    maintenance = (
        config.get("maintenance") if isinstance(config.get("maintenance"), dict) else {}
    )
    if api.get("token") != "":
        failures.append("native_agent/config.example.json must not ship an API token")
    if api.get("noAuth") is not True:
        failures.append("native_agent/config.example.json must bootstrap with api.noAuth=true")
    if maintenance.get("adminToken") != "":
        failures.append(
            "native_agent/config.example.json must not ship a maintenance token"
        )
    if maintenance.get("enabled") is not True:
        failures.append(
            "native_agent/config.example.json must enable maintenance for first setup"
        )
    if maintenance.get("allowNoAuth") is not True:
        failures.append(
            "native_agent/config.example.json must allow noAuth maintenance for first setup"
        )
    return failures


def check_forbidden_text_patterns() -> list[str]:
    """Report only the rule and path for prohibited repository content."""

    failures: list[str] = []
    for path in ROOT.rglob("*"):
        if is_ignored(path) or not path.is_file():
            continue
        # Every text file, whatever its suffix: Makefiles, NOTICE, .mjs, patches.
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "\0" in text:
            continue
        failures.extend(f"possible secret/internal value ({name}) in {relative(path)}" for name in broken_text_rules(text))
    return failures


def broken_text_rules(text: str) -> list[str]:
    """Names of the text rules the text breaks; public repository links and the maintainer handle are allowed."""

    scan_text = text
    # Only the exact address, not a longer name that starts with it.
    for public_url in sorted(PUBLIC_REPOSITORY_URLS, key=len, reverse=True):
        scan_text = re.sub(re.escape(public_url) + r"(?![\w-])", "", scan_text)
    broken = []
    for name, pattern in DENY_PATTERNS.items():
        candidate = PUBLIC_MAINTAINER.sub("", scan_text) if name == "personal_owner" else scan_text
        if pattern.search(candidate):
            broken.append(name)
    if has_denied_word(scan_text):
        broken.append("denied_word")
    if has_device_hardware_address(scan_text):
        broken.append("hardware_address")
    if has_public_ipv4(scan_text):
        broken.append("public_ipv4")
    return broken


def has_device_hardware_address(text: str) -> bool:
    """A globally assigned unicast hardware address names one real device."""

    found = [re.sub(r"[:-]", "", match[0]) for match in MAC_ADDRESS.findall(text)]
    found += STATION_ID_MAC.findall(text)
    for value in (item.lower() for item in found):
        if int(value[:2], 16) & 0x03:  # Group or locally administered.
            continue
        if value in SHARED_HARDWARE_ADDRESSES or value.startswith(PLACEHOLDER_HARDWARE_PREFIXES):
            continue
        return True
    return False


def has_public_ipv4(text: str) -> bool:
    """Examples use loopback, private-free documentation ranges or multicast."""

    for value in IPV4_ADDRESS.findall(text):
        try:
            address = ipaddress.IPv4Address(value)
        except ValueError:
            continue
        if address.is_global and not address.is_multicast and value not in PLACEHOLDER_IPV4:
            return True
    return False


def image_metadata_chunks(data: bytes) -> list[str]:
    """Text, EXIF and XMP chunks of a PNG or WebP picture; colour profiles are fine."""

    found: list[str] = []
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        offset = 8
        while offset + 8 <= len(data):
            length = int.from_bytes(data[offset:offset + 4], "big")
            kind = data[offset + 4:offset + 8].decode("latin-1")
            if kind in ("tEXt", "zTXt", "iTXt", "eXIf"):
                found.append(kind)
            offset += 12 + length
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        offset = 12
        while offset + 8 <= len(data):
            kind = data[offset:offset + 4].decode("latin-1")
            length = int.from_bytes(data[offset + 4:offset + 8], "little")
            if kind in ("EXIF", "XMP "):
                found.append(kind.strip())
            offset += 8 + length + (length & 1)
    elif data.startswith(b"\xff\xd8"):
        found += [name for name, marker in (("EXIF", b"Exif\0\0"), ("XMP", b"http://ns.adobe.com/xap/"))
                  if marker in data]
    return found


def check_image_metadata() -> list[str]:
    """Pictures carry no camera, location or editor metadata."""

    failures: list[str] = []
    for path in ROOT.rglob("*"):
        if is_ignored(path) or not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        if chunks := image_metadata_chunks(path.read_bytes()):
            failures.append(f"picture metadata ({', '.join(chunks)}) in {relative(path)}")
    return failures


def check_legal_hygiene() -> list[str]:
    """Reject foreign code/firmware payloads and require legal hygiene docs."""

    result = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        return ["unable to inspect tracked files for legal hygiene"]

    failures: list[str] = []
    stock_qml_names = {"HomePage.qml", "MainApp.qml", "MemoPage.qml"}
    source_reference_markers = (
        "slyoldfox",
        "c300x-controller",
        "fquinto/bticinoClasse300x",
        "bticinoClasse300x",
    )
    documentation_paths = {
        "README.md",
        "CHANGELOG.md",
        "PRIVACY.md",
        "SECURITY.md",
        "scripts/check_legal_audit.py",
        "scripts/check_repo.py",
        "scripts/check_validate.py",
    }

    for line in result.stdout.splitlines():
        rel = Path(line)
        path = ROOT / rel
        parts = rel.parts
        if rel.name in stock_qml_names and parts[:1] in {
            ("device_qml",),
            ("custom_components",),
        }:
            failures.append(f"stock/vendor QML page must not be tracked: {line}")
        if any(part in FORBIDDEN_REPO_DIRS for part in parts):
            failures.append(f"foreign/runtime directory must not be tracked: {line}")
        if not path.is_file() or path.suffix not in CODE_SUFFIXES:
            continue
        if parts and (parts[0] == "docs" or str(rel) in documentation_paths):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for marker in source_reference_markers:
            if marker.lower() in text:
                failures.append(
                    f"third-party/reference marker {marker!r} belongs in docs, not code: {line}"
                )

    legal = ROOT / "docs" / "legal.md"
    if not legal.exists():
        return failures + ["missing legal hygiene document: docs/legal.md"]
    legal_text = legal.read_text(encoding="utf-8")
    required_legal_phrases = (
        "No firmware or APK payloads",
        "No vendored third-party controller code",
        "Media codecs and patents",
        "Trademark notice",
        "Apache License, Version 2.0",
    )
    for phrase in required_legal_phrases:
        if phrase not in legal_text:
            failures.append(f"docs/legal.md must mention {phrase!r}")
    return failures


def check_current_audit_snapshot() -> list[str]:
    """Require one current audit snapshot instead of accumulating old reports."""

    audit_dir = ROOT / "docs" / "compliance" / "audits"
    current = audit_dir / "current-legal-provenance.md"
    failures: list[str] = []
    if not current.is_file():
        failures.append("missing current legal/provenance audit snapshot")
    audit_files = sorted(path.name for path in audit_dir.glob("*.md"))
    if audit_files != ["current-legal-provenance.md"]:
        failures.append(
            "docs/compliance/audits must contain only current-legal-provenance.md, got "
            + ", ".join(audit_files)
        )
    return failures


def check_release_metadata() -> list[str]:
    failures: list[str] = []
    manifest = json.loads(
        (ROOT / "custom_components" / "bticino_c300x" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    version = str(manifest.get("version", ""))
    try:
        validate_version(version)
    except ValueError:
        failures.append("manifest version must use X.Y.Z, X.Y.ZbN or X.Y.ZrcN")
        return failures
    if version != CURRENT_RELEASE_VERSION:
        failures.append(
            f"release metadata must stay on {CURRENT_RELEASE_VERSION}, got {version}"
        )
    active_release_line = ".".join(version.split(".")[:2]) + ".x"
    release_tag = f"v{version}"
    release_note = ROOT / ".github" / "release-notes" / f"{release_tag}.md"
    required_mentions = {
        "README.md": version,
        "CHANGELOG.md": release_tag,
        str(release_note.relative_to(ROOT)): release_tag,
        "SECURITY.md": "Token Handling",
        "SUPPORT.md": active_release_line,
        "PRIVACY.md": "Local Data Flow",
        "LICENSE": "Apache License",
        "NOTICE": "BTicino C300X/C100X Home Assistant Integration",
    }
    for relative_path, expected in required_mentions.items():
        path = ROOT / relative_path
        if not path.exists():
            failures.append(f"missing release metadata file: {relative_path}")
            continue
        if expected not in path.read_text(encoding="utf-8"):
            failures.append(f"{relative_path} must mention {expected!r}")
    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    if hacs.get("homeassistant") != MIN_HOME_ASSISTANT_VERSION:
        failures.append(
            f"hacs.json must advertise Home Assistant {MIN_HOME_ASSISTANT_VERSION}"
        )
    support = (ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    min_ha_label = _version_minor_label(MIN_HOME_ASSISTANT_VERSION)
    current_ha_label = _version_minor_label(CURRENT_HOME_ASSISTANT_VERSION)
    if min_ha_label == current_ha_label:
        validated_ha = f"Home Assistant validation baseline: `{min_ha_label}`"
    else:
        validated_ha = (
            f"Home Assistant validation baseline: `{min_ha_label}` and `{current_ha_label}`"
        )
    for expected in (
        f"Minimum Home Assistant: `{MIN_HOME_ASSISTANT_VERSION}`",
        validated_ha,
        f"Python: `{PYTHON_VERSION}`",
        f"C300X firmware: `{VERSION_CONFIG['c300x_firmware']}`",
        "`native_agent/src`",
        "`scripts/stage_device_agent_bundle.py`",
    ):
        if expected not in support:
            failures.append(f"SUPPORT.md must mention {expected!r}")
    return failures


def check_build_locks(root: Path = ROOT) -> list[str]:
    """The panel and agent build locks must name the sources of this checkout.

    It reads files only, no toolchain. A changed source, or a new panel digest
    the agent compiles in, without a rebuild and a regenerated lock fails here.
    """

    import native_build_lock
    import panel_build_lock

    failures = []
    for module, rebuild in (
        (panel_build_lock, "rebuild the panel and run scripts/panel_build_lock.py --generate"),
        (native_build_lock, "rebuild native_agent and run scripts/native_build_lock.py --generate"),
    ):
        try:
            module.read_lock(root)
        except (OSError, ValueError) as err:
            failures.append(f"{module.LOCK_PATH.as_posix()}: {err}; {rebuild}")
    return failures


def check_native_agent_version_bump() -> list[str]:
    """Require a native-agent version bump for release-visible bundle changes."""

    try:
        previous_tag = _previous_release_tag()
    except (ValueError, subprocess.CalledProcessError):
        return ["unable to inspect previous native-agent release tag"]
    if previous_tag is None:
        return []
    changed_paths = _git_changed_paths(previous_tag, *NATIVE_AGENT_BUNDLE_INPUT_PATHS)
    if changed_paths is None:
        return ["unable to inspect native-agent bundle input changes"]
    return _native_agent_version_bump_failures(previous_tag, changed_paths)


def _native_agent_version_bump_failures(
    previous_tag: str,
    changed_paths: list[str],
) -> list[str]:
    bundle_changes = [
        path
        for path in changed_paths
        if _path_is_native_agent_bundle_input(path)
        and not _path_is_bundle_content_only(path)
        and path != NATIVE_AGENT_VERSION_PATH
    ]
    if not bundle_changes or NATIVE_AGENT_VERSION_PATH in changed_paths:
        return []
    shown = ", ".join(bundle_changes[:6])
    if len(bundle_changes) > 6:
        shown += ", ..."
    return [
        "native-agent bundle inputs changed since "
        f"{previous_tag} without bumping {NATIVE_AGENT_VERSION_PATH}: {shown}"
    ]


def _previous_release_tag() -> str | None:
    return previous_release_tag(f"v{CURRENT_RELEASE_VERSION}", ROOT)


def _git_changed_paths(base_ref: str, *paths: str) -> list[str] | None:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--name-only", f"{base_ref}..HEAD", "--", *paths],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        return None
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _path_is_bundle_content_only(path: str) -> bool:
    """Report whether the path ships in the bundle without entering the binary."""

    return any(
        path == watched or path.startswith(f"{watched}/")
        for watched in NATIVE_AGENT_BUNDLE_CONTENT_ONLY_PATHS
    )


def _path_is_native_agent_bundle_input(path: str) -> bool:
    return any(
        path == watched or path.startswith(f"{watched}/")
        for watched in NATIVE_AGENT_BUNDLE_INPUT_PATHS
    )


def check_home_assistant_deprecations() -> list[str]:
    """Run the dedicated Home Assistant deprecation gate."""

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_ha_deprecations.py")],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [
        f"HA deprecation gate failed: {line.removeprefix('FAIL: ')}"
        for line in output.splitlines()
        if line
    ]


def check_config_entry_typing() -> list[str]:
    """Keep the runtime_data-aware ConfigEntry alias centralized."""

    failures: list[str] = []
    alias_path = ROOT / "custom_components" / "bticino_c300x" / "entry_types.py"
    alias_text = alias_path.read_text(encoding="utf-8")
    for token in (
        "type BticinoC300XConfigEntry = ConfigEntry[BticinoC300XRuntimeData]",
        "BticinoC300XConfigEntry = Any",
    ):
        if token not in alias_text:
            failures.append(f"entry_types.py must define the shared typed ConfigEntry alias: {token}")
    for path in (ROOT / "custom_components" / "bticino_c300x").rglob("*.py"):
        if path == alias_path:
            continue
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        if any(
            isinstance(node, ast.ImportFrom)
            and node.module == "homeassistant.config_entries"
            and any(alias.name == "ConfigEntry" for alias in node.names)
            for node in ast.walk(tree)
        ):
            failures.append(
                f"{relative(path)} must import BticinoC300XConfigEntry from entry_types.py"
            )
        if _uses_untyped_config_entry(tree):
            failures.append(
                f"{relative(path)} must use BticinoC300XConfigEntry for entry annotations"
            )
    return failures


def _uses_untyped_config_entry(tree: ast.AST) -> bool:
    """Inspect exact attributes, including forward-reference annotations."""

    nodes = list(ast.walk(tree))
    annotations: list[ast.AST] = []
    for node in nodes:
        if isinstance(node, ast.arg | ast.AnnAssign) and node.annotation is not None:
            annotations.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns is not None:
            annotations.append(node.returns)
        elif isinstance(node, ast.TypeAlias):
            annotations.append(node.value)
    seen_references: set[str] = set()
    while annotations:
        annotation = annotations.pop()
        for node in ast.walk(annotation):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in seen_references:
                    continue
                seen_references.add(node.value)
                try:
                    reference = ast.parse(node.value, mode="eval")
                except SyntaxError:
                    # Invalid annotations are diagnosed by the typing gate.
                    continue
                nodes.extend(ast.walk(reference))
                annotations.append(reference)
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "ConfigEntry"
        and isinstance(node.value, ast.Name)
        and node.value.id == "config_entries"
        for node in nodes
    )


def check_smoke_ha_versions() -> list[str]:
    failures: list[str] = []
    smoke = (ROOT / "scripts" / "smoke_ha.py").read_text(encoding="utf-8")
    required_tokens = (
        "PROJECT_VERSIONS_PATH",
        'PROJECT_VERSIONS["min_homeassistant"]',
        'PROJECT_VERSIONS["current_homeassistant"]',
        'PROJECT_VERSIONS["python"]',
        "HA_EXPECTED_VERSION_PREFIXES",
        "HA_EXPECTED_PYTHON_PREFIXES",
    )
    for token in required_tokens:
        if token not in smoke:
            failures.append(f"scripts/smoke_ha.py must derive runtime defaults from project-versions.json: {token}")

    stale_ha_literals = sorted(
        {
            match.group(0)
            for match in re.finditer(r"\b20\d{2}\.\d+\.", smoke)
            if match.group(0)
            not in {
                _version_minor_prefix(MIN_HOME_ASSISTANT_VERSION),
                _version_minor_prefix(CURRENT_HOME_ASSISTANT_VERSION),
            }
        }
    )
    if stale_ha_literals:
        failures.append(
            "scripts/smoke_ha.py must not hardcode stale HA version prefix defaults: "
            + ", ".join(stale_ha_literals)
        )
    if 'PROJECT_VERSIONS_PATH.read_text(encoding="utf-8")' not in smoke:
        failures.append("scripts/smoke_ha.py must read project-versions.json with UTF-8")
    return failures


def check_installer_dependency_pins() -> list[str]:
    """Keep optional installer SSH support pinned without blocking HA setup."""

    failures: list[str] = []
    required_pin = f"asyncssh=={REQUIRED_ASYNCSSH_VERSION}"
    required_spdx_pin = f"spdx-tools=={REQUIRED_SPDX_TOOLS_VERSION}"
    manifest = json.loads(
        (ROOT / "custom_components" / "bticino_c300x" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    if any(str(requirement).startswith("asyncssh") for requirement in manifest.get("requirements", [])):
        failures.append(
            "manifest.json must not require AsyncSSH; SSH install processes it on demand"
        )
    if any(str(requirement).startswith("aiortc") for requirement in manifest.get("requirements", [])):
        failures.append(
            "manifest.json must not require aiortc; media uses Home Assistant's WebRTC provider"
        )

    current_lock = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    min_lock = (ROOT / "requirements-dev-min-ha.txt").read_text(encoding="utf-8")
    for path, text in {
        "requirements-dev.txt": current_lock,
        "requirements-dev-min-ha.txt": min_lock,
    }.items():
        if required_pin not in text.splitlines():
            failures.append(f"{path} must pin {required_pin}")
        if required_spdx_pin not in text.splitlines():
            failures.append(f"{path} must pin {required_spdx_pin}")
        if "homeassistant==" in text:
            failures.append(f"{path} must leave Home Assistant to its separate CI manifest")
        for transitive in ("aiohttp", "cryptography", "pillow", "PyJWT"):
            if re.search(rf"^{re.escape(transitive)}==", text, re.MULTILINE | re.IGNORECASE):
                failures.append(
                    f"{path} must not pin Home Assistant transitive dependency {transitive}"
                )
        if "aiortc==" in text:
            failures.append(f"{path} must not install aiortc")

    installer = (
        ROOT / "custom_components" / "bticino_c300x" / "device_installer.py"
    ).read_text(encoding="utf-8")
    if f'_REQUIRED_ASYNCSSH_VERSION = "{REQUIRED_ASYNCSSH_VERSION}"' not in installer:
        failures.append("device_installer.py must hard-code the validated AsyncSSH pin")
    if 'INSTALLER_REQUIREMENTS = (f"asyncssh=={_REQUIRED_ASYNCSSH_VERSION}",)' not in installer:
        failures.append("device_installer.py must request the pinned AsyncSSH requirement lazily")
    if "async_process_requirements(" not in installer or "is_built_in=False" not in installer:
        failures.append("device_installer.py must install optional SSH dependencies on demand")
    if "_validate_asyncssh_version(asyncssh)" not in installer:
        failures.append("device_installer.py must reject unvalidated AsyncSSH versions")

    sensor = (ROOT / "custom_components" / "bticino_c300x" / "sensor.py").read_text(
        encoding="utf-8"
    )
    if "PERCENTAGE" in sensor:
        failures.append(
            "sensor.py must not import Home Assistant PERCENTAGE; HA 2026.7 deprecates it as a unit"
        )

    return failures


def check_hacs_metadata() -> list[str]:
    """Validate HACS packaging metadata and release automation."""

    failures: list[str] = []
    hacs_path = ROOT / "hacs.json"
    hacs = json.loads(hacs_path.read_text(encoding="utf-8"))
    expected_hacs = {
        "name": "BTicino C300X/C100X",
        "homeassistant": MIN_HOME_ASSISTANT_VERSION,
        "zip_release": True,
        "filename": "ha-bticino-c300x.zip",
        "render_readme": True,
    }
    for key, expected in expected_hacs.items():
        if hacs.get(key) != expected:
            failures.append(f"hacs.json must set {key} to {expected!r}")

    custom_components = ROOT / "custom_components"
    domains = [
        path.name
        for path in custom_components.iterdir()
        if path.is_dir() and not path.name.startswith("__")
    ]
    if domains != ["bticino_c300x"]:
        failures.append("HACS integration repos must contain exactly custom_components/bticino_c300x")

    build_script = (ROOT / "scripts" / "build_hacs_release.py").read_text(
        encoding="utf-8"
    )
    if 'RELEASE_ROOT / "ha-bticino-c300x.zip"' not in build_script:
        failures.append("HACS build script must emit the filename declared in hacs.json")
    if 'PACKAGE_ROOT / "custom_components"' in build_script:
        failures.append(
            "HACS zip_release package must contain the integration files at zip root"
        )
    if "--reuse-agent-from-release-zip" not in build_script:
        failures.append(
            "HACS build script must support verified release-agent reuse when the agent did not change"
        )

    validate_workflow_path = ROOT / ".github" / "workflows" / "validate.yml"
    release_workflow_path = ROOT / ".github" / "workflows" / "release.yml"
    codeql_config_path = ROOT / ".github" / "codeql" / "codeql-config.yml"
    validate_workflow = validate_workflow_path.read_text(encoding="utf-8")
    release_workflow = release_workflow_path.read_text(encoding="utf-8")
    codeql_config = codeql_config_path.read_text(encoding="utf-8")
    for workflow_path, workflow in {
        validate_workflow_path: validate_workflow,
        release_workflow_path: release_workflow,
    }.items():
        workflow_name = workflow_path.name
        if "pip install --upgrade -r" in workflow:
            failures.append(f"{workflow_name} must not use moving validation requirements")
    if "hacs/action@" not in validate_workflow or "category: integration" not in validate_workflow:
        failures.append("validate workflow must run HACS integration validation")
    if "ignore: hacsjson integration_manifest" not in validate_workflow:
        failures.append(
            "HACS PR validation must document the zip_release checks that need a release asset"
        )
    if "home-assistant/actions/hassfest@" not in validate_workflow:
        failures.append("validate workflow must run Hassfest")
    if "fetch-depth: 0" not in validate_workflow:
        failures.append(
            "validate workflow must check out full history with tags: the "
            "native-agent version gate and the managed-blueprint digest table "
            "compare against release tags and pass vacuously without them"
        )
    for path in (
        '"device_qml/**"',
        '"custom_components/bticino_c300x/device_agent/qml/**"',
    ):
        if path not in codeql_config:
            failures.append(f"CodeQL config must ignore Qt/QML runtime path {path}")
    for path in (
        '"device_qml/js/**"',
        '"custom_components/bticino_c300x/device_agent/qml/js/**"',
    ):
        if path in codeql_config:
            failures.append(
                f"CodeQL config must ignore the complete Qt/QML tree, not only {path}"
            )

    required_release_tokens = {
        "push:\n    tags:": "release workflow must run from immutable release tags",
        "scripts/check_release_tag.py": "release workflow must validate tag metadata",
        "--attestation-context": "release workflow must bind the signer to the release checkout",
        "scripts/build_hacs_release.py": "release workflow must build the HACS zip asset",
        "--agent-binary native_agent/build/armhf/c300x-agent-native": "release workflow must bind the packaged executable to the selected build output",
        "Resolve reusable native agent": "release workflow must resolve reusable native-agent assets",
        "scripts/native_build_lock.py --check-inputs": "release workflow must validate reviewed native inputs",
        "--build-lock native_agent/build-lock.json": "release workflow must validate reviewed executable bytes before attestation",
        "scripts/panel_build_lock.py --check-inputs": "release workflow must validate the reviewed panel inputs",
        'scripts/panel_build_lock.py --zip "$RELEASE_ZIP"': "release workflow must bind the packaged panel to its build lock",
        "make -C panel lvgl": "release workflow must fetch the pinned LVGL for the panel notices",
        "gh release download": "release workflow must download the previous release asset for agent reuse",
        "--reuse-agent-from-release-zip": "release workflow must pass reusable agent assets to the HACS builder",
        "scripts/write_release_assets.py": "release workflow must write release metadata assets",
        "reused_from": "release workflow must expose native-agent reuse evidence",
        ".release/ha-bticino-c300x.zip": "release workflow must produce the HACS zip asset",
        ".release/SHA256SUMS": "release workflow must attach SHA256SUMS",
        ".release/build-metadata.json": "release workflow must attach build metadata",
        ".release/sbom.spdx.json": "release workflow must attach an SPDX SBOM",
        "sha256sum -c SHA256SUMS": "release workflow must verify release checksums",
        "pyspdxtools -i": "release workflow must validate the SPDX SBOM",
        "actions/attest@": "release workflow must generate GitHub artifact attestations",
        "gh attestation verify": "release workflow must verify generated attestations",
        "https://spdx.dev/Document/v2.3": "release workflow must verify the SPDX attestation",
        "scripts/publish_release.py": "release workflow must publish verified channel-aware assets",
        "scripts/release_version.py": "release workflow must include beta/RC tags when resolving agent reuse",
    }
    for token, message in required_release_tokens.items():
        if token not in release_workflow:
            failures.append(message)
    if "asset_source=current-release" in release_workflow:
        failures.append("release workflow must not re-attest self-described same-tag assets")
    release_assets_script = (ROOT / "scripts" / "write_release_assets.py").read_text(
        encoding="utf-8"
    )
    for token in (
        '"lts_evidence"',
        '"native_agent_rebuilt"',
        '"native_agent_reused_from"',
        '"native_agent_sysroot"',
        '"validated_jobs"',
    ):
        if token not in release_assets_script:
            failures.append(f"write_release_assets.py must write {token} release evidence")
    support = (ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    from native_build_lock import INPUT_DIRS, INPUT_FILES

    locked_inputs = set(INPUT_DIRS) | set(INPUT_FILES)
    for path in NATIVE_AGENT_BUNDLE_INPUT_PATHS:
        if path not in locked_inputs:
            failures.append(f"native build lock must gate agent reuse on {path}")
        if f"`{path}`" not in support:
            failures.append(f"SUPPORT.md must document agent reuse path {path}")
    return failures


def check_frontend_lts() -> list[str]:
    """Run the dedicated Lovelace-card LTS compatibility gate."""

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_frontend_lts.py")],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [
        f"frontend LTS gate failed: {line.removeprefix('FAIL: ')}"
        for line in output.splitlines()
        if line
    ]


def check_frontend_bundle_hash() -> list[str]:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "update_frontend_hashes.py"),
            "--check",
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [
        f"frontend bundle hash gate failed: {line.removeprefix('FAIL: ')}"
        for line in output.splitlines()
        if line
    ]


def check_media_contracts() -> list[str]:
    """Run the dedicated HA/go2rtc media contract gate."""

    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_media_contracts.py")],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [
        f"media contract gate failed: {line.removeprefix('FAIL: ')}"
        for line in output.splitlines()
        if line
    ]


def check_github_automation() -> list[str]:
    """Keep GitHub automation pinned to immutable, least-privilege targets."""

    failures: list[str] = []
    deprecated_actions = {
        "actions/checkout@v4",
        "actions/setup-python@v5",
        "actions/upload-artifact@v4",
    }
    pinned_sha = re.compile(r"[0-9a-f]{40}")
    local_workflow = re.compile(r"\./\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml")
    workflow_dir = ROOT / ".github" / "workflows"
    for path in sorted((*workflow_dir.rglob("*.yml"), *workflow_dir.rglob("*.yaml"))):
        text = path.read_text(encoding="utf-8")
        try:
            workflow = yaml.safe_load(text)
        except yaml.YAMLError:
            failures.append(f"{relative(path)} contains invalid workflow YAML")
            continue
        if not isinstance(workflow, dict) or not isinstance(workflow.get("jobs", {}), dict):
            failures.append(f"{relative(path)} must contain a workflow mapping")
            continue
        if "runs-on: ubuntu-latest" in text:
            failures.append(f"{relative(path)} must pin the runner image instead of ubuntu-latest")
        if "permissions:" not in text or "contents: read" not in text:
            failures.append(f"{relative(path)} must declare least-privilege contents: read permissions")
        if path.name != "release.yml" and "contents: write" in text:
            failures.append(f"{relative(path)} must not grant contents: write")
        if path.name == "release.yml":
            for permission in (
                "contents: write",
                "attestations: write",
                "id-token: write",
            ):
                if permission not in text:
                    failures.append(
                        f"{relative(path)} publish job must grant {permission}"
                    )
        for action in deprecated_actions:
            if action in text:
                failures.append(f"{relative(path)} must not use deprecated {action}")
        references = []
        for job in workflow.get("jobs", {}).values():
            if not isinstance(job, dict):
                failures.append(f"{relative(path)} contains an invalid job")
                continue
            if "uses" in job:
                references.append(job["uses"])
            steps = job.get("steps", [])
            if not isinstance(steps, list):
                failures.append(f"{relative(path)} must contain a steps list")
                continue
            references.extend(step["uses"] for step in steps if isinstance(step, dict) and "uses" in step)
        for spec in references:
            if not isinstance(spec, str):
                failures.append(f"{relative(path)} action use must be a string")
                continue
            if spec.startswith("./"):
                # Local reusable workflows execute from the caller's commit.
                if not local_workflow.fullmatch(spec) or not (ROOT / spec).is_file():
                    failures.append(f"{relative(path)} invalid local reusable workflow: {spec}")
                continue
            if "@" not in spec:
                failures.append(f"{relative(path)} action use must include an immutable ref: {spec}")
                continue
            ref = spec.rsplit("@", 1)[1]
            if not pinned_sha.fullmatch(ref):
                failures.append(
                    f"{relative(path)} action use must pin a full commit SHA instead of {spec}"
                )

    return failures


def check_python_runtime() -> list[str]:
    failures: list[str] = []
    runtime = f"{sys.version_info.major}.{sys.version_info.minor}"
    if runtime != PYTHON_VERSION:
        failures.append(f"Python {PYTHON_VERSION} is required for the supported Home Assistant CI gates")
    pyproject = ROOT / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    ruff_target = f"py{PYTHON_VERSION.replace('.', '')}"
    if f'target-version = "{ruff_target}"' not in text:
        failures.append(f"pyproject.toml must keep Ruff target-version at {ruff_target}")
    return failures


def check_python_compile() -> list[str]:
    failures: list[str] = []
    for path in (
        ROOT / "custom_components" / "bticino_c300x",
        ROOT / "scripts",
        ROOT / "tests",
    ):
        ok = compileall.compile_dir(str(path), quiet=1, force=True)
        if not ok:
            failures.append(f"Python compilation failed under {relative(path)}")
    return failures


def check_native_agent() -> list[str]:
    result = subprocess.run(
        ["make", "-C", str(ROOT / "native_agent"), "check"],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [f"native agent check failed: {output.strip()}"]


def check_quality_scale() -> list[str]:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_quality_scale.py")],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [line.removeprefix("FAIL: ") for line in output.splitlines() if line]


def check_media_contract() -> list[str]:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "check_media_contract.py"),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode == 0:
        return []
    output = "\n".join(part for part in (result.stdout, result.stderr) if part)
    return [
        f"media contract check failed: {line}"
        for line in output.splitlines()
        if line
    ]


def is_ignored(path: Path) -> bool:
    parts = path.relative_to(ROOT).parts
    if _is_tooling_path(parts):
        return True
    return any(part in {"__pycache__", "node_modules"} for part in parts)


def _is_tooling_path(parts: tuple[str, ...]) -> bool:
    ignored_paths = {
        (".artifacts",),
        ("tests", "browser", "node_modules"),
        ("native_agent", "build"),
        ("custom_components", "bticino_c300x", "device_agent", "armhf"),
        ("custom_components", "bticino_c300x", "device_agent", "qml"),
        ("custom_components", "bticino_c300x", "device_agent", "scripts"),
    }
    if any(parts[: len(prefix)] == prefix for prefix in ignored_paths):
        return True
    if parts in {
        ("custom_components", "bticino_c300x", "device_agent", "bundle.json"),
        ("custom_components", "bticino_c300x", "device_agent", "c300x-panel"),
        ("custom_components", "bticino_c300x", "device_agent", "PANEL_NOTICES"),
    }:
        return True
    return any(
        part
        in {
            ".git",
            ".mypy_cache",
            ".pytest_cache",
            ".release",
            ".ruff_cache",
            ".venv",
            "__pycache__",
        }
        for part in parts
    )


def relative(path: Path) -> str:
    return str(path.relative_to(ROOT))


if __name__ == "__main__":
    sys.exit(hook(sys.argv[1:]) if sys.argv[1:2] in (["--staged"], ["--message"]) else main())

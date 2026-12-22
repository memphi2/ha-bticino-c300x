#!/usr/bin/env python3
"""Focused legal/provenance gate for release preparation."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from check_reporting import report_failures

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_DIRS = {
    "dist",
    "external",
    "extracted",
    "firmware",
    "node_modules",
    "original_firmware",
    "third_party",
    "vendor",
}
FORBIDDEN_SUFFIXES = {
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
    ".ko",
    ".o",
    ".pcap",
    ".pcapng",
    ".rpm",
    ".so",
    ".tar",
    ".tgz",
    ".xz",
    ".zip",
}
STOCK_QML_NAMES = {"HomePage.qml", "MainApp.qml", "MemoPage.qml"}
CODE_SUFFIXES = {".c", ".h", ".js", ".py", ".qml", ".sh"}
REFERENCE_MARKERS = (
    "slyoldfox",
    "c300x-controller",
    "fquinto/bticinoClasse300x",
    "bticinoClasse300x",
)
LEGAL_PHRASES = (
    "No firmware or APK payloads",
    "No vendored third-party controller code",
    "Media codecs and patents",
    "Trademark notice",
    "not affiliated with, endorsed by, sponsored by, or certified by",
    "project-owned generic artwork",
    "Apache License, Version 2.0",
)
NOTICE_PHRASES = (
    "not affiliated with, endorsed by, sponsored by, or certified by",
    "trademarks or names of their respective owners",
)
PROJECT_OWNED_BRAND_HASH = (
    "cd64c8c333ae2cfde2f32a8681054c1a5755a2edafadec1183501cd774088834"
)

# Foreign content check. Text files of these kinds are read line by line, and
# Python files also by their string constants (fixtures are written as such).
SCANNED_SUFFIXES = CODE_SUFFIXES | {
    "", ".S", ".awk", ".cjs", ".cfg", ".html", ".in", ".inc", ".ini", ".json", ".md", ".mjs", ".mk", ".svg", ".toml",
    ".txt", ".yaml", ".yml",
}
# This check and its test name the patterns they look for.
FOREIGN_CONTENT_EXEMPT = {"scripts/check_legal_audit.py", "tests/test_check_legal_audit.py"}
# C++ symbol names as a compiler writes them: the project's code is C, so such
# a name is another program's. Only the public API of Qt (classes Q..., functions
# q...) is called by such a name.
MANGLED_SYMBOL = re.compile(r"\b_Z(?:N[A-Za-z0-9_]*|[0-9]+[A-Za-z_][A-Za-z0-9_]*)")
_MANGLED_FIRST_NAME = re.compile(r"_ZN?[KVr]*([0-9]+)")
_EXTERNAL_INPUT = re.compile(
    r"\b(?:[a-z0-9_]*rootfs|(?-i:[A-Z0-9_]+_FIRMWARE(?:_DIR|_ROOT|_SKIN)?)|"
    r"firmware_(?:root|dir|skin)|stock[-_]skin|lab_firmware|firmware-tests|"
    r"qemu-(?:arm|aarch64|user)(?:-static)?)\b", re.I,
)
FOREIGN_PATTERNS = (
    # Looking for strings inside another program's bytes.
    (re.compile(r'b"\\0"\s*\+\s*\w+\s*\+\s*b"\\0"\s+in\b'), "search for strings inside a program"),
    (re.compile(r"bticino/bin/[\w.-]+[\"']\)?\.read_bytes\("), "reads a station program's bytes"),
    # Comparing with the station's password hashes.
    (re.compile(r"etc/shadow\b"), "compares with the station's password file"),
    # Running another program's machine code in a CPU emulator.
    (re.compile(r"\bimport\s+unicorn\b|\bfrom\s+unicorn\b|[\"']unicorn[\"']|\bUc\(|\.mem_map\(|\.emu_start\("),
     "runs machine code in an emulator"),
    # A build that reaches into a private firmware or lab checkout: system
    # roots come only from C300X_DEVICE_SYSROOT, never from a path in a file.
    (re.compile(r"(?:\.\./|~/|\$\(HOME\)/|\$\{?HOME\}?/|/home/|/[U]sers/|/root/)"
                r"""[^\s\\"'`)]*rootfs""", re.I),
     "private firmware or lab path"),
)
# Comments that walk through machine code: an address next to a register name.
_HEX_ADDRESS = re.compile(r"\b0x[0-9A-Fa-f]{3,}\b|\b[0-9A-Fa-f]{4,}\.\.[0-9A-Fa-f]{4,}\b")
_REGISTER = re.compile(r"\b(?:[Rr](?:1[0-2]|[0-9])|sp|lr|pc|SP|LR|PC)\b")
# A C++ method by its written name (Class::method( ). The project's code is C,
# so it names only Qt's public API and the standard library this way.
_CXX_METHOD = re.compile(r"\b((?:[A-Za-z_]\w*::)+)~?[A-Za-z_]\w*\s*\(")
_CXX_ALLOWED_SCOPE = re.compile(r"Q[A-Z]\w*|Qt|std")
# Comment starts by file kind; a file of another kind is prose as a whole.
_HASH_COMMENT = {".py", ".sh", ".awk", ".toml", ".yaml", ".yml", ".in", ""}
_SLASH_COMMENT = {".c", ".h", ".js", ".cjs", ".mjs", ".qml", ".S", ".inc"}
# Words and whole lines of station software that must not appear in our files,
# by length and SHA-256 so that this file does not carry them either.
FOREIGN_TOKENS = {
    (8, "7929442576e270ccc0df0d9305ace2b3a48e483b6e6e126ae43212b22657ade1"),
}
FOREIGN_LINES = {
    (31, "af00bc2526b5d4e6db502d0b9aa9dec9668a788e425c138f978dd01ae33188a2"),
    (34, "78b4a084109c32204eb713df3a1b48183307c8193ff6d020a4e3d80bc1d311bd"),
    (36, "11c0519fd1bb6eca2b5b5e14ab61ab4b13a040f12b429a2361ac1ce2655a24ef"),
    (36, "877b4d0a9b07b88217924292053039be729ef915137f2f154cf8894c52c45c15"),
    (37, "d8cd032e1aa363a0172c964a320ab7c65cce2e67ad50d3ba46bd18503fb1952a"),
    (48, "8864355c9a043a6e600ade2814421786f7e5a8aaa84253293ff63293b9943009"),
    (73, "73bd4f0247eeed71042dcf99915fa2d37e5e2e922ecd7a460da62ba91304482a"),
    (86, "7c7ad3888cc2b3035cd6c30105b8ebb0156055b29735c56fde18c506b017a9df"),
    (101, "843ceef6a1dae65fc4c2d5b3fea34cccf9d9908c2e7e5c3d62e90af4853d368f"),
    (102, "e533d83a217167361da9c86aafa9e8d4a6024e4ce678cddb91fe8de224d6d846"),
    (104, "af271347e22f46bab24b368d4ad60abd632b58c0fb0699c3abba751a39054735"),
    (112, "fdbbde6bcf1038fdc38aefea5a160688c2f6c3f1f23a74b326fc882fc69fea65"),
    (114, "a47b2d3496b9f0107b7d4bf1eb5642639358535819033928411bd70ff8183254"),
    (115, "85aec9dbdfe393632d81f8eed7f675d5e65703a369dde0b9a7e3af8bcee2ea5c"),
    (125, "fc9d55071fbae77960a73ba082d1bd2774c75132f8688879e4dfe723b3eb6437"),}
_TOKEN = re.compile(r"[A-Za-z0-9_]+")


def main() -> int:
    failures: list[str] = []
    tracked = _tracked_files()
    if tracked is None:
        return 1

    failures.extend(_check_tracked_payloads(tracked))
    failures.extend(_check_reference_markers(tracked))
    failures.extend(_check_required_documents())
    failures.extend(_check_runtime_requirements())
    failures.extend(_check_brand_assets())
    failures.extend(_check_foreign_content(tracked))

    if failures:
        return report_failures(failures)

    classes = _extension_counts(tracked)
    sys.stdout.write("Legal/provenance audit passed\n")
    sys.stdout.write(f"tracked_files={len(tracked)}\n")
    sys.stdout.write(
        "tracked_extensions="
        + ", ".join(f"{key}:{classes[key]}" for key in sorted(classes))
        + "\n"
    )
    return 0


def _tracked_files() -> list[Path] | None:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files"],
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        sys.stderr.write("FAIL: unable to inspect tracked files\n")
        return None
    return [Path(line) for line in result.stdout.splitlines() if line.strip()]


def _check_tracked_payloads(paths: list[Path], root: Path = ROOT) -> list[str]:
    failures: list[str] = []
    for rel in paths:
        try:
            with (root / rel).open("rb") as handle:
                magic = handle.read(4)
        except OSError:
            magic = b""
        if magic == b"\x7fELF":
            failures.append(f"compiled program must not be tracked: {rel}")
        parts = rel.parts
        if any(part in FORBIDDEN_DIRS for part in parts):
            failures.append(f"foreign/runtime directory must not be tracked: {rel}")
        if rel.suffix.lower() in FORBIDDEN_SUFFIXES:
            failures.append(f"forbidden binary/archive/payload must not be tracked: {rel}")
        if rel.name in STOCK_QML_NAMES and parts[:1] in {("device_qml",), ("custom_components",)}:
            failures.append(f"stock/vendor QML page must not be tracked: {rel}")
    return failures


def _check_reference_markers(paths: list[Path]) -> list[str]:
    failures: list[str] = []
    allowed_prefixes = {
        ".github",
        "docs",
        "tests",
    }
    allowed_files = {
        "CHANGELOG.md",
        "NOTICE",
        "PRIVACY.md",
        "README.md",
        "SECURITY.md",
        "scripts/check_legal_audit.py",
        "scripts/check_repo.py",
    }
    for rel in paths:
        if rel.suffix not in CODE_SUFFIXES:
            continue
        if rel.parts and rel.parts[0] in allowed_prefixes:
            continue
        if str(rel) in allowed_files:
            continue
        text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore").lower()
        for marker in REFERENCE_MARKERS:
            if marker.lower() in text:
                failures.append(
                    f"third-party/reference marker {marker!r} belongs in docs, not runtime code: {rel}"
                )
    return failures


def _check_required_documents() -> list[str]:
    failures: list[str] = []
    for rel in (
        "LICENSE",
        "NOTICE",
        "PRIVACY.md",
        "SECURITY.md",
        "docs/legal.md",
        "docs/compliance/audits/current-legal-provenance.md",
    ):
        if not (ROOT / rel).is_file():
            failures.append(f"missing legal/provenance document: {rel}")
    audit_files = sorted(path.name for path in (ROOT / "docs" / "compliance" / "audits").glob("*.md"))
    if audit_files != ["current-legal-provenance.md"]:
        failures.append(
            "docs/compliance/audits must contain only current-legal-provenance.md, got "
            + ", ".join(audit_files)
        )
    legal_path = ROOT / "docs" / "legal.md"
    if legal_path.is_file():
        legal = _normalized_text(legal_path)
        for phrase in LEGAL_PHRASES:
            if phrase not in legal:
                failures.append(f"docs/legal.md must mention {phrase!r}")
    notice_path = ROOT / "NOTICE"
    if notice_path.is_file():
        notice = _normalized_text(notice_path)
        for phrase in NOTICE_PHRASES:
            if phrase not in notice:
                failures.append(f"NOTICE must mention {phrase!r}")
    readme_path = ROOT / "README.md"
    if readme_path.is_file():
        first_line = readme_path.read_text(encoding="utf-8").splitlines()[0]
        if "(Unofficial)" not in first_line:
            failures.append("README title must keep the project marked as unofficial")
    return failures


def _check_runtime_requirements() -> list[str]:
    manifest = json.loads(
        (ROOT / "custom_components" / "bticino_c300x" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    requirements = manifest.get("requirements", [])
    if requirements:
        return [f"manifest.json runtime requirements must stay empty, got {requirements!r}"]
    return []


def _check_brand_assets() -> list[str]:
    failures: list[str] = []
    for rel in ("custom_components/bticino_c300x/brand/icon.png",):
        digest = _sha256(ROOT / rel)
        if digest != PROJECT_OWNED_BRAND_HASH:
            failures.append(f"brand asset hash changed and docs/legal.md needs review: {rel}")
    return failures


def _check_foreign_content(paths: list[Path], root: Path = ROOT) -> list[str]:
    """Code, symbol names or lines of station software in the project's own files."""

    failures: list[str] = []
    line_lengths = {length for length, _digest in FOREIGN_LINES}
    token_lengths = {length for length, _digest in FOREIGN_TOKENS}
    for rel in paths:
        if rel.suffix not in SCANNED_SUFFIXES or rel.as_posix() in FOREIGN_CONTENT_EXEMPT:
            continue
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        found: set[str] = set()
        for symbol in set(MANGLED_SYMBOL.findall(text)):
            if not _qt_symbol(symbol):
                found.add(f"C++ symbol name of another program ({symbol})")
        for pattern, reason in FOREIGN_PATTERNS:
            if pattern.search(text):
                found.add(reason)
        for token in set(_TOKEN.findall(text.lower())):
            if len(token) in token_lengths and (len(token), _digest(token)) in FOREIGN_TOKENS:
                found.add("name of a station library")
        inputs = rel.parts[0] in {"tests", "scripts"} or rel.parts[:2] in {
            ("native_agent", "test"), ("panel", "tests"), (".github", "workflows"),
        }
        if inputs and _EXTERNAL_INPUT.search(text):
            found.add("external test input")
        for line in _text_lines(rel, text):
            if len(line) in line_lengths and (len(line), _digest(line)) in FOREIGN_LINES:
                found.add("line of a station page")
        comments = _comments(rel, text)
        for index, comment in enumerate(comments):
            # A sentence may go on in the next comment line.
            window = " ".join(comments[index:index + 2])
            if _HEX_ADDRESS.search(window) and _REGISTER.search(window):
                found.add("machine code addresses with register names")
            for match in _CXX_METHOD.finditer(comment):
                scopes = match.group(1).split("::")[:-1]
                if not all(_CXX_ALLOWED_SCOPE.fullmatch(scope) for scope in scopes):
                    found.add(f"C++ method name of another program ({match.group(0).rstrip('( ')})")
        if rel.suffix == ".py":
            found.update(_station_reads(text, inputs=inputs))
        failures.extend(f"foreign content ({reason}): {rel}" for reason in sorted(found))
    return failures


def _qt_symbol(symbol: str) -> bool:
    """Whether a C++ symbol name belongs to Qt's public API (Q classes, q functions)."""

    match = _MANGLED_FIRST_NAME.match(symbol)
    if match is None:
        return False
    start = match.end()
    name = symbol[start:start + int(match.group(1))]
    return re.fullmatch(r"[Qq][A-Z][A-Za-z0-9]*", name) is not None


def _text_lines(rel: Path, text: str) -> set[str]:
    lines = {line.strip() for line in text.splitlines()}
    if rel.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return lines
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lines.update(line.strip() for line in node.value.splitlines())
    return lines


def _comments(rel: Path, text: str) -> list[str]:
    """The comment text of a code file, line by line; all lines of any other file."""

    if rel.suffix not in _HASH_COMMENT | _SLASH_COMMENT:
        return text.splitlines()
    comments: list[str] = []
    in_block = False
    for line in text.splitlines():
        if rel.suffix in _HASH_COMMENT:
            if "#" in line:
                comments.append(line[line.index("#") + 1:])
            continue
        if in_block:
            end = line.find("*/")
            comments.append(line if end < 0 else line[:end])
            in_block = end < 0
            continue
        starts = [index for index in (line.find("//"), line.find("/*")) if index >= 0]
        if rel.suffix == ".S" and "@" in line:
            starts.append(line.index("@"))
        if starts:
            start = min(starts)
            rest = line[start + 1:]
            comments.append(rest)
            in_block = line.startswith("/*", start) and "*/" not in rest[1:]
    return comments


# Programs and libraries of a station: below bin/, lib/ and their usr/ and
# sbin/ siblings of a firmware's system root. A path of the project names no
# firmware root.
_STATION_PROGRAM_PATH = re.compile(r"(?:^|/)(?:usr/)?(?:s?bin|lib)(?:/|$)")
_FIRMWARE_ROOT = re.compile(r"rootfs|fwpatch|firmware", re.I)
_MASKED_GLOB = re.compile(r"\w[?*]\w")
# Calls that keep a path a path, so a station program read through a variable is found.
_PATH_WRAPPERS = {"Path", "list", "sorted", "next", "iter", "tuple", "str"}
_PATH_METHODS = {"glob", "rglob", "resolve", "joinpath", "with_name", "with_suffix", "absolute", "expanduser"}


def _strongest(kinds: set[str | None]) -> str | None:
    return next((name for name in ("data", "path", "root") if name in kinds), None)


def _bytes_pattern(node: ast.AST) -> bool:
    """A bytes literal, or a text encoded to bytes, as a search pattern is written."""

    if isinstance(node, ast.Constant):
        return isinstance(node.value, bytes)
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "encode"
            and isinstance(node.func.value, ast.Constant | ast.JoinedStr))


def _path_literal(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _station_reads(text: str, *, inputs: bool) -> set[str]:
    """Reads of station programs in Python and searches for strings in what was read."""

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    names_of: dict[str, str] = {}  # variable -> "root", "path", "data" or "bytes"
    found: set[str] = set()

    def strings(node: ast.AST) -> list[str]:
        return [item.value for item in ast.walk(node) if isinstance(item, ast.Constant) and isinstance(item.value, str)]

    def identifiers(node: ast.AST) -> list[str]:
        return [item.id if isinstance(item, ast.Name) else item.attr
                for item in ast.walk(node) if isinstance(item, ast.Name | ast.Attribute)]

    def kind(node: ast.AST) -> str | None:
        """'root' for a firmware root, 'path' for a station program in it, 'data' for what it reads."""
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in (
                "read_bytes", "read_text", "open"):
            return "data" if kind(node.func.value) == "path" else None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open" and node.args:
            return "data" if kind(node.args[0]) == "path" else None
        if isinstance(node, ast.Name):
            return names_of.get(node.id)
        if isinstance(node, ast.IfExp):
            return _strongest({kind(node.body), kind(node.orelse)})
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            # os.environ.get(name, default): the default names the path.
            return _strongest({kind(arg) for arg in node.args} - {"data"})
        if isinstance(node, ast.Subscript | ast.Starred):
            return kind(node.value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _PATH_WRAPPERS:
            inner = {kind(arg) for arg in node.args}
            return _strongest(inner)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _PATH_METHODS:
            return kind(node.func.value)
        if isinstance(node, ast.Attribute) and node.attr in ("parent", "parents"):
            return kind(node.value)
        if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)) and not _path_literal(node):
            return None
        sides = [kind(side) for side in (getattr(node, "left", None), getattr(node, "right", None)) if side]
        if "path" in sides:
            return "path"
        words = strings(node)
        rooted = "root" in sides or any(_FIRMWARE_ROOT.search(word) for word in words + identifiers(node))
        if inputs and (("usr" in words and {"bin", "sbin", "lib"}.intersection(words))
                       or any(re.match(r"/?usr/(?:s?bin|lib)(?:/|$)", word) for word in words)):
            return "path"
        if rooted and any(_STATION_PROGRAM_PATH.search(word) for word in words):
            return "path"
        return "root" if rooted else None

    for _round in range(3):
        for node in ast.walk(tree):
            targets: list[ast.AST] = []
            value = None
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
                targets, value = [node.target], node.value
            elif isinstance(node, ast.For | ast.comprehension):
                targets, value = [node.target], node.iter
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                targets, value = [node.optional_vars], node.context_expr
            if value is None:
                continue
            found_kind = "bytes" if _bytes_pattern(value) or (
                isinstance(value, ast.Tuple | ast.List | ast.Set) and value.elts
                and all(_bytes_pattern(item) for item in value.elts)) else kind(value)
            if found_kind is None:
                continue
            for target in targets:
                for name in ast.walk(target):
                    if isinstance(name, ast.Name):
                        names_of[name.id] = "data" if names_of.get(name.id) == "data" else found_kind
    for node in ast.walk(tree):
        if (inputs and isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
                and _EXTERNAL_INPUT.search("".join(strings(node)))):
            found.add("external test input")
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in ("glob", "rglob") and node.args:
                pattern = node.args[0]
                if (isinstance(pattern, ast.Constant) and isinstance(pattern.value, str)
                        and _MASKED_GLOB.search(pattern.value) and kind(func.value) in ("path", "root")):
                    found.add("masked name of a station program")
            if isinstance(func, ast.Attribute) and func.attr in ("read_bytes", "open") and kind(func.value) == "path":
                found.add("reads a station program's bytes")
            if isinstance(func, ast.Name) and func.id == "open" and node.args and kind(node.args[0]) == "path":
                found.add("reads a station program's bytes")
        if isinstance(node, ast.Compare) and any(isinstance(op, ast.In | ast.NotIn) for op in node.ops):
            left = node.left
            if ((_bytes_pattern(left) or isinstance(left, ast.Name) and names_of.get(left.id) == "bytes")
                    and any(kind(item) == "data" for item in node.comparators)):
                found.add("search for strings inside a program")
    return found


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _normalized_text(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _extension_counts(paths: list[Path]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for path in paths:
        counts[path.suffix or "[none]"] += 1
    return counts


if __name__ == "__main__":
    sys.exit(main())

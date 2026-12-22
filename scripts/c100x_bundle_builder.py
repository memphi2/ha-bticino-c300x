"""One bounded updater entry for the isolated C100X disk adapter.

Fixed text members avoid archive path interpretation and codecs absent from the
original firmware. Extraction never installs or restarts the GUI by itself.
"""

import re
import tempfile
from hashlib import sha256
from pathlib import Path

from c100x_qml_builder import ROOT
from c100x_qml_builder import build as build_qml

MEMBER = "device_agent/qml/c100x_bundle.sh"
SCRIPTS = ("c100x_display.sh", "c100x_hooks.awk")
MAX_PAYLOAD_BYTES = 2 * 1024 * 1024
HEADER = '''#!/bin/sh
set -eu
umask 077
ACTION=${1:-status}
case "$ACTION" in prepare|status|restore|recover|boot-confirm) ;; *) exit 1 ;; esac
WORK=$(mktemp -d "${TMPDIR:-/tmp}/c100x-payload.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$WORK/source" "$WORK/source/js" "$WORK/source/hooks"
'''
FOOTER = '''
export C100X_PAYLOAD_GENERATION={generation}
export C100X_SOURCE_DIR="$WORK/source"
export C100X_HOOKS_AWK="$WORK/c100x_hooks.awk"
sh "$WORK/c100x_display.sh" "$ACTION"
'''


def _member(name: str, data: bytes) -> bytes:
    if not re.fullmatch(r"(?:source/)?(?:(?:js|hooks)/)?[A-Za-z0-9_.]+", name):
        raise ValueError("Unsafe C100X payload member")
    if not data.endswith(b"\n") or b"\0" in data:
        raise ValueError("C100X payload requires newline-terminated text")
    digest = sha256(data).hexdigest()
    delimiter = "C100X_" + digest
    if delimiter.encode() in data.splitlines():
        raise ValueError("C100X payload delimiter collision")
    return (
        f'cat > "$WORK/{name}" <<\'{delimiter}\'\n'.encode() + data
        + f'{delimiter}\n[ "$(sha256sum "$WORK/{name}" | awk \'{{print $1}}\')" = "{digest}" ]\n'.encode()
    )


def build(destination: Path, *, root: Path = ROOT) -> Path:
    """Build from a dedicated fresh tree; preserve all unrelated staging paths."""
    with tempfile.TemporaryDirectory(prefix="c100x-bundle-") as directory:
        source = Path(directory) / "qml"
        build_qml(source, root / "device_qml")
        content = bytearray(HEADER.encode())
        for name in SCRIPTS:
            content.extend(_member(name, (root / "native_agent/scripts" / name).read_bytes()))
        # Only new pages need the sources.
        content.extend(b'if [ "$ACTION" = prepare ]; then\n')
        for path in sorted(source.rglob("*")):
            if path.is_file():
                content.extend(_member("source/" + path.relative_to(source).as_posix(), path.read_bytes()))
        content.extend(b"fi\n")
        # The generation this payload installs, so status can tell an older adapter.
        generation = sha256((source / "SHA256SUMS").read_bytes()).hexdigest()
        content.extend(FOOTER.format(generation=generation).encode())
    if len(content) > MAX_PAYLOAD_BYTES:
        raise ValueError("C100X payload exceeds bounded delivery size")
    if destination.is_symlink():
        raise ValueError("C100X payload output must not be a symlink")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    destination.chmod(0o700)
    return destination

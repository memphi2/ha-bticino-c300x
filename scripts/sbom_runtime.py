"""Direct runtime dependency inventory derived from the packaged sources.

Installed HA/device dependency versions are deliberately not inferred from the
build environment. External packages are not part of the release archive.
"""

from __future__ import annotations

import ast
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

_PYTHON_PACKAGES = {
    "PIL": False,
    "aiohasupervisor": True,
    "aiohttp": False,
    "av": True,
    "homeassistant": False,
    "asyncssh": True,
    "probatio": False,
    "propcache": False,
    "webrtc_models": False,
}
_PYTHON_DISTRIBUTIONS = {"PIL": "pillow", "webrtc_models": "webrtc-models"}
_ROOT_ID = "SPDXRef-Package-ha-bticino-c300x"
NATIVE_AGENT_FILE = "device_agent/armhf/c300x-agent-native"
# The agent holds a few libgcc routines under GPL 3 with the runtime exception;
# its embedded preload libraries carry glibc's crti.o and crtn.o (LGPL 2.1 or
# later, with glibc's linking exception), as NOTICE says.
NATIVE_AGENT_LICENSE = "Apache-2.0 AND GPL-3.0-or-later WITH GCC-exception-3.1 AND LGPL-2.1-or-later"
PANEL_FILE = "device_agent/c300x-panel"
# The panel holds LVGL, its Montserrat and Font Awesome glyphs, TJpgDec and a
# few libgcc routines; device_agent/PANEL_NOTICES carries their texts.
PANEL_LICENSE = (
    "Apache-2.0 AND MIT AND OFL-1.1 AND LicenseRef-TJpgDec AND GPL-3.0-or-later WITH GCC-exception-3.1"
)
TJPGD_LICENSE_INFO = {
    "licenseId": "LicenseRef-TJpgDec",
    "name": "TJpgDec licence",
    # Verbatim src/libs/tjpgd/LICENSE.txt of the pinned LVGL release.
    "extractedText": (
        '/*----------------------------------------------------------------------------/\n'
        '/ TJpgDec - Tiny JPEG Decompressor R0.03                      (C)ChaN, 2021\n'
        '/-----------------------------------------------------------------------------/\n'
        '/ The TJpgDec is a generic JPEG decompressor module for tiny embedded systems.\n'
        '/ This is a free software that opened for education, research and commercial\n'
        '/  developments under license policy of following terms.\n'
        '/\n'
        '/  Copyright (C) 2021, ChaN, all right reserved.\n'
        '/\n'
        '/ * The TJpgDec module is a free software and there is NO WARRANTY.\n'
        '/ * No restriction on use. You can use, modify and redistribute it for\n'
        '/   personal, non-profit or commercial products UNDER YOUR RESPONSIBILITY.\n'
        '/ * Redistributions of source code must retain the above copyright notice.\n'
        '/\n'
        '/-----------------------------------------------------------------------------/\n'
    ),
    "seeAlsos": ["http://elm-chan.org/fsw/tjpgd/00index.html"],
}
WLAN_ID = "SPDXRef-Package-wlan-filter"
WLAN_LICENSE = "GPL-2.0-only"


def runtime_inventory(
    archive: zipfile.ZipFile,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    imports: set[str] = set()
    asyncssh_version: str | None = None
    for name in sorted(archive.namelist()):
        if not name.endswith(".py"):
            continue
        tree = ast.parse(archive.read(name), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                imports.add(node.module.split(".")[0])
            if (
                name == "device_installer.py"
                and isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name)
                    and target.id == "_REQUIRED_ASYNCSSH_VERSION"
                    for target in node.targets
                )
            ):
                value = ast.literal_eval(node.value)
                if isinstance(value, str):
                    asyncssh_version = value
    external = imports - sys.stdlib_module_names
    unknown = external - _PYTHON_PACKAGES.keys()
    if unknown:
        raise ValueError(
            f"unmapped runtime imports in release: {', '.join(sorted(unknown))}"
        )
    if "asyncssh" in external and not asyncssh_version:
        raise ValueError("packaged SSH installer does not declare its AsyncSSH version")

    packages: list[dict[str, Any]] = []
    relationships: list[dict[str, str]] = []
    for name in sorted(external):
        distribution = _PYTHON_DISTRIBUTIONS.get(name, name)
        package_id = f"SPDXRef-Runtime-Python-{distribution}"
        version = asyncssh_version if name == "asyncssh" else None
        comment = (
            "Optional SSH install/repair dependency, installed through Home Assistant on demand; not bundled."
            if name == "asyncssh"
            else "External Home Assistant runtime dependency; installed version not observed; not bundled."
        )
        package = _external_package(package_id, distribution, comment)
        if version:
            package["versionInfo"] = version
        package["externalRefs"] = [
            {
                "referenceCategory": "PACKAGE-MANAGER",
                "referenceType": "purl",
                "referenceLocator": f"pkg:pypi/{distribution}"
                + (f"@{version}" if version else ""),
            }
        ]
        packages.append(package)
        relationships.append(_dependency(_ROOT_ID, package_id, _PYTHON_PACKAGES[name]))

    if {"announcements.py", "ring_capture.py"}.intersection(archive.namelist()):
        ffmpeg_id = "SPDXRef-Runtime-FFmpeg"
        packages.append(_external_package(
            ffmpeg_id, "ffmpeg",
            "External executable used by Home Assistant for recordings and speaker audio; not bundled.",
        ))
        relationships.append(_dependency(_ROOT_ID, ffmpeg_id, True))

    if any(name.startswith("wlan_filter/") for name in archive.namelist()):
        wlan = _external_package(WLAN_ID, "wlan_filter", "Separate kernel modules and corresponding source.")
        wlan["licenseDeclared"] = wlan["licenseConcluded"] = WLAN_LICENSE
        wlan["copyrightText"] = "Copyright 2026 ha-bticino-c300x contributors"
        packages.append(wlan)
        relationships.append({
            "spdxElementId": _ROOT_ID, "relationshipType": "CONTAINS", "relatedSpdxElement": WLAN_ID,
        })

    if PANEL_FILE in archive.namelist():
        panel_id = "SPDXRef-Smart-Home-Panel"
        panel = _external_package(
            panel_id, "c300x-panel",
            "Project Smart Home panel with LVGL; notices in device_agent/PANEL_NOTICES; "
            "the station's C library is not bundled.",
        )
        panel["licenseDeclared"] = PANEL_LICENSE
        panel["packageFileName"] = PANEL_FILE
        packages.append(panel)
        pins = json.loads((Path(__file__).resolve().parents[1] / "panel/build-lock.json").read_text())["lvgl"]
        lvgl = _external_package(
            "SPDXRef-LVGL", "LVGL",
            "Core and drivers under MIT; bundled fonts and JPEG decoder covered by PANEL_NOTICES.",
        )
        lvgl.update({
            "versionInfo": pins["tag"].removeprefix("v"),
            "downloadLocation": f"{pins['url']}/archive/{pins['commit']}.tar.gz",
            "licenseDeclared": "MIT",
            "externalRefs": [{
                "referenceCategory": "PACKAGE-MANAGER", "referenceType": "purl",
                "referenceLocator": f"pkg:github/lvgl/lvgl@{pins['tag']}",
            }],
        })
        packages.append(lvgl)
        relationships.append({
            "spdxElementId": panel_id, "relationshipType": "STATIC_LINK", "relatedSpdxElement": lvgl["SPDXID"],
        })
        relationships.append({
            "spdxElementId": _ROOT_ID, "relationshipType": "CONTAINS", "relatedSpdxElement": panel_id,
        })

    native_file = NATIVE_AGENT_FILE
    if native_file in archive.namelist():
        native_id = "SPDXRef-Native-Agent"
        native = _external_package(
            native_id,
            "c300x-agent-native",
            "Project native agent included in the archive; external device libraries are not bundled.",
        )
        native["licenseDeclared"] = NATIVE_AGENT_LICENSE
        native["packageFileName"] = native_file
        if "device_agent/bundle.json" in archive.namelist():
            version = json.loads(archive.read("device_agent/bundle.json")).get(
                "agent_version"
            )
            if isinstance(version, str):
                native["versionInfo"] = version
        packages.append(native)
        relationships.append(
            {
                "spdxElementId": _ROOT_ID,
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": native_id,
            }
        )
        for name, sonames, optional in (
            (
                "glibc",
                "libc.so.6, libpthread.so.0, libdl.so.2, ld-linux-armhf.so.3",
                False,
            ),
            ("libsrtp", "libsrtp.so.1", True),
            ("speex", "libspeex.so.1", True),
            ("curl", "libcurl.so.4", True),
            ("gnutls", "libgnutls.so.30", True),
            ("expat", "libexpat.so.1", True),
            ("zlib", "libz.so.1", True),
        ):
            package_id = f"SPDXRef-Runtime-Native-{name}"
            packages.append(
                _external_package(
                    package_id,
                    name,
                    f"Device-provided runtime library ({sonames}); installed version not observed; not bundled.",
                )
            )
            relationships.append(_dependency(native_id, package_id, optional))
    return packages, relationships


def _external_package(package_id: str, name: str, comment: str) -> dict[str, Any]:
    return {
        "SPDXID": package_id,
        "name": name,
        "downloadLocation": "NOASSERTION",
        "filesAnalyzed": False,
        "licenseConcluded": "NOASSERTION",
        "licenseDeclared": "NOASSERTION",
        "copyrightText": "NOASSERTION",
        "comment": comment,
    }


def _dependency(parent: str, dependency: str, optional: bool) -> dict[str, str]:
    if optional:
        return {
            "spdxElementId": dependency,
            "relationshipType": "OPTIONAL_DEPENDENCY_OF",
            "relatedSpdxElement": parent,
        }
    return {
        "spdxElementId": parent,
        "relationshipType": "DEPENDS_ON",
        "relatedSpdxElement": dependency,
    }

#!/usr/bin/env python3
"""The Smart Home panel in the release package: its executable and its notices.

The executable must have the digest of panel/build-lock.json. PANEL_NOTICES is
generated from the pinned LVGL tree, so every licence text it carries is the
one of the code that was compiled into the panel.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import panel_build_lock

ROOT = Path(__file__).resolve().parents[1]
BINARY_MEMBER = panel_build_lock.BINARY_MEMBER
NOTICES_MEMBER = "device_agent/PANEL_NOTICES"
MEMBERS = (BINARY_MEMBER, NOTICES_MEMBER)
BINARY_MODE = 0o755
NOTICES_MODE = 0o644

FONT_LICENCES = "scripts/generators/built_in_font/font_license"
LVGL_LICENCE = "LICENCE.txt"
MONTSERRAT_LICENCE = f"{FONT_LICENCES}/Montserrat/OFL.txt"
FONT_AWESOME_LICENCE = f"{FONT_LICENCES}/FontAwesome5/LICENSE.txt"
TJPGD_LICENCE = "src/libs/tjpgd/LICENSE.txt"
EASING_SOURCE = "src/misc/lv_math.c"
EASING_MARK = " * cubic-bezier Reference:"
# The libraries below LVGL's src/libs/ the panel may compile, with the file of
# their own licence; None for LVGL's own code under LICENCE.txt.
LVGL_LIBS = {"rle": None, "tjpgd": TJPGD_LICENCE}
# LVGL code under another licence that lv_conf.h must keep out of the panel:
# the TLSF allocator and the printf of src/stdlib/builtin, and the OS layers.
REQUIRED_CONFIG = (
    ("LV_USE_STDLIB_MALLOC", "LV_STDLIB_CLIB"),
    ("LV_USE_STDLIB_STRING", "LV_STDLIB_CLIB"),
    ("LV_USE_STDLIB_SPRINTF", "LV_STDLIB_CLIB"),
)
FORBIDDEN_CONFIG = ("LV_USE_OS", "LV_USE_TEST", "LV_USE_LODEPNG", "LV_USE_FREETYPE", "LV_USE_THORVG")
# The libgcc routines the linker takes into the executable.
LIBGCC_ROUTINES = "__udivsi3, __divsi3, __aeabi_ldivmod and __udivmoddi4"


def compiled_components(root: Path = ROOT) -> tuple[list[str], list[int]]:
    """The src/libs libraries and the Montserrat sizes panel/Makefile compiles."""
    makefile = (root / "panel/Makefile").read_text(encoding="utf-8")
    sources = makefile.split("\nSRC :=", 1)[-1].split("\nHOST_OBJ", 1)[0]
    libs = sorted(set(re.findall(r"\bsrc/libs/(\w+)", sources)))
    sizes_match = re.search(r"\$\(foreach size,([\d ]+),src/font/lv_font_montserrat_", sources)
    if sizes_match is None:
        raise ValueError("panel/Makefile names no Montserrat sizes")
    return libs, sorted(int(size) for size in sizes_match.group(1).split())


def _check_config(root: Path) -> None:
    config = (root / "panel/lv_conf.h").read_text(encoding="utf-8")
    for name, value in REQUIRED_CONFIG:
        if not re.search(rf"^#define\s+{name}\s+{value}\s*$", config, re.M):
            raise ValueError(f"panel/lv_conf.h must set {name} {value}: the built-in one needs its own notice")
    for name in FORBIDDEN_CONFIG:
        if re.search(rf"^#define\s+{name}\b", config, re.M):
            raise ValueError(f"panel/lv_conf.h sets {name}: that code needs its own notice")


def _read(lvgl: Path, relative: str) -> str:
    try:
        text = (lvgl / relative).read_text(encoding="utf-8")
    except OSError as err:
        raise ValueError(f"Missing panel notice: {relative}") from err
    if not text.strip():
        raise ValueError(f"Empty panel notice: {relative}")
    return text.rstrip() + "\n"


def _easing_notice(lvgl: Path) -> str:
    source = _read(lvgl, EASING_SOURCE)
    start = source.find(EASING_MARK)
    if start < 0 or "/*" not in source[:start] or "*/" not in source[start:]:
        raise ValueError("Missing cubic Bezier notice")
    notice = source[source.rindex("/*", 0, start):source.index("*/", start) + 2]
    if "Copyright" not in notice or "Permission is hereby granted" not in notice:
        raise ValueError("Missing cubic Bezier notice")
    return notice + "\n"


def panel_notices(lvgl: Path, lock: dict[str, Any], *, root: Path = ROOT) -> str:
    """Every notice of code compiled into the panel, read from its build inputs."""
    _check_config(root)
    libs, sizes = compiled_components(root)
    unknown = [name for name in libs if name not in LVGL_LIBS]
    if unknown:
        raise ValueError(f"panel compiles LVGL libraries without a notice: {', '.join(unknown)}")
    pins = lock["lvgl"]
    compiler = lock["toolchain"]["cc"]
    texts = [
        ("LVGL", LVGL_LICENCE, _read(lvgl, LVGL_LICENCE)),
        ("Montserrat", MONTSERRAT_LICENCE, _read(lvgl, MONTSERRAT_LICENCE)),
        ("Font Awesome 5 Free", FONT_AWESOME_LICENCE, _read(lvgl, FONT_AWESOME_LICENCE)),
    ]
    texts += [(f"LVGL src/libs/{name}", path, _read(lvgl, path)) for name in libs if (path := LVGL_LIBS[name])]
    texts.append(("Cubic Bezier easing", EASING_SOURCE, _easing_notice(lvgl)))
    header = f"""Smart Home panel (device_agent/c300x-panel)

The panel executable is built from panel/ of the BTicino C300X Home Assistant
Integration project (Apache License, Version 2.0) and LVGL {pins['tag']}
({pins['url']}, commit {pins['commit']}).
Apart from the project's own code it contains:

- LVGL, MIT licence, Copyright (c) 2025 LVGL Kft: its core, the software
  renderer and the evdev input driver.
- LVGL's built-in Montserrat fonts in the sizes {', '.join(map(str, sizes))} px. Their glyphs
  come from the Montserrat font (Copyright 2011 The Montserrat Project
  Authors, SIL Open Font License 1.1) and from the Font Awesome 5 Free fonts
  (Fonticons, Inc., fonts under the SIL Open Font License 1.1).
- TJpgDec R0.03, the JPEG decoder of LVGL's src/libs/tjpgd, (C) ChaN, 2021.
- The cubic Bezier easing of LVGL's {EASING_SOURCE}, MIT licence,
  Copyright (c) 2014 Gaëtan Renaudeau.
- The libgcc integer division routines {LIBGCC_ROUTINES}
  of GCC, from the cross compiler {compiler}.
  They are under the GNU General Public License version 3 or later with the
  GCC Runtime Library Exception, version 3.1, which permits distributing a
  program compiled with GCC that contains them under terms of the
  distributor's choice. Their source is that of GCC (https://gcc.gnu.org/).

The executable is linked dynamically to the station's own libc.so.6, libm.so.6,
libdl.so.2 and ld-linux-armhf.so.3 (GNU C Library, LGPL 2.1 or later). These are neither
shipped nor changed. On displays with calibrated touch the panel also loads
the station's existing tslib at runtime. No copy of tslib is distributed.

The licence texts follow, as LVGL {pins['tag']} carries them.
"""
    parts = [header]
    for name, path, text in texts:
        parts.append(f"{'=' * 78}\n{name} ({path} of LVGL {pins['tag']})\n{'=' * 78}\n\n{text}")
    return "\n".join(parts)


def approved(binary: bytes) -> bool:
    """Whether the build lock approves this executable."""
    try:
        panel_build_lock.validate_binary(binary, root=ROOT)
    except ValueError:
        return False
    return True


def verified_files(binary: bytes | None = None, *, lvgl: Path | None = None) -> dict[str, bytes]:
    """The panel files of the package: an executable the lock approves and its notices."""
    if binary is None:
        path = panel_build_lock.default_binary(ROOT)
        try:
            binary = path.read_bytes()
        except OSError as err:
            raise ValueError(f"Missing panel executable {path}: build it with make -C panel lvgl && C300X_DEVICE_SYSROOT=<1.7.19 root file system> make -C panel armhf-check") from err
    lock = panel_build_lock.validate_binary(binary, root=ROOT)
    lvgl = lvgl or panel_build_lock.default_lvgl()
    if panel_build_lock.lvgl_commit(lvgl) != lock["lvgl"]["commit"]:
        raise ValueError("the LVGL checkout for the panel notices is not the pinned release")
    return {BINARY_MEMBER: binary, NOTICES_MEMBER: panel_notices(lvgl, lock, root=ROOT).encode("utf-8")}


def stage(component_dir: Path, files: dict[str, bytes]) -> None:
    """Write the panel executable and its notices into a package tree."""
    if set(files) != set(MEMBERS) or not all(files.values()):
        raise ValueError("the panel executable or its notices are missing")
    for member, mode in ((BINARY_MEMBER, BINARY_MODE), (NOTICES_MEMBER, NOTICES_MODE)):
        target = component_dir / member
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files[member])
        target.chmod(mode)


if __name__ == "__main__":
    import sys

    stage(Path(sys.argv[1]), verified_files())

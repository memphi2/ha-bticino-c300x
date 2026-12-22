"""The notice the package ships for the native agent stays true to its build."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_notice_describes_the_agent_link_the_makefile_does():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    makefile = (ROOT / "native_agent" / "Makefile").read_text(encoding="utf-8")

    # No glibc start-up file: the project's own entry point replaces it.
    assert "-nostartfiles" in makefile
    assert "arm_start.o" in makefile
    assert (ROOT / "native_agent" / "src" / "arm_start.S").is_file()
    assert "-nostartfiles" in notice and "native_agent/src/arm_start.S" in notice

    # The station's own C library is linked dynamically and not shipped.
    assert "-l:libc.so.6" in makefile
    assert "linked dynamically" in notice and "neither shipped" in notice

    # What is statically included from outside, and under which terms.
    assert "libgcc" in notice and "GCC Runtime Library Exception 3.1" in notice




def test_notice_names_the_start_up_stubs_of_every_embedded_preload_library():
    notice = " ".join((ROOT / "NOTICE").read_text(encoding="utf-8").split())
    legal = " ".join((ROOT / "docs" / "legal.md").read_text(encoding="utf-8").split())
    makefile = (ROOT / "native_agent" / "Makefile").read_text(encoding="utf-8")

    # Every library the executable carries by .incbin is linked as an ordinary shared
    # library, with the compiler's start-up files, unlike the agent's own program.
    agent = ROOT / "native_agent"
    blobs = sorted(path for path in agent.rglob("*_blob.S") if ".incbin" in path.read_text())
    assert len(blobs) == 3
    for blob in blobs:
        source = blob.with_name(blob.name.replace("_blob.S", ".c")).relative_to(ROOT).as_posix()
        assert (ROOT / source).is_file(), source
        rule = re.search(r"^\S+: " + re.escape(source.removeprefix("native_agent/")) + r" .*\n\t(.*)$",
                         makefile, re.M)
        assert rule and "-shared" in rule.group(1) and "-nostartfiles" not in rule.group(1), source
        assert source in notice and source in legal, source
    for stub in ("crti.o", "crtn.o", "crtbeginS.o", "crtendS.o"):
        assert stub in notice and stub in legal, stub


def _panel_notice() -> str:
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    start = notice.index("Smart Home panel (device_agent/c300x-panel)")
    return " ".join(notice[start:].split())


def test_notice_describes_what_the_panel_executable_contains():
    notice = _panel_notice()
    makefile = (ROOT / "panel" / "Makefile").read_text(encoding="utf-8")

    for name in ("LVGL Kft", "Gaëtan Renaudeau", "Montserrat", "Font Awesome", "TJpgDec", "libgcc",
                 "GCC Runtime Library Exception 3.1", "device_agent/PANEL_NOTICES", "panel/build-lock.json"):
        assert name in notice, name
    commit = re.search(r"^LVGL_COMMIT := (\w+)$", makefile, re.M).group(1)
    tag = re.search(r"^LVGL_TAG := (\S+)$", makefile, re.M).group(1)
    assert commit in notice and f"tag {tag}" in notice

    # The LVGL libraries the Makefile compiles and the fonts it builds are the ones named.
    sources = makefile.split("\nSRC :=", 1)[1].split("\nHOST_OBJ", 1)[0]
    assert sorted(set(re.findall(r"\bsrc/libs/(\w+)", sources))) == ["rle", "tjpgd"]
    assert "src/libs/tjpgd" in notice
    sizes = re.search(r"\$\(foreach size,([\d ]+),src/font/lv_font_montserrat_", sources).group(1).split()
    named = re.search(r"Montserrat fonts in the sizes ([\d, and]+) px", notice).group(1)
    assert re.findall(r"\d+", named) == sizes

    # The station's own C library is linked dynamically and not shipped.
    legal = (ROOT / "docs/legal.md").read_text().split("## Smart Home panel build inputs")[1]
    readme = (ROOT / "panel/README.md").read_text()
    for library in ("libc.so.6", "libm.so.6", "libdl.so.2", "ld-linux-armhf.so.3"):
        assert library in legal
        if library.startswith("lib"):
            assert library.split(".")[0] in readme
        assert f"-l:{library}" in makefile and library in notice
    assert "-nostartfiles" in makefile and "panel/arm_start.S" in notice
    assert "neither shipped nor changed" in notice


def test_notice_names_every_module_ported_with_the_panel():
    notice = _panel_notice()
    origin = notice[notice.index("Origin of the Smart Home panel"):]
    assert "sister project ha-bticino-c3x2" in origin and "Apache License, Version 2.0" in origin
    # "from its panel_flow" names the sister project's module, not one of ours.
    named = set(re.findall(r"\b(smart_home|panel_\w+|config_flow_panel_\w+)\b", origin)) - {"panel_flow"}
    component = ROOT / "custom_components" / "bticino_c300x"
    for name in named:
        assert (component / f"{name}.py").is_file(), name
    # Modules written for this project only.
    own = {"panel_agent", "panel_upgrade", "panel_timers", "panel_voice"}
    present = {path.stem for path in component.glob("panel_*.py")} | {"smart_home"}
    present |= {path.stem for path in component.glob("config_flow_panel_*.py")}
    assert present - own == named
    for script in re.findall(r"\b([\w-]+\.js)\b", origin):
        assert (component / "frontend" / script).is_file(), script
    assert "c300x-pages.js" in origin and "together with their tests" in origin
    assert "config_flow_panel" in origin and (component / "config_flow_panel.py").is_file()
    # The ported portions keep the sister project's copyright notice.
    assert "Copyright 2026 contributors to the ha-bticino-c3x2 project" in origin


def test_the_copyright_holder_is_the_project_not_a_trademark():
    """The holder is the project's contributors; BTicino is only a name used for compatibility."""
    import subprocess

    root = Path(__file__).resolve().parents[1]
    tracked = subprocess.run(["git", "-C", str(root), "grep", "-l", "C300X contributors", "--", ":!tests/"],
                             capture_output=True, text=True).stdout.split()
    for rel in tracked:
        text = (root / rel).read_text(encoding="utf-8")
        assert "BTicino C300X contributors" not in text, rel
    assert "Copyright 2026 ha-bticino-c300x contributors" in (root / "NOTICE").read_text(encoding="utf-8")


def test_legal_page_names_both_font_licences_of_the_panel_pictures():
    """The panel pictures show Montserrat text and Font Awesome symbols."""

    text = " ".join((ROOT / "docs/legal.md").read_text(encoding="utf-8").split())
    start = text.index("The `panel-*-en` images")
    item = text[start:text.index("- ", start)]
    assert "Montserrat" in item and "Font Awesome 5 Free" in item


def test_notice_names_every_station_library_the_panel_loads_at_run_time():
    """A library the panel opens with dlopen comes from the station and is named as such."""

    notice = " ".join(_panel_notice().split())
    sources = "".join(path.read_text(encoding="utf-8") for path in sorted((ROOT / "panel").glob("*.[ch]")))
    libraries = set(re.findall(r'dlopen\("[^"]*/(lib[\w.+-]+\.so[\w.]*)"', sources))
    assert libraries
    for library in libraries:
        assert library in notice, library

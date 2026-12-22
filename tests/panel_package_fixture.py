"""A synthetic panel checkout, LVGL tree, build lock and local build output."""

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EASING = (
    "int a;\n/**\n * cubic-bezier Reference:\n *\n * Copyright (c) 2014 Example Author\n *\n"
    " * Permission is hereby granted, free of charge, to any person\n */\nint b;\n"
)


def lvgl_tree(path: Path) -> Path:
    fonts = path / "scripts/generators/built_in_font/font_license"
    for name, text in {
        "LICENCE.txt": "MIT licence\nCopyright (c) 2025 Example LVGL owner\n",
        "src/libs/tjpgd/LICENSE.txt": "TJpgDec example licence\n",
        "src/misc/lv_math.c": EASING,
    }.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text, encoding="utf-8")
    for name, text in {"Montserrat/OFL.txt": "Montserrat example licence\n",
                       "FontAwesome5/LICENSE.txt": "Font Awesome example licence\n"}.items():
        (fonts / name).parent.mkdir(parents=True, exist_ok=True)
        (fonts / name).write_text(text, encoding="utf-8")
    return path


def panel_checkout(tmp_path, monkeypatch, binary=b"\x7fELF\x01\x01 synthetic panel"):
    import panel_build_lock
    import panel_package

    root = tmp_path / "panel-checkout"
    (root / "panel").mkdir(parents=True)
    for name in ("Makefile", "lv_conf.h"):
        shutil.copyfile(ROOT / "panel" / name, root / "panel" / name)
    (root / "panel/main.c").write_text("int main(void) { return 0; }\n")
    lvgl = lvgl_tree(tmp_path / "lvgl")
    pins = panel_build_lock.makefile_pins(root)
    lock = {"schema": 1, "lvgl": {"url": panel_build_lock.LVGL_URL, **pins},
            "toolchain": {"target": "arm-linux-gnueabihf", "cc": "example-gcc 1.0", "ld": "example-ld 1.0"},
            "inputs_sha256": panel_build_lock.input_digest(root),
            "binary_sha256": hashlib.sha256(binary).hexdigest(), "binary_size": len(binary)}
    (root / panel_build_lock.LOCK_PATH).write_text(json.dumps(lock), encoding="utf-8")
    monkeypatch.setattr(panel_package, "ROOT", root)
    monkeypatch.setattr(panel_build_lock, "lvgl_commit", lambda _path: pins["commit"])
    monkeypatch.setenv("C300X_PANEL_CACHE", str(tmp_path / "panel-cache"))
    monkeypatch.setenv("C300X_PANEL_LVGL", str(lvgl))
    built = panel_build_lock.default_binary(root)
    built.parent.mkdir(parents=True)
    built.write_bytes(binary)
    return root, binary

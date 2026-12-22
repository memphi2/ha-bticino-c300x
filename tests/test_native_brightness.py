"""Exercise the native handler only on private fixture files."""

import json
import subprocess
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.fixture
def brightness(tmp_path):
    root = tmp_path
    binary = root / "probe"
    src = NATIVE / "src"
    subprocess.run([
        "cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", f'-DC300X_PANEL_ROOT="{root}"',
        f'-DC300X_DEVICE_CPUINFO="{root}/cpuinfo"',
        "-I", src, NATIVE / "test/brightness_test.c", src / "brightness.c",
        src / "device_profile.c", src / "json_util.c", src / "json_parse.c", "-o", binary,
    ], check=True)

    def invoke(firmware, body="", screen=1, model=0):
        result = subprocess.check_output([binary, str(model), firmware, str(screen), body], text=True)
        status, response = result.split(" ", 1)
        return int(status), json.loads(response)

    return root, invoke


@pytest.mark.parametrize("firmware", ["2.0.2", "3.0.6"])
@pytest.mark.parametrize("revision", ["0003", "10004"])
def test_panel_only(brightness, firmware, revision):
    root, invoke = brightness
    panel, keys = root / "backlight", root / "i2c_kb_touch-bl"
    if revision == "0003":
        panel, keys = keys, panel
    panel.mkdir(parents=True)
    keys.mkdir()
    (keys / "brightness").write_text("1\n")
    target = panel / "brightness"
    actual = panel / "actual_brightness"
    power = panel / "bl_power"
    maximum = panel / "max_brightness"
    maximum.write_text("13\n")
    power.write_text("0\n")
    target.write_text("4\n")
    actual.hardlink_to(target)
    post = '{"brightness":7}'
    assert invoke(firmware, post)[0] == 404
    (root / "cpuinfo").write_text("Revision\t: bad\n")
    assert invoke(firmware, post)[0] == 404
    (root / "cpuinfo").write_text(f"Revision\t: {revision}\n")
    assert invoke(firmware) == (200, {"ok": True, "maximum": 13, "brightness": 4})
    stamp = target.stat().st_mtime_ns
    for screen in (0, -1, "1closed"):
        assert invoke(firmware, screen=screen)[1]["brightness"] is None
        assert invoke(firmware, post, screen)[0] == 409
    for model in (1, 2):
        assert invoke(firmware, post, model=model)[0] == 404
    for unknown in ("1.5.8", "3.0.7"):
        assert invoke(unknown, post)[0] == 404
    for value in (0, 14, True, 2.5, "3", -1):
        assert invoke(firmware, json.dumps({"brightness": value}))[0] == 400
    for state in ("1", "4", "bad", ""):
        power.write_text(state)
        assert invoke(firmware, post)[0] == 409
        assert power.read_text() == state
    power.write_text("0\n")
    actual.unlink()
    assert invoke(firmware, post)[0] == 409
    for level in ("0", "3", "14", "4x"):
        actual.write_text(level)
        assert invoke(firmware, post)[0] == 409
    assert target.stat().st_mtime_ns == stamp
    actual.write_text("4")
    assert invoke(firmware, post)[0] == 409  # no confirmed readback
    assert target.read_text() == "7\n"
    actual.unlink()
    actual.hardlink_to(target)
    assert invoke(firmware, '{"brightness":13}') == (200, {"ok": True, "maximum": 13, "brightness": 13})
    assert target.read_text() == "13\n"
    assert power.read_text() == "0\n"
    assert (keys / "brightness").read_text() == "1\n"
    target.write_text("0\n")
    assert invoke(firmware, post)[0] == 409
    assert target.read_text() == "0\n"


def test_panel_legacy_idle_and_active(brightness):
    root, invoke = brightness
    panel = root / "i2c_kb_touch-bl"
    panel.mkdir()
    (panel / "max_brightness").write_text("65\n")
    (panel / "bl_power").write_text("0\n")
    target = panel / "brightness"
    target.write_text("0\n")
    (panel / "actual_brightness").hardlink_to(target)
    assert invoke("1.7.19", '{"brightness":32}')[0] == 409
    assert target.read_text() == "0\n"
    target.write_text("64\n")
    assert invoke("1.7.19") == (200, {"ok": True, "maximum": 64, "brightness": 64})
    assert invoke("1.7.19", '{"brightness":65}')[0] == 400
    assert invoke("1.7.19", '{"brightness":32}')[0] == 200
    assert target.read_text() == "32\n"

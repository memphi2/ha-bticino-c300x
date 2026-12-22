from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTTP_C = ROOT / "native_agent" / "src" / "http.c"
FIRMWARE_C = HTTP_C.with_name("firmware_version.c")


def test_one_place_reads_the_station_model_file() -> None:
    """The model and the firmware come from one reader of dbfiles_ws.xml."""
    sources = {path.name: path.read_text(encoding="utf-8")
               for path in (ROOT / "native_agent" / "src").glob("*.c")}
    assert sorted(name for name, text in sources.items() if "dbfiles_ws.xml" in text) == ["device_detect.c"]
    assert sorted(name for name, text in sources.items() if "<ver_webserver>" in text) == ["device_detect.c"]
    assert "c300x_device_declared_firmware(out, out_len);" in FIRMWARE_C.read_text(encoding="utf-8")
    # The display script asks the agent instead of reading the file itself.
    script = (ROOT / "native_agent" / "scripts" / "qml_patch.sh").read_text(encoding="utf-8")
    assert "dbfiles_ws" not in script and '"$AGENT_BIN" --device-profile' in script


def test_the_firmware_comes_only_from_the_station() -> None:
    """The configuration names no firmware: the web server file is the one source."""
    source = FIRMWARE_C.read_text(encoding="utf-8")
    resolver = source.rsplit("void resolve_device_firmware(", 1)[1].split("\n}", 1)[0]
    assert "c300x_device_declared_firmware(out, out_len);" in resolver and "config" not in resolver
    table = (ROOT / "native_agent" / "src" / "config.c").read_text(encoding="utf-8")
    assert '"device.firmware"' not in table and '"device.model"' not in table


def test_capabilities_escapes_resolved_firmware_value() -> None:
    source = HTTP_C.read_text(encoding="utf-8")

    assert "char firmware_value[C300X_MAX_VERSION_LEN];" in source
    assert "resolve_device_firmware(firmware_value, sizeof(firmware_value));" in source
    renderer = (HTTP_C.parent / "capabilities.c").read_text(encoding="utf-8")
    assert ".device_firmware = firmware_value," in source
    assert "c300x_json_escape_string(context->device_firmware, device_firmware, sizeof(device_firmware));" in renderer


def test_the_codec_switch_is_a_question_to_the_profile() -> None:
    for name in ("capabilities.c", "capabilities_maintenance.c"):
        text = (ROOT / "native_agent" / "src" / name).read_text(encoding="utf-8")
        assert '"C100X"' not in text, name
    assert "c300x_device_codec_switchable()" in (
        ROOT / "native_agent" / "src" / "capabilities_maintenance.c").read_text(encoding="utf-8")

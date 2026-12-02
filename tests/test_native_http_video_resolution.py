"""The agent's video-resolution route, run through its HTTP dispatcher.

native_agent/test/http_video_resolution_test.c sends the requests; this file
builds it against a station identity and a saved configuration.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def route_binary(request, tmp_path_factory):
    folder = tmp_path_factory.mktemp("video-resolution")
    binary = folder / "video-resolution"
    curl = os.environ.get("CURL_INCLUDE_DIR", "")
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    sources = sorted(str(path) for path in (NATIVE / "src").glob("*.c") if path.name not in {"http.c", "main.c"})
    build = subprocess.run(
        [
            "cc", "-std=c11", "-O1", "-g", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
            "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections",
            *([f"-idirafter{curl}"] if curl else []),
            f"-DC300X_QT5_DISPLAY_MARKER={json.dumps(str(folder / 'libQt5Core.so.5'))}",
            f"-DC300X_C100X_DISPLAY_MARKER={json.dumps(str(folder / 'BtClass100'))}",
            f"-DC300X_DEVICE_INFO_XML={json.dumps(str(folder / 'dbfiles_ws.xml'))}",
            f"-DC300X_FIRMWARE_INFO_XML={json.dumps(str(folder / 'dbfiles_ws.xml'))}",
            *flags, str(NATIVE / "test/http_video_resolution_test.c"), *sources,
            "-pthread", "-ldl", "-o", str(binary),
        ],
        capture_output=True, text=True, timeout=300,
    )
    assert build.returncode == 0, build.stderr
    return binary


# Live view where the former Camera resolution select was offered (a Qt 4
# C300X); Doorbell calls where the station's High stream reaches the agent.
@pytest.mark.parametrize(("model", "firmware", "marker", "mode"), [
    ("C300X", "1.7.19", None, "both"),
    ("C300X", "2.0.2", None, "both"),
    ("C300X", "1.7.17", None, "live"),
    ("C300X", "3.0.6", "libQt5Core.so.5", "none"),
    ("C100X", "1.5.8", "BtClass100", "none"),
], ids=["1.7.19", "2.0.2", "1.7.17", "3.0.6", "c100x-1.5.8"])
def test_the_video_resolution_route(route_binary, tmp_path, model, firmware, marker, mode):
    folder = route_binary.parent
    for name in ("libQt5Core.so.5", "BtClass100"):
        (folder / name).unlink(missing_ok=True)
    if marker:
        (folder / marker).write_bytes(b"")
    (folder / "dbfiles_ws.xml").write_text(
        f"<root><webserver_type>{model}</webserver_type><ver_webserver>{firmware}</ver_webserver></root>\n",
        encoding="utf-8",
    )
    config = json.loads((NATIVE / "config.example.json").read_text(encoding="utf-8"))
    config["api"] = {"token": "api-token", "noAuth": False}
    config["device"]["model"] = model
    config["maintenance"]["enabled"] = True
    config["maintenance"]["adminToken"] = "maintenance-token"
    config["video"]["enabled"] = True
    config["video"]["av"].pop("highResolution", None)
    config["video"]["av"].pop("ringHighResolution", None)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    result = subprocess.run([str(route_binary), str(path), mode], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    stored = json.loads(path.read_text(encoding="utf-8"))["video"]["av"]
    expected = {"both": (False, True), "live": (False, True)}.get(mode)
    if expected:
        assert (stored["highResolution"], stored.get("ringHighResolution", True)) == expected

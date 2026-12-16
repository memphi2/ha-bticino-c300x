"""On-demand address selection at the SIP boundary, using the loopback station."""

import json
import os
import subprocess

import pytest
from test_native_ring_replay import build_replay
from test_native_routing_firmware_restore import FIRMWARE_ROOT, FIRMWARES, original


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def station(request, tmp_path_factory):
    return build_replay(tmp_path_factory.mktemp("module-view"), request.param, local_profile=True)


def unit(where="20", key="module-20"):
    return {"device": "AudioVideoTerminal", "deviceType": "EU", "system": "videodoorentry",
            "id": key, "internalId": "not-the-id",
            "privateAddress": {"addressType": "OPEN", "addressValues": [{"name": "address", "value": where}]}}


def setup(path, model="C100X", version="1.5.8"):
    (path / "identity.xml").write_text(f"<root><webserver_type>{model}</webserver_type>"
                                       f"<ver_webserver>{version}</ver_webserver></root>")
    if model == "C100X":
        (path / "adapter").touch()
    elif version == "3.0.6":
        (path / "qt5").touch()
    (path / "settings").write_text("[Working mode]\nCloud=eliot\n")
    (path / "doors.xml").write_text('<archive><obj cid="10050" dev="2"><ist where="0"/>'
                                    '<ist where="1"/></obj></archive>')
    (path / "station.xml").write_text("<configuratore><setup><vdes><communication><p_default><dev>2</dev>"
                                      "<address>0</address></p_default></communication></vdes></setup></configuratore>")
    (path / "modules.json").write_text(json.dumps({"modules": [
        {"deviceType": "IU", "id": "inside"}, unit() | {"deviceType": "Lock", "id": "lock"}, unit(),
    ]}))


def replay(station, path, case):
    result = subprocess.run([station, "scoped_module_" + case], cwd=path, text=True, capture_output=True,
                            env={**os.environ, "C300X_CAMERA_QUALITY_FILE": str(path / "settings")}, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("case", ["station", "fixed", "inventory", "change", "ring", "side"])
def test_module_view(station, tmp_path, case):
    setup(tmp_path)
    if case == "ring":
        (tmp_path / "modules.json").unlink()
    if case == "side":
        (tmp_path / "modules.json").write_text(json.dumps({"modules": [unit(), unit("21", "module-21")]}))
    (tmp_path / "next.json").write_text(json.dumps({"modules": [unit("21")]}))
    replay(station, tmp_path, case)


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_original_view_mode(station, tmp_path, firmware):
    settings = original(firmware)
    root = FIRMWARE_ROOT / f"rootfs-{firmware}"
    setup(tmp_path, "C100X" if firmware.startswith("c100x-") else "C300X", firmware.removeprefix("c100x-"))
    (tmp_path / "settings").write_bytes((root / "home/bticino/cfg" / settings.name).read_bytes())
    replay(station, tmp_path, "fixed" if firmware.startswith("c100x-") else "numeric")


@pytest.mark.parametrize("case", ["duplicate", "malformed", "nul", "oversize"])
def test_an_unreadable_directory_gives_no_view(station, tmp_path, case):
    setup(tmp_path)
    file = tmp_path / "modules.json"
    if case == "duplicate":
        file.write_text(file.read_text().replace('"id": "module-20"', '"id": "module-20", "id": "other"'))
    elif case == "malformed":
        file.write_text(file.read_text() + "!")
    elif case == "nul":
        file.write_bytes(file.read_bytes() + b"\x00")
    elif case == "oversize":
        file.write_text(file.read_text() + " " * 262144)
    replay(station, tmp_path, "refuse")


def test_another_firmware_uses_the_directory_too(station, tmp_path):
    setup(tmp_path, version="1.5.9")
    replay(station, tmp_path, "fixed")


def test_without_the_module_mode_the_station_takes_the_address(station, tmp_path):
    setup(tmp_path)
    (tmp_path / "settings").write_text("[Working mode]\nCloud=bs\n[Other]\nCloud=eliot\n")
    replay(station, tmp_path, "numeric")


@pytest.mark.parametrize("modules", [
    [{"deviceType": "EU"}, unit()], [unit("21") | {"privateAddress": None}, unit()],
    [unit("not-an-address", "other"), unit()], [unit("21", "x" * 256), unit()], ["text", unit()],
    [unit() | {"device": "other", "system": "other"}], [{k: v for k, v in unit().items() if k not in ("device", "system")}],
    [unit() | {"privateAddress": {"addressValues": [{"value": "20"}]}}],
    [unit(), unit()], [unit(), unit(key="second-id")],
], ids=["empty", "no-address", "bad-address", "bad-id", "no-object", "other-names", "no-names", "no-type",
        "listed-twice", "two-ids"])
def test_an_odd_entry_does_not_cost_the_view(station, tmp_path, modules):
    setup(tmp_path)
    (tmp_path / "modules.json").write_text(json.dumps({"modules": modules}))
    replay(station, tmp_path, "fixed")


def test_module_directory_cannot_enable_translation_on_another_model(station, tmp_path):
    setup(tmp_path, "C300X", "1.7.19")
    replay(station, tmp_path, "numeric")


@pytest.mark.parametrize("modules", [
    None, [], [unit("21")], [unit("20#2")], [unit(), unit("21")],
    [unit() | {"deviceType": "Lock"}],
    [unit(key="x\r\na=extra")], [unit(key="")], [unit(key="x" * 256)],
    [unit() | {"privateAddress": {"addressType": "OPEN", "addressValues": [{"value": "21"}, {"value": "20"}]}}],
])
def test_no_guess(station, tmp_path, modules):
    setup(tmp_path)
    file = tmp_path / "modules.json"
    if modules is None:
        file.unlink()
    else:
        file.write_text(json.dumps({"modules": modules}))
    replay(station, tmp_path, "refuse")

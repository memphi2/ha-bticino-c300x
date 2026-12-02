"""Read the configured inventory without running any station action."""

import json
import os
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from native_agent.test.smoke import (
    TOKEN,
    api_get,
    api_request,
    free_tcp_ports,
    wait_for_health,
)

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
INVENTORY = "/api/v1/station/inventory"


@pytest.fixture(scope="module")
def binary(tmp_path_factory):
    build = tmp_path_factory.mktemp("inventory-build")
    subprocess.run(["make", "-s", "-j4", "-C", NATIVE, f"BUILD_DIR={build}",
                    'CURL_CPPFLAGS=-DC300X_INVENTORY_ARCHIVE=\\"archive.xml\\"', "all"], check=True)
    return build / "host/c300x-agent-native"


@pytest.fixture
def api(binary, tmp_path, request):
    api_port, ui = free_tcp_ports(2)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "listen": {"host": "127.0.0.1", "apiPort": api_port, "uiPort": ui},
        "api": {"token": TOKEN, "noAuth": getattr(request, "param", False)},
        "mdns": {"enabled": False}, "mqtt": {"enabled": False},
        "activations": {"enabled": False}, "video": {"enabled": False}, "events": {"udp": {"enabled": False}},
    }))
    proc = subprocess.Popen([binary, "--config", cfg], cwd=tmp_path)
    try:
        wait_for_health(api_port)
        yield api_port
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def item(kind, cid, name="", address="", variant=None):
    row = {"type": kind, "class_id": cid, "name": name, "address": address}
    if variant is not None:
        row["variant_id"] = variant
    return row


def response(rows, archive="ok", truncated=False, partial=False):
    return {"ok": True, "archive": archive, "items": rows, "truncated": truncated, "partial": partial or truncated}


def test_inventory_only_returns_instance_metadata(api, tmp_path):
    xml = """<archive>
    <obj id="10053" cid="10053" dev="1" where="0" descr="Not a configured contact"/>
    <obj id="10052" dev="1" where="0" descr="Another template"/>
    <obj id="10050" dev="2"><ist where="0#2" descr="Tür &amp; Tor"/>
      <ist cid="10060" where="0" descr="Door"/><ist cid="9999" where="6"/>
      <ist cid="10060" dev="5" where="88" lkid="private-id" descr="Smart lock"/></obj>
    <obj id="10051" dev="4" where="0"><ist where="1" descr="Driveway" /></obj>
    <obj id="10061" dev="4"><ist where="4" descr="Hof"/>
      <ist dev="6" where="192.0.2.4" descr="Garden" camid="private-id" url="https://secret.invalid/"/></obj>
    <obj id="10061" dev="6"><ist descr="rtsp://user:password@192.0.2.8/stream" where="5"/></obj>
    <obj id="10053" dev="1"><ist where="3" descr="Outside" /></obj>
    <obj id="10052" dev="1"><ist where="9" descr="Kitchen" /></obj>
    <obj id="3008" dev="2"><ist where="7" descr="Lights"/></obj>
    <obj id="2009"><ist descr="Stairs"/></obj>
    <obj id="10061" dev="2"><group><ist where="4"/></group></obj>
    <obj id="777" descr="private-template"><ist where="0" descr="private-instance"/></obj>
    </archive>"""
    archive = tmp_path / "archive.xml"
    archive.write_text(xml)
    api_request(api, "GET", INVENTORY, None, authorized=False, expected_status=401)
    assert api_get(api, INVENTORY) == response([
        item("outdoor_unit", 10050, "Tür & Tor", "20#2"), item("lock", 10050, "Door", "20", 10060),
        item("connected_lock", 10050, "Smart lock", variant=10060),
        item("vde_camera", 10051, "Driveway", "41"), item("tvcc", 10061, "Hof", "44"), item("ip_camera", 10061, "Garden"),
        item("ip_camera", 10061), item("external_intercom", 10053, "Outside", "13"), item("internal_intercom", 10052, "Kitchen", "19"),
        item("actuator", 3008, "Lights", "27"), item("stair_light", 2009, "Stairs"),
    ], partial=True)
    api_request(api, "POST", INVENTORY, {}, expected_status=501)
    assert archive.read_text() == xml
    # The next GET rereads the installer file; no cache, timer, config reload or bus activity.
    archive.write_text("<archive/>")
    assert api_get(api, INVENTORY) == response([])


def test_unavailable_is_not_an_empty_inventory(api, tmp_path):
    archive = tmp_path / "archive.xml"
    assert api_get(api, INVENTORY) == response([], "missing")
    for data, state in [
        (b"", "empty"), (b" \r\n\t", "empty"), (b"\0", "invalid"),
        (b"<wrong/>", "invalid"), (b"<archive><obj cid='10061'><ist/></obj>", "invalid"),
        (b'<!DOCTYPE archive [<!ENTITY s "anything">]><archive/>', "invalid"),
        (b"<archive/>\0", "invalid"), (b"x" * (128 * 1024 + 1), "too_large"),
    ]:
        archive.write_bytes(data)
        assert api_get(api, INVENTORY) == response([], state)
    archive.unlink()
    os.mkfifo(archive)
    assert api_get(api, INVENTORY) == response([], "unreadable")


def test_inventory_row_budget_and_private_fields(api, tmp_path):
    records = "".join(f'<ist where="{i}" descr="Front {i}" ip="192.0.2.100"/>' for i in range(150))
    (tmp_path / "archive.xml").write_text(f'<archive><obj id="10053" dev="1">{records}</obj></archive>')
    assert api_get(api, INVENTORY) == response(
        [item("external_intercom", 10053, f"Front {i}", f"1{i}") for i in range(128)], truncated=True,
    )


@pytest.mark.parametrize("api", [True], indirect=True)
def test_inventory_requires_bearer_even_in_no_auth_mode(api):
    api_get(api, "/api/v1/capabilities", authorized=False)
    api_request(api, "GET", INVENTORY, None, authorized=False, expected_status=401)
    assert api_get(api, INVENTORY) == response([], "missing")


MATRIX = Path(__file__).parent / "fixtures/station_inventory_classes.json"


def archive_matrix():
    cases = json.loads(MATRIX.read_text())
    archive = ET.Element("archive")
    expected = []
    for kind, ids in cases["direct"].items():
        for cid in ids:
            obj = ET.SubElement(archive, "obj", id=str(cid), cid=str(cid), dev="2")
            ET.SubElement(obj, "ist", where="1", descr=f"Fixture {cid}", uii="1")
            expected.append((kind, cid))
    for parent, cid, kind in cases["nested"]:
        obj = ET.SubElement(ET.SubElement(archive, "obj", id=str(parent)), "obj", id=str(cid))
        ET.SubElement(obj, "ist", where="5", descr="Nested probe", uii="1")
        expected.append((kind, cid))
    for cid, attrs, kind, _address in cases["special"]:
        obj = ET.SubElement(archive, "obj", id=str(cid), dev="2")
        ET.SubElement(obj, "ist", attrs, descr="Variant", uii="1")
        expected.append((kind, cid))
    return archive, expected


def test_all_firmware_archive_families(api, tmp_path):
    archive, expected = archive_matrix()
    ET.ElementTree(archive).write(tmp_path / "archive.xml", encoding="utf-8")
    actual = api_get(api, INVENTORY)
    assert actual["archive"] == "ok" and not actual["partial"] and not actual["truncated"]
    assert [(row["type"], row["class_id"]) for row in actual["items"]] == expected
    special = json.loads(MATRIX.read_text())["special"]
    assert [r["address"] for r in actual["items"][-len(special):]] == [case[3] for case in special]


def test_archive_variant_ids_are_public_and_relative_to_the_class(api, tmp_path):
    variants = json.loads(MATRIX.read_text())["variants"]
    root = ET.Element("archive")
    keys = []
    for cid, values in variants.items():
        for i, v in enumerate(values):
            # The station can put a default CID on the group or override it on the instance.
            obj = ET.SubElement(root, "obj", id=cid, cid=cid if i % 2 else str(v))
            ET.SubElement(obj, "ist", **({"cid": str(v)} if i % 2 else {}), where="1", descr="Variant")
            keys.append((int(cid), v))
    ET.SubElement(ET.SubElement(root, "obj", id="2003"), "ist", cid="34567", descr="Other variant")
    ET.ElementTree(root).write(tmp_path / "archive.xml", encoding="utf-8")
    actual = api_get(api, INVENTORY)
    assert actual["partial"] and not actual["truncated"]
    assert [(r["class_id"], r["variant_id"]) for r in actual["items"][:-1]] == keys
    assert actual["items"][-1] == item("light", 2003, "Other variant")


def test_unknown_parent_subtype_is_not_silently_reported_as_complete(api, tmp_path):
    (tmp_path / "archive.xml").write_text(
        '<archive><obj id="2003" cid="unrecognized-firmware-subtype"><ist where="12"/></obj></archive>'
    )
    assert api_get(api, INVENTORY) == response([item("light", 2003, address="12")], partial=True)

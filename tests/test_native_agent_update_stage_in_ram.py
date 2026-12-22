"""An agent update is staged in RAM: only the files that change reach the station's flash."""

import base64
import hashlib
import json
import re
import select
import socket
import time
from http.client import HTTPConnection
from pathlib import Path

import pytest
from test_native_media_control_offload import NATIVE, TOKEN, Lab
from test_native_media_control_offload import binary as binary
from test_native_media_control_offload import lab as lab

ROOT = Path(__file__).resolve().parents[1]


def _maintenance(lab: Lab, path: str, body: dict, status: int = 200) -> dict:
    conn = HTTPConnection("127.0.0.1", lab.api_port, timeout=10)
    try:
        conn.request("POST", path, body=json.dumps(body), headers={
            "Authorization": "Bearer " + TOKEN, "X-Bticino-C300X-Maintenance-Token": "update-admin"})
        response = conn.getresponse()
        payload = json.loads(response.read())
        assert response.status == status, payload
        return payload
    finally:
        conn.close()


def _stage_one_file(lab: Lab, sha256: str | None = None) -> dict:
    content = b"Item {}\n"
    _maintenance(lab, "/api/v1/maintenance/update/prepare",
                 {"bundle_hash": "sha256:" + "0" * 64, "agent_version": "test"})
    return {"path": "device_agent/qml/C300XEnergy.qml", "sha256": sha256 or hashlib.sha256(content).hexdigest(),
            "mode": "644", "offset": 0, "data": base64.b64encode(content).decode(), "final": True}


@pytest.mark.parametrize("lab", [{"maintenance": {"enabled": True, "adminToken": "update-admin"}}], indirect=True)
def test_an_uploaded_update_never_lands_in_the_agent_folder(lab: Lab) -> None:
    # The data partition is mounted sync: each uploaded chunk there was its own journal commit,
    # 17.7 MB for one update on a station, though only two files changed.
    content = b"Item {}\n" * 768
    _maintenance(lab, "/api/v1/maintenance/update/prepare",
                 {"bundle_hash": "sha256:" + "0" * 64, "agent_version": "test"})
    # In chunks as Home Assistant sends them (UPLOAD_CHUNK_SIZE).
    for offset in range(0, len(content), 2048):
        _maintenance(lab, "/api/v1/maintenance/update/file", {
            "path": "device_agent/qml/C300XEnergy.qml", "sha256": hashlib.sha256(content).hexdigest(),
            "mode": "644", "offset": offset, "data": base64.b64encode(content[offset:offset + 2048]).decode(),
            "final": offset + 2048 >= len(content)})

    assert (lab.root / "ram-stage/device_agent/qml/C300XEnergy.qml").read_bytes() == content
    assert not (lab.root / ".update").exists()


def test_the_stage_lies_below_run() -> None:
    header = (NATIVE / "src/agent_update.h").read_text()
    stage = re.search(r'#define C300X_AGENT_UPDATE_STAGE_DIR "([^"]+)"', header)
    assert stage is not None and stage.group(1).startswith("/run/")


ADMIN = [{"maintenance": {"enabled": True, "adminToken": "update-admin"}}]


@pytest.mark.parametrize("lab", ADMIN, indirect=True)
def test_a_failed_upload_leaves_no_stage_in_ram(lab: Lab) -> None:
    _maintenance(lab, "/api/v1/maintenance/update/file", _stage_one_file(lab))
    _maintenance(lab, "/api/v1/maintenance/update/file",
                 {**_stage_one_file(lab), "path": "device_agent/qml/C300XOther.qml", "sha256": "0" * 64}, 400)
    assert not (lab.root / "ram-stage").exists()


@pytest.mark.parametrize("lab", ADMIN, indirect=True)
@pytest.mark.parametrize(("bundle_hash", "error"), [
    ("sha256:" + "0" * 64, "update_manifest_missing"),
    ("md5:0", "invalid_update_metadata"),
])
def test_a_refused_update_leaves_no_stage_in_ram(lab: Lab, bundle_hash: str, error: str) -> None:
    _maintenance(lab, "/api/v1/maintenance/update/file", _stage_one_file(lab))
    # A whole bundle takes its time to remove: the stage is gone before the answer, not soon after it.
    for index in range(2000):
        (lab.root / f"ram-stage/device_agent/qml/Page{index}.qml").write_bytes(b"Item {}\n")
    payload = _maintenance(lab, "/api/v1/maintenance/update/apply",
                           {"bundle_hash": bundle_hash, "confirm": "update_agent"}, 400)
    assert payload["error"] == error
    assert not (lab.root / "ram-stage").exists()


@pytest.mark.parametrize("lab", ADMIN, indirect=True)
def test_an_unconfirmed_apply_keeps_the_stage(lab: Lab) -> None:
    _maintenance(lab, "/api/v1/maintenance/update/file", _stage_one_file(lab))
    _maintenance(lab, "/api/v1/maintenance/update/apply", {"bundle_hash": "sha256:" + "0" * 64}, 400)
    assert (lab.root / "ram-stage/device_agent/qml/C300XEnergy.qml").is_file()


UPLOAD_LINE = b"POST /api/v1/maintenance/update/file HTTP/1.1\r\n"
BEARER = b"Authorization: " + b"Bearer " + TOKEN.encode() + b"\r\n"
ADMIN_TOKEN = b"X-Bticino-C300X-Maintenance-Token: update-admin\r\n"


def _open_while_trickling(lab: Lab, head: bytes, byte: bytes) -> float:
    """Seconds the agent keeps a client that sends one byte every 400 ms."""
    with socket.create_connection(("127.0.0.1", lab.api_port), timeout=5) as client:
        started = time.monotonic()
        client.sendall(head)
        while time.monotonic() - started < 6:
            if select.select([client], [], [], 0.4)[0]:
                try:
                    if not client.recv(4096):
                        break
                except ConnectionResetError:
                    break
                continue
            try:
                client.sendall(byte)
            except (BrokenPipeError, ConnectionResetError):
                break
        return time.monotonic() - started


@pytest.mark.parametrize("lab", ADMIN, indirect=True)
@pytest.mark.parametrize(("head", "byte"), [
    (UPLOAD_LINE, b"X"),
    (UPLOAD_LINE + b"Content-Length: 2048\r\n\r\n", b"x"),
    (UPLOAD_LINE + BEARER + b"Content-Length: 2048\r\n\r\n", b"x"),
], ids=["head-unfinished", "no-token", "api-token-only"])
def test_an_unauthorised_upload_gets_no_longer_deadline(lab: Lab, head: bytes, byte: bytes) -> None:
    # Six such clients held every API slot for four seconds each.
    assert _open_while_trickling(lab, head, byte) < 2


@pytest.mark.parametrize("lab", ADMIN, indirect=True)
def test_an_authorised_upload_may_trickle(lab: Lab) -> None:
    head = UPLOAD_LINE + BEARER + ADMIN_TOKEN + b"Content-Length: 2048\r\n\r\n"
    assert _open_while_trickling(lab, head, b"x") > 3

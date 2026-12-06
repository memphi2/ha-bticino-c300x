"""Station pairing and the native UI route, including a real verified TLS connection."""

import hmac
import json
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_touch_routes_document_the_two_listener_contracts():
    api = (ROOT / "native_agent/API.md").read_text(encoding="utf-8")
    check = api.split("POST /api/v1/display/dashboard-touch/check", 1)[1].split("\n\n", 2)
    assert all(term in " ".join(check[:2]) for term in ("bearer", "proof", "pair_check"))
    ui = next(line for line in api.splitlines() if "| `/ui/dashboard-touch` |" in line)
    assert all(term in ui for term in ("`POST`", "loopback", "X-C300X-UI", "X-C300X-Touch-URL", "X-C300X-Gesture: <view>/<finger>"))
    assert "X-C300X-Touch-View" in next(line for line in api.splitlines() if "| `/ui/livecam/start` |" in line)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("touch-client") / "probe"
    subprocess.run(["cc", "-I", str(ROOT / "native_agent/src"), str(ROOT / "native_agent/test/dashboard_touch_test.c"),
                    str(agent_archive()), "-pthread", "-ldl", "-o", str(path)], check=True)
    return path


@pytest.mark.parametrize("case", ["valid", "wrong_proof", "wrong_key", "invalid_path"])
def test_authenticated_touch(client, case):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            seen.append((self.client_address, self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            assert self.headers.get("Authorization") is None
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"https://127.0.0.1:{server.server_port}/touch"
        secret = b"0123456789abcdef" * 2
        identity = "c300x-000000000001"
        key = hmac.digest(secret, f"c300x-dashboard-touch-psk-v1\n{identity}\n{url}".encode(), "sha256")
        proof = hmac.digest(key.hex().encode(), b"c300x-dashboard-touch-check-v1", "sha256").hex()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers("PSK-AES128-GCM-SHA256")
        ctx.set_psk_server_callback(lambda who: key if who == identity and case != "wrong_key" else b"")
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            if case == "wrong_proof":
                proof = ("0" if proof[0] != "0" else "1") + proof[1:]
                subprocess.run([client, proof, url, "403", "deny_probe"], check=True, timeout=10)
            else:
                status = {"valid": "204", "wrong_key": "502", "invalid_path": "403"}[case]
                subprocess.run([client, proof, url + ("/else" if case == "invalid_path" else ""), status],
                               check=True, timeout=10)
        finally:
            server.shutdown()
            thread.join()
    assert len(seen) == (3 if case == "valid" else 0)
    if seen:
        assert len({address for address, _, _ in seen}) == 1
        assert seen[-1][1:] == ("/touch", {"type": "pair_check"})

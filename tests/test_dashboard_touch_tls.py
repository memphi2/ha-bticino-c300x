"""Station pairing and the native UI route, including a real verified TLS connection."""

import json
import secrets
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("touch-client") / "probe"
    subprocess.run(["cc", "-I", str(ROOT / "native_agent/src"), str(ROOT / "native_agent/test/dashboard_touch_test.c"),
                    str(agent_archive()), "-pthread", "-ldl", "-o", str(path)], check=True)
    return path


@pytest.mark.parametrize("case", ["paired", "wrong_ca", "wrong_address", "revoked", "unpaired", "other_target"])
def test_only_paired_authenticated_touches_are_delivered(client, tmp_path, case):
    pairing = tmp_path / "renderer-touch"
    pairing.mkdir(mode=0o700)
    token = secrets.token_hex(32)
    key, cert = tmp_path / "server.key", tmp_path / "server.crt"
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-keyout", str(key),
                    "-out", str(cert), "-days", "1", "-subj", "/CN=renderer", "-addext",
                    "subjectAltName=IP:" + ("127.0.0.2" if case == "wrong_address" else "127.0.0.1")],
                   capture_output=True, check=True)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            seen.append((self.client_address, self.path, self.headers.get_all("Authorization"),
                         json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(401 if case == "revoked" else 204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"https://127.0.0.1:{server.server_port}/touch"
            (pairing / "url").write_text(url)
            (pairing / "station.token").write_text(token)
            (pairing / "station.token").chmod(0o644 if case == "unpaired" else 0o600)
            (pairing / "ca.pem").write_bytes(cert.read_bytes() if case != "wrong_ca" else b"")
            for name in ("url", "ca.pem"):
                (pairing / name).chmod(0o600)
            status = "204" if case == "paired" else "403" if case in {"unpaired", "other_target"} else "502"
            subprocess.run([client, tmp_path / "config.json", url + ("/else" if case == "other_target" else ""),
                            status], check=True, timeout=8)
        finally:
            server.shutdown()
            thread.join()
    if case in {"paired", "revoked"}:
        assert len(seen) == 2
        for _, path, auth, body in seen:
            assert path == "/touch" and auth == [f"Bearer {token}"]
            assert body == {"type": "down", "x": 799, "y": 479}
        if case == "paired":
            assert seen[0][0] == seen[1][0]
    else:
        assert not seen

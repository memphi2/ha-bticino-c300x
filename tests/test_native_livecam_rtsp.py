"""Live camera view: the agent's RTSP client reads H.264 from a camera."""

from __future__ import annotations

import base64
import os
import ssl
import struct
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from livecam_lab import (
    KEY_FRAME,
    PICTURE,
    PPS,
    SLICE,
    SPS,
    START,
    Camera,
    fragments,
    interleaved,
    picture_packets,
    rtp,
    sdp,
)
from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def reader(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("livecam-rtsp")
    return build_reader(directory, request.param, directory / "no-system-trust.pem")


def build_reader(directory: Path, sanitize: bool, ca: Path | None = None) -> Path:
    binary = directory / "c300x-livecam-rtsp-test"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    override = [f'-DC300X_LIVECAM_CA_FILE="{ca}"', str(NATIVE / "src/livecam_tls.c")] if ca else []
    result = subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", *flags, str(NATIVE / "test/livecam_rtsp_test.c"),
         *override, str(agent_archive(sanitize=sanitize)), "-Wl,--wrap=send", "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr
    return binary


@pytest.fixture
def camera() -> Iterator[Camera]:
    camera = Camera()
    yield camera
    camera.stop()


def read(reader: Path, url: str, tmp_path: Path, seconds: int = 3, *,
         timeout: float | None = None) -> tuple[str, bytes]:
    """What the client says about the stream's end, and the units it passed on."""

    out = tmp_path / "units.h264"
    result = subprocess.run([str(reader), url, str(out), str(seconds)], capture_output=True, text=True,
                            timeout=seconds + 20 if timeout is None else timeout, check=False,
                            env={**os.environ, "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
                                 "UBSAN_OPTIONS": "halt_on_error=1"})
    assert result.returncode == 0, result.stderr
    return result.stdout.strip(), out.read_bytes()


def test_blocked_options_poll(reader, camera, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_RTSP_BACKPRESSURE", "1")
    monkeypatch.setenv("TEST_OPTIONS_POLL", "1")
    said, _ = read(reader, camera.url(), tmp_path, seconds=2)
    assert int(said.splitlines()[0].removeprefix("pending_wait=")) > 0


def test_short_writes_and_backpressure_keep_the_stream(reader, camera, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_RTSP_BACKPRESSURE", "1")
    said, units = read(reader, camera.url(), tmp_path, seconds=1)
    assert said == "error= dropped=0"
    assert units == PICTURE
    assert camera.methods()[:4] == ["DESCRIBE", "SETUP", "PLAY", "OPTIONS"]
    for seq, request in enumerate(camera.requests[:4], 1):
        assert f"CSeq: {seq}\r\n" in request


# Dahua-type cameras keep the stream selection in the base query; a base
# without a trailing slash still keeps its last segment.
@pytest.mark.parametrize("base,ref,path", [
    ("/cam/realmonitor?channel=1&subtype=0/", "trackID=0", "/cam/realmonitor?channel=1&subtype=0/trackID=0"),
    ("/Streaming/Channels/101", "trackID=1", "/Streaming/Channels/101/trackID=1"),
])
def test_relative_track_follows_the_base(reader, camera, tmp_path, base, ref, path):
    camera.description = sdp(control=ref)
    camera.content_base = f"rtsp://127.0.0.1:{camera.port}{base}"
    camera.stream.append(None)
    read(reader, camera.url(), tmp_path)
    assert camera.requests[1].split()[1] == f"rtsp://127.0.0.1:{camera.port}{path}"


def test_absolute_track_path(reader, camera, tmp_path):
    camera.description = sdp(control="/tracks/video")
    camera.stream.append(None)
    read(reader, camera.url(), tmp_path)
    assert camera.requests[1].split()[1] == f"rtsp://127.0.0.1:{camera.port}/tracks/video"


def test_reads_the_cameras_pictures_in_order(reader: Path, camera: Camera, tmp_path: Path) -> None:
    camera.stream.append(None)

    said, units = read(reader, camera.url(), tmp_path)

    # Parameter sets from one packet, the key frame from its pieces, then the
    # next picture; the camera ended the stream itself.
    assert units == PICTURE
    assert said == "error=closed dropped=0"
    assert camera.methods()[:3] == ["DESCRIBE", "SETUP", "PLAY"]
    describe, setup, play = camera.requests[:3]
    assert describe.startswith(f"DESCRIBE rtsp://127.0.0.1:{camera.port}/front RTSP/1.0\r\n")
    # The video's own address below the one the camera named, on this connection.
    assert setup.startswith(f"SETUP rtsp://127.0.0.1:{camera.port}/front/trackID=0 RTSP/1.0\r\n")
    assert "Transport: RTP/AVP/TCP;unicast;interleaved=0-1" in setup
    # Without a session address the stream is played at the base, as in 3.4.0.
    assert play.startswith(f"PLAY rtsp://127.0.0.1:{camera.port}/front/ RTSP/1.0\r\n")
    assert "Session: 4711\r\n" in play


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def tls_reader(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory):
    directory = tmp_path_factory.mktemp("livecam-tls")
    contexts = {}
    trusted = []
    for label, ip in (("matching", "127.0.0.1"), ("other_ip", "127.0.0.2"), ("untrusted", "127.0.0.1")):
        cert, key = directory / f"{label}.pem", directory / f"{label}.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", f"/CN={label}", "-addext", f"subjectAltName=IP:{ip}",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=10)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        contexts[label] = context
        if label != "untrusted":
            trusted.append(cert.read_bytes())
    ca = directory / "trust.pem"
    ca.write_bytes(b"".join(trusted))
    return build_reader(directory, request.param, ca), contexts


@pytest.mark.parametrize("correct_key", [True, False], ids=["media-key", "touch-key"])
def test_paired_dashboard_media(reader, tmp_path, correct_key):
    from custom_components.bticino_c300x.dashboard_pairing import media_psk, touch_psk

    identity, secret = "c300x-000000000001", "0123456789abcdef" * 2
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("PSK-AES128-GCM-SHA256")
    camera = Camera(tls_context=ctx)
    camera.stream.append(None)
    stream = camera.url()
    credential = media_psk(secret, identity, stream) if correct_key else touch_psk(secret, identity, "https://127.0.0.1:8566/touch")
    ctx.set_psk_server_callback(lambda who: bytes.fromhex(credential) if who == identity else b"")
    picture = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 32

    class Still(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            assert self.path == "/still"
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(picture)))
            self.end_headers()
            self.wfile.write(picture)

    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), Still) as server:
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                for mode in ("stream", "still"):
                    out = tmp_path / mode
                    subprocess.run([reader, stream, out, "4", f"https://127.0.0.1:{server.server_port}/still", mode],
                                   check=True, timeout=10)
                    result = out.read_bytes()
                    if mode == "still":
                        head, _, image = result.partition(b"\r\n\r\n")
                        assert head.startswith(b"HTTP/1.1 200 " if correct_key else b"HTTP/1.1 502 ")
                        assert image == (picture if correct_key else b"")
                    else:
                        assert result == (PICTURE if correct_key else b"")
            finally:
                server.shutdown()
                thread.join()
    finally:
        camera.stop()


@pytest.mark.parametrize("peer", ["matching", "other_ip", "untrusted", "plaintext"])
def test_rtsps_delivers_video_only_after_certificate_verification(tls_reader, peer: str, tmp_path: Path) -> None:
    reader, contexts = tls_reader
    camera = Camera(tls_context=contexts.get(peer))
    camera.stream.append(None)
    try:
        url = camera.url(user="fixture:camera").replace("rtsp://", "rtsps://")
        said, units = read(reader, url, tmp_path, seconds=5)
        if peer == "matching":
            assert camera.methods()[:3] == ["DESCRIBE", "SETUP", "PLAY"]
            assert "Authorization: Basic " in camera.requests[0]
            assert units == PICTURE
        else:
            assert not units and not camera.requests
            assert said.startswith("error=tls_certificate_invalid" if peer != "plaintext" else "error=timeout")
    finally:
        camera.stop()


def test_keepalives_follow_session_timeout(reader, camera, tmp_path):
    camera.session_timeout = 2
    read(reader, camera.url(), tmp_path, seconds=3)
    assert camera.methods().count("OPTIONS") >= 2


def test_other_channels_padding_and_extensions_do_not_reach_the_picture(
        reader: Path, camera: Camera, tmp_path: Path) -> None:
    camera.channel = 2
    camera.description = sdp(sets=True)
    camera.stream = [
        interleaved(3, b"\x80\xc8" + b"\0" * 26),                     # the camera's report
        interleaved(2, rtp(1, SLICE, payload_type=0)),                # not the video's type
        interleaved(2, rtp(2, SLICE, padding=5, extension=b"\1\2\3\4")),
        b"RTSP/1.0 200 OK\r\nCSeq: 9\r\n\r\n",                        # a reply between packets
        interleaved(2, rtp(3, KEY_FRAME[:900])),
        None,
    ]

    said, units = read(reader, camera.url(), tmp_path)

    # The description's parameter sets come first, as the player needs them.
    assert units == START + SPS + START + PPS + START + SLICE + START + KEY_FRAME[:900]
    assert said == "error=closed dropped=0"


def test_a_lost_piece_drops_its_picture_only(reader: Path, camera: Camera, tmp_path: Path) -> None:
    pieces = fragments(KEY_FRAME, 1000)
    packets = [rtp(index, piece) for index, piece in enumerate(pieces)]
    del packets[1]
    camera.stream = [*(interleaved(0, packet) for packet in packets),
                     interleaved(0, rtp(len(pieces), SLICE)), None]

    said, units = read(reader, camera.url(), tmp_path)

    assert units == START + SLICE
    assert said == "error=closed dropped=1"


def test_the_end_of_a_picture_is_marked_for_the_decoders_parser(reader: Path, camera: Camera,
                                                                 tmp_path: Path) -> None:
    """The RTP marker ends a picture; without a delimiter the parser keeps it until the next one."""

    pieces = fragments(KEY_FRAME, 1000)
    packets = [rtp(index, piece, marker=index == len(pieces) - 1) for index, piece in enumerate(pieces)]
    camera.stream = [*(interleaved(0, packet) for packet in packets),
                     interleaved(0, rtp(len(pieces), SLICE, marker=True)),
                     interleaved(0, rtp(len(pieces) + 1, SLICE)), None]

    said, units = read(reader, camera.url(), tmp_path)

    delimiter = START + b"\x09\xf0"
    assert units == START + KEY_FRAME + delimiter + START + SLICE + delimiter + START + SLICE
    assert said == "error=closed dropped=0"


def test_a_picture_larger_than_the_limit_is_dropped(reader: Path, camera: Camera, tmp_path: Path) -> None:
    huge = b"\x65" + b"\x55" * (600 * 1024)
    camera.stream = [*(interleaved(0, rtp(index, piece)) for index, piece in enumerate(fragments(huge, 60000))),
                     interleaved(0, rtp(100, SLICE)), None]

    said, units = read(reader, camera.url(), tmp_path)

    assert units == START + SLICE
    assert said == "error=closed dropped=1"


def test_name_and_password_go_in_a_header_and_not_in_the_address(
        reader: Path, camera: Camera, tmp_path: Path) -> None:
    camera.stream.append(None)

    read(reader, camera.url(user="viewer:p%40ss"), tmp_path)

    expected = "Authorization: Basic " + base64.b64encode(b"viewer:p@ss").decode() + "\r\n"
    assert all(expected in request for request in camera.requests[:3])
    assert all("viewer" not in request.split("\r\n")[0] for request in camera.requests)


@pytest.mark.parametrize(("status", "said"), [
    ("401 Unauthorized", "error=auth_failed dropped=0"),
    ("404 Not Found", "error=not_found dropped=0"),
    ("503 Service Unavailable", "error=refused dropped=0"),
])
def test_a_refusal_ends_the_view_with_its_reason(reader: Path, camera: Camera, tmp_path: Path,
                                                 status: str, said: str) -> None:
    camera.describe_status = status

    assert read(reader, camera.url(), tmp_path) == (said, b"")
    assert camera.methods() == ["DESCRIBE"]


def test_a_camera_without_h264_is_refused(reader: Path, camera: Camera, tmp_path: Path) -> None:
    camera.description = sdp(video="H265/90000")

    assert read(reader, camera.url(), tmp_path) == ("error=no_h264_video dropped=0", b"")


def test_nothing_listening_is_unreachable(reader: Path, camera: Camera, tmp_path: Path) -> None:
    url = camera.url()
    camera.stop()

    assert read(reader, url, tmp_path) == ("error=unreachable dropped=0", b"")


def test_a_camera_that_goes_silent_ends_the_view(reader: Path, camera: Camera, tmp_path: Path) -> None:
    said, units = read(reader, camera.url(), tmp_path, seconds=12)

    assert (said, units) == ("error=stalled dropped=0", PICTURE)
    # The camera is told that the view is over.
    assert camera.closed.wait(5)
    assert camera.methods()[-1] == "TEARDOWN"


def test_a_reply_that_never_ends_is_not_collected_without_limit(
        reader: Path, camera: Camera, tmp_path: Path) -> None:
    camera.stream = [b"RTSP/1.0 200 OK\r\nX: " + b"a" * 9000, interleaved(0, picture_packets()[-1]), None]

    assert read(reader, camera.url(), tmp_path) == ("error=invalid_response dropped=0", b"")


def _length_that_wraps(start: str) -> str:
    """A reply whose Content-Length is minus its own size: the sum wraps to zero."""

    size = 0
    while len(text := f"{start}Content-Length: -{size}\r\n\r\n") != size:
        size = len(text)
    return text


@pytest.mark.parametrize("message", [
    _length_that_wraps("RTSP/1.0 200 OK\r\nCSeq: 9\r\n"),
    "RTSP/1.0 200 OK\r\nCSeq: 9\r\nContent-Length: 99999999999999999999\r\n\r\n",
    "RTSP/1.0 200 OK\r\nCSeq: 9\r\nContent-Length: 4294967295\r\n\r\n",
    "RTSP/1.0 200 OK\r\nCSeq: 9\r\nContent-Length: 0x10\r\n\r\n",
], ids=["wraps-to-zero", "past-the-range", "wraps-on-32-bit", "not-decimal"])
def test_a_content_length_that_is_no_bounded_decimal_ends_the_view(
        reader: Path, camera: Camera, tmp_path: Path, message: str) -> None:
    # After PLAY the client ignores the camera's replies: a sum that wrapped
    # left the reader on the same bytes for ever, at full load.
    camera.stream = [message.encode(), None]

    said, _ = read(reader, camera.url(), tmp_path, seconds=2, timeout=15)

    assert said == "error=invalid_response dropped=0"


def test_a_description_longer_than_the_limit_is_refused(reader: Path, camera: Camera, tmp_path: Path) -> None:
    camera.description = sdp() + "a=x:" + "y" * 9000 + "\r\n"

    assert read(reader, camera.url(), tmp_path) == ("error=invalid_response dropped=0", b"")


@pytest.mark.parametrize(("url", "valid"), [
    ("rtsp://192.0.2.10:8554/front", 1),
    ("rtsp://192.0.2.10/front?video=h264", 1),
    ("rtsp://user:secret@192.0.2.10:8554/front", 1),
    ("rtsp://homeassistant.local:8554/front", 0),      # a name: the agent does not look names up
    ("rtsp://192.0.2.10:8554", 0),
    ("rtsp://192.0.2.10:0/front", 0),
    ("rtsp://192.0.2.10:8554/fr ont", 0),
    ("rtsp://192.0.2.10:8554/front\r\nX: 1", 0),
    ("rtsp://user@192.0.2.10/front", 0),
    ("http://192.0.2.10:8554/front", 0),
    ("rtsp://192.0.2.10:8554/" + "a" * 240, 0),
])
def test_only_addresses_the_client_can_use_are_taken(reader: Path, tmp_path: Path, url: str, valid: int) -> None:
    result = subprocess.run([str(reader), "?" + url, str(tmp_path / "unused"), "0"], capture_output=True,
                            text=True, timeout=20, check=False)

    assert result.stdout.strip() == f"valid={valid}"


@pytest.mark.parametrize("aggregate,path", [("", "front/"), ("a=control:/session\r\n", "session"),
                                            ("a=control:*\r\n", "front/")])
def test_session_control_target(reader, camera, tmp_path, aggregate, path):
    camera.description = sdp().replace("m=audio", aggregate + "m=audio")
    read(reader, camera.url(), tmp_path, seconds=1)
    assert camera.closed.wait(2)
    expected = f"rtsp://127.0.0.1:{camera.port}/{path}"
    assert [r.split()[1] for r in camera.requests if r.startswith(("PLAY ", "TEARDOWN "))] == [expected, expected]


def test_parameters_come_from_selected_payload(reader, camera, tmp_path):
    camera.description = sdp(sets=True).replace("RTP/AVP 96", "RTP/AVP 96 97").replace(
        "a=rtpmap:96", "a=rtpmap:97 H264/90000\r\na=rtpmap:96"
    ).replace("a=control:trackID=0", "a=fmtp:97 sprop-parameter-sets=Z2JhZA==,aGJhZA==\r\na=control:trackID=0")
    camera.stream = [interleaved(0, rtp(1, SLICE)), None]
    _, units = read(reader, camera.url(), tmp_path)
    assert units == START + SPS + START + PPS + START + SLICE


def test_single_packet_helpers_match_the_format() -> None:
    """The stand-in camera's own packets: twelve header bytes, then the unit."""

    packet = rtp(7, SLICE)
    assert struct.unpack("!BBH", packet[:4]) == (0x80, 96, 7) and packet[12:] == SLICE


def test_tls_loads_again_after_the_trust_file_appears(tmp_path: Path) -> None:
    ca = tmp_path / "trust.pem"
    binary = tmp_path / "tls-retry"
    result = subprocess.run(
        ["cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-D_DEFAULT_SOURCE",
         "-D_POSIX_C_SOURCE=200809L", f'-DC300X_LIVECAM_CA_FILE="{ca}"',
         str(NATIVE / "test/livecam_tls_retry_test.c"), str(NATIVE / "src/livecam_tls.c"),
         "-pthread", "-ldl", "-o", str(binary)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr
    cert, key = tmp_path / "ca.pem", tmp_path / "ca.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=ca",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=10)
    # The program reads the marker file after its first open: it is created by renaming only afterwards.
    marker = tmp_path / "go"
    process = subprocess.Popen([str(binary), str(marker)], stdout=subprocess.PIPE, text=True)
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "first=0"
    ca.write_bytes(cert.read_bytes())
    marker.write_text("go")
    assert process.stdout.readline().strip() == "second=1"
    assert process.wait(timeout=10) == 0

"""A stand-in camera for the live camera view: an RTSP server that sends H.264.

It speaks what the agent's client asks of go2rtc: DESCRIBE, SETUP on the
connection itself (interleaved), PLAY, and then RTP packets between replies.
"""

from __future__ import annotations

import base64
import contextlib
import socket
import ssl
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

SPS = bytes.fromhex("6742c01e") + b"\x11" * 8
PPS = bytes.fromhex("68ce3c80")
KEY_FRAME = b"\x65" + bytes(range(256)) * 12
SLICE = b"\x41" + b"\x22" * 40
START = b"\0\0\0\1"


def rtp(sequence: int, payload: bytes, *, payload_type: int = 96, padding: int = 0,
        extension: bytes = b"", marker: bool = False) -> bytes:
    first = 0x80 | (0x20 if padding else 0) | (0x10 if extension else 0)
    second = payload_type | (0x80 if marker else 0)
    header = struct.pack("!BBHII", first, second, sequence & 0xFFFF, 1234, 0x1020)
    if extension:
        header += struct.pack("!HH", 0xBEDE, len(extension) // 4) + extension
    tail = b"\0" * (padding - 1) + bytes([padding]) if padding else b""
    return header + payload + tail


def interleaved(channel: int, packet: bytes) -> bytes:
    return b"$" + struct.pack("!BH", channel, len(packet)) + packet


def fragments(unit: bytes, size: int) -> list[bytes]:
    """The unit as FU-A pieces of at most `size` bytes of it each."""

    body = unit[1:]
    pieces = [body[at:at + size] for at in range(0, len(body), size)]
    out = []
    for index, piece in enumerate(pieces):
        flags = (0x80 if index == 0 else 0) | (0x40 if index == len(pieces) - 1 else 0)
        out.append(bytes([(unit[0] & 0xE0) | 28, flags | (unit[0] & 0x1F)]) + piece)
    return out


def picture_packets(first_sequence: int = 0) -> list[bytes]:
    """Parameter sets in one packet, a key frame in pieces, one more picture."""

    stap = b"\x18" + b"".join(struct.pack("!H", len(unit)) + unit for unit in (SPS, PPS))
    payloads = [stap, *fragments(KEY_FRAME, 1000), SLICE]
    return [rtp(first_sequence + index, payload) for index, payload in enumerate(payloads)]


PICTURE = START + SPS + START + PPS + START + KEY_FRAME + START + SLICE


def sdp(*, video: str = "H264/90000", sets: bool = False, control: str = "trackID=0") -> str:
    fmtp = "a=fmtp:96 packetization-mode=1"
    if sets:
        fmtp += ";sprop-parameter-sets=" + ",".join(base64.b64encode(unit).decode() for unit in (SPS, PPS))
    return "\r\n".join([
        "v=0", "o=- 0 0 IN IP4 127.0.0.1", "s=camera", "t=0 0",
        "m=audio 0 RTP/AVP 0", "a=control:trackID=1",
        "m=video 0 RTP/AVP 96", f"a=rtpmap:96 {video}", fmtp, f"a=control:{control}", "",
    ])


@dataclass
class Camera:
    """One listening camera; `requests` holds what its clients sent, in order."""

    describe_status: str = "200 OK"
    description: str = field(default_factory=sdp)
    channel: int = 0
    session_timeout: int = 60
    content_base: str = ""
    # What follows the reply to PLAY: bytes to send, or None to close.
    stream: list[bytes | None] = field(default_factory=lambda: [
        interleaved(0, packet) for packet in picture_packets()])
    # Sent again and again while the client stays, for a view that runs.
    repeat: bytes = b""
    # Or a new picture every 50 ms, made when it is sent: frame(index).
    frame: Callable[[int], bytes] | None = None
    requests: list[str] = field(default_factory=list)
    connections: int = 0
    closed: threading.Event = field(default_factory=threading.Event)
    tls_context: ssl.SSLContext | None = None

    def __post_init__(self) -> None:
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(4)
        self.port = self._server.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def url(self, path: str = "/front", *, user: str = "") -> str:
        scheme = "rtsps" if self.tls_context else "rtsp"
        return f"{scheme}://{user + '@' if user else ''}127.0.0.1:{self.port}{path}"

    def stop(self) -> None:
        self._stop.set()
        # Wakes the accepting thread: a close alone leaves it listening.
        with contextlib.suppress(OSError):
            self._server.shutdown(socket.SHUT_RDWR)
        self._server.close()
        self._thread.join(timeout=5)

    def methods(self) -> list[str]:
        return [request.split(" ", 1)[0] for request in self.requests]

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _reply(self, client: socket.socket, request: str, status: str, headers: list[str],
               body: str = "") -> None:
        cseq = next(line for line in request.split("\r\n") if line.lower().startswith("cseq:"))
        lines = [f"RTSP/1.0 {status}", cseq, *headers]
        if body:
            lines.append(f"Content-Length: {len(body)}")
        client.sendall(("\r\n".join(lines) + "\r\n\r\n" + body).encode())

    def _serve(self, client: socket.socket) -> None:
        data = b""
        try:
            if self.tls_context:
                client = self.tls_context.wrap_socket(client, server_side=True)
            while not self._stop.is_set():
                while b"\r\n\r\n" not in data:
                    chunk = client.recv(4096)
                    if not chunk:
                        return
                    data += chunk
                text, data = data.split(b"\r\n\r\n", 1)
                request = text.decode()
                self.requests.append(request)
                method = request.split(" ", 1)[0]
                if method == "DESCRIBE":
                    if self.describe_status != "200 OK":
                        self._reply(client, request, self.describe_status, [])
                        continue
                    base = self.content_base or request.split(" ")[1] + "/"
                    self._reply(client, request, "200 OK",
                                ["Content-Type: application/sdp", f"Content-Base: {base}"], self.description)
                elif method == "SETUP":
                    self._reply(client, request, "200 OK", [
                        f"Session: 4711;timeout={self.session_timeout}",
                        f"Transport: RTP/AVP/TCP;unicast;interleaved={self.channel}-{self.channel + 1}"])
                elif method == "PLAY":
                    self._reply(client, request, "200 OK", ["Session: 4711"])
                    for part in self.stream:
                        if part is None:
                            return
                        client.sendall(part)
                    if self.repeat or self.frame is not None:
                        threading.Thread(target=self._repeat, args=(client,), daemon=True).start()
                else:
                    self._reply(client, request, "200 OK", ["Public: DESCRIBE, SETUP, PLAY, TEARDOWN"])
        except OSError:
            return
        finally:
            self.closed.set()
            client.close()

    def _repeat(self, client: socket.socket) -> None:
        index = 0
        try:
            while not self._stop.wait(0.05):
                client.sendall(self.repeat if self.frame is None else self.frame(index))
                index += 1
        except OSError:
            return

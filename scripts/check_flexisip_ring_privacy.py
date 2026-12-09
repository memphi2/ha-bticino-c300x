"""Replay a synthetic split ring on loopback with a locally held stock Flexisip ARM binary."""

from __future__ import annotations

import argparse
import asyncio
import socket
import ssl
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass
from email.message import Message
from email.parser import BytesHeaderParser
from pathlib import Path
from urllib.parse import unquote_to_bytes

LOCAL = "127.0.0.1"
HA_HOST = "127.0.0.2"
DOMAIN = "station.test"
HA_USER = "homeassistant-private-test"
HA_CONTACT = "ha-contact-marker"
GROUP = f"alluser@{DOMAIN}"
CALL_ID = "ring-test@station.test"
TIMEOUT = 4
LIMIT = 65536
OFFER = (b"v=0\r\no=door 1 1 IN IP4 127.0.0.1\r\ns=synthetic-door-ring\r\n"
         b"c=IN IP4 127.0.0.1\r\nt=0 0\r\nm=video 42000 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n")


@dataclass
class SipMessage:
    start: str
    headers: Message
    body: bytes

    def field(self, name: str) -> str:
        value = self.headers[name]
        assert value, f"Missing {name} in {self.start}"
        return value


def parse_headers(raw: bytes) -> tuple[str, Message, int]:
    start, _, fields = raw.partition(b"\r\n")
    headers = BytesHeaderParser().parsebytes(fields)
    sizes = headers.get_all("Content-Length", []) + headers.get_all("l", [])
    assert len(sizes) == 1 and sizes[0].isdigit(), "Missing or ambiguous SIP body length"
    length = int(sizes[0])
    assert length <= LIMIT, "Oversized SIP body"
    return start.decode("ascii"), headers, length


async def datagram(sock: socket.socket) -> SipMessage:
    raw, peer = await asyncio.get_running_loop().sock_recvfrom(sock, LIMIT)
    assert peer[0] == LOCAL
    header, separator, body = raw.partition(b"\r\n\r\n")
    start, headers, length = parse_headers(header)
    assert separator and len(body) == length, "Incomplete SIP datagram"
    return SipMessage(start, headers, body)


async def cloud_request(stream: asyncio.StreamReader) -> SipMessage | None:
    """Read exactly one entire TLS message, including any body split across records."""
    try:
        header = await stream.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as error:
        assert not error.partial, "Incomplete SIP headers on TLS"
        return None
    start, headers, length = parse_headers(header)
    body = await stream.readexactly(length)
    complete = unquote_to_bytes(header + body).lower()
    for marker in ("homeassistant", HA_CONTACT, HA_HOST, "ha-private-tag"):
        assert marker.encode() not in complete, f"HA identity in cloud {start.split()[0]}"
    message = SipMessage(start, headers, body)
    assert message.field("Call-ID") == CALL_ID
    return message


def packet(start: str, fields: list[str], body: bytes = b"") -> bytes:
    lines = [start, *fields, f"Content-Length: {len(body)}", "", ""]
    return "\r\n".join(lines).encode("ascii") + body


def reply(req: SipMessage, status: str, tag: str, contact: str | None = None) -> bytes:
    fields = [f"Via: {v}" for v in req.headers.get_all("Via", [])]
    fields += [f"Record-Route: {v}" for v in req.headers.get_all("Record-Route", [])]
    to = req.field("To")
    fields += [f"From: {req.field('From')}", f"To: {to}" + ("" if ";tag=" in to else f";tag={tag}"),
               f"Call-ID: {req.field('Call-ID')}", f"CSeq: {req.field('CSeq')}"]
    if contact:
        fields.append(f"Contact: <sip:{contact}>")
    return packet(f"SIP/2.0 {status}", fields)


def bound(stack: ExitStack, kind: int, host: str = LOCAL) -> socket.socket:
    sock = stack.enter_context(socket.socket(socket.AF_INET, kind))
    sock.bind((host, 0))
    sock.setblocking(False)
    return sock


def request(sock: socket.socket, peer: tuple[str, int], method: str, user: str,
            contact: str, *, to: str | None = None) -> None:
    register = method == "REGISTER"
    host, port = sock.getsockname()
    target = DOMAIN if register else GROUP
    ident = f"reg-{user}" if register else "ring"
    recipient = to or f"<sip:{user + '@' + DOMAIN if register else GROUP}>"
    fields = [f"Via: SIP/2.0/UDP {host}:{port};branch=z9hG4bK{ident};rport", "Max-Forwards: 70",
              f"From: <sip:{user}@{DOMAIN}>;tag=tag-{ident}",
              f"To: {recipient}",
              f"Call-ID: {ident}@{DOMAIN}" if register else f"Call-ID: {CALL_ID}", f"CSeq: 1 {method}"]
    if register or method == "INVITE":
        fields.append(f"Contact: <sip:{contact}@{host}:{port}>")
    if register:
        fields.append("Expires: 300")
    if method == "INVITE":
        fields.append("Content-Type: application/sdp")
    sock.sendto(packet(f"{method} sip:{target} SIP/2.0", fields, OFFER if method == "INVITE" else b""), peer)


def expect_method(msg: SipMessage, method: str) -> None:
    assert msg.start.startswith(f"{method} ") and msg.field("CSeq") == f"1 {method}", msg.start
    assert msg.field("Call-ID") == CALL_ID


class PhoneBranch:
    """Audit every TLS stream, including follow-ups after the caller cancelled."""

    def __init__(self) -> None:
        self.offered = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.methods: list[str] = []
        self.invites: dict[str, SipMessage] = {}
        self.targets: set[str] = set()

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        assert writer.get_extra_info("peername")[0] == LOCAL
        try:
            while (msg := await cloud_request(reader)) is not None:
                method = msg.start.split()[0]
                expect_method(msg, method)
                self.methods.append(method)
                via = msg.field("Via").split(";branch=", 1)[1].split(";")[0]
                if method == "INVITE":
                    assert msg.body == OFFER
                    self.invites[via] = msg
                    destinations = msg.start + " " + str(msg.headers.get("X-Target-Uris", ""))
                    self.targets.update(name for name in ("phone-1", "phone-2") if f"sip:{name}@" in destinations)
                    writer.write(reply(msg, "180 Ringing", "phone"))
                    self.offered.set()
                elif method == "CANCEL":
                    invite = self.invites.pop(via)
                    writer.write(reply(msg, "200 OK", "phone") + reply(invite, "487 Request Terminated", "phone"))
                    if not self.invites:
                        self.cancelled.set()
                else:
                    assert method == "ACK", f"Unexpected cloud request: {method}"
                await writer.drain()
        finally:
            writer.close()


async def replay(root: Path, directory: Path, tls: ssl.SSLContext, registered: bool, aliases: int) -> list[str]:
    with ExitStack() as stack:
        caller = bound(stack, socket.SOCK_DGRAM)
        ha = bound(stack, socket.SOCK_DGRAM, HA_HOST)
        cloud = bound(stack, socket.SOCK_STREAM)
        cloud.listen()
        with ExitStack() as reservations:
            peer = bound(reservations, socket.SOCK_DGRAM).getsockname()
            tls_port = bound(reservations, socket.SOCK_STREAM).getsockname()[1]
        route = directory / "routes.conf"
        apps = [f"<sip:phone-{n}@{DOMAIN}>" for n in range(1, aliases + 1)]
        route.write_text(f"# c300x smartphone + Home Assistant\n<sip:{GROUP}> " +
                         ", ".join([*apps, f"<sip:{HA_USER}@{DOMAIN}>"]) + "\n" +
                         "".join(f"{app} <sip:{LOCAL}:{cloud.getsockname()[1]};transport=tls>\n" for app in apps))
        domains = directory / "domains.conf"
        domains.touch()
        config = directory / "flexisip.conf"
        config.write_text(f"""[global]
aliases={DOMAIN}
transports=sip:{LOCAL}:{peer[1]};transport=udp sips:{LOCAL}:{tls_port};tls-verify-outgoing=1
tls-certificates-dir={directory}/
[inter-domain-connections]
domain-registrations={domains}
[module::Registrar]
enabled=true
reg-domains={DOMAIN}
db-implementation=internal
static-records-file={route}
[module::Authentication]
enabled=false
[module::Router]
allow-target-factorization=true
fork-late=true
[module::MediaRelay]
enabled=false
[module::DoSProtection]
enabled=false
""")
        log = stack.enter_context((directory / "proxy.log").open("wb"))
        phone = PhoneBranch()
        async with asyncio.timeout(3 * TIMEOUT), asyncio.TaskGroup() as group:
            def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                group.create_task(phone.serve(reader, writer))

            async with await asyncio.start_server(accept, sock=cloud, ssl=tls, limit=LIMIT):
                proc = await asyncio.create_subprocess_exec(
                    "qemu-arm", "-L", str(root), "-E", f"LD_LIBRARY_PATH={root}/usr/lib:{root}/lib",
                    str(root / "usr/bin/flexisip"), "-d", "-c", str(config), cwd=directory,
                    stdout=log, stderr=subprocess.STDOUT,
                )
                try:
                    # The caller's REGISTER acknowledges startup without registering HA.
                    while proc.returncode is None:
                        request(caller, peer, "REGISTER", "door", "door")
                        try:
                            if (await asyncio.wait_for(datagram(caller), 0.3)).start.startswith("SIP/2.0 200 "):
                                break
                        except TimeoutError:
                            continue
                    else:
                        raise RuntimeError("Flexisip did not start with the supplied local root")
                    await ring(caller, ha, peer, phone, registered)
                finally:
                    if proc.returncode is None:
                        proc.terminate()
                        try:
                            await asyncio.wait_for(proc.wait(), 2)
                        except TimeoutError:
                            proc.kill()
                            await proc.wait()
        assert phone.targets == {f"phone-{i}" for i in range(1, aliases + 1)}, phone.targets
        assert not phone.invites and phone.cancelled.is_set()
        return phone.methods


async def ring(caller: socket.socket, ha: socket.socket, peer: tuple[str, int], phone: PhoneBranch,
               registered: bool) -> None:
    if registered:
        request(ha, peer, "REGISTER", HA_USER, HA_CONTACT)
        assert (await datagram(ha)).start.startswith("SIP/2.0 200 ")
    request(caller, peer, "INVITE", "door", "door")
    await phone.offered.wait()
    if registered:
        local = await datagram(ha)
        expect_method(local, "INVITE")
        contact = f"{HA_CONTACT}@{HA_HOST}:{ha.getsockname()[1]}"
        assert local.start == f"INVITE sip:{contact} SIP/2.0" and local.body == OFFER
        ha.sendto(reply(local, "180 Ringing", "ha-private-tag", contact), peer)
    while not (await datagram(caller)).start.startswith("SIP/2.0 180 "):
        pass
    request(caller, peer, "CANCEL", "door", "door")
    if registered:
        cancel = await datagram(ha)
        expect_method(cancel, "CANCEL")
        ha.sendto(reply(cancel, "200 OK", "ha-private-tag"), peer)
        ha.sendto(reply(local, "487 Request Terminated", "ha-private-tag"), peer)
    await phone.cancelled.wait()
    final = await datagram(caller)
    while not final.start.startswith("SIP/2.0 487 "):
        final = await datagram(caller)
    request(caller, peer, "ACK", "door", "door", to=final.field("To"))
    if registered:
        expect_method(await datagram(ha), "ACK")
    # Allow queued final/ACK traffic through before closing the test proxy.
    await asyncio.sleep(0.25)
    if not registered:
        try:
            ha.recvfrom(LIMIT)
        except BlockingIOError:
            pass
        else:
            raise AssertionError("Unregistered HA received a SIP datagram")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    if not __debug__:
        parser.error("Run without -O: assertions enforce the privacy and delivery checks")
    parser.add_argument("--rootfs", type=Path, required=True, help="Local extracted firmware root (never downloaded)")
    root = parser.parse_args().rootfs.resolve(strict=True)
    if not (root / "usr/bin/flexisip").is_file():
        parser.error("This root has no usr/bin/flexisip")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        key, cert = directory / "key.pem", directory / "cafile.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1,DNS:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        (directory / "agent.pem").write_bytes(cert.read_bytes() + key.read_bytes())
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = tls.maximum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key)
        for aliases in (1, 2):
            for registered in (True, False):
                methods = asyncio.run(replay(root, directory, tls, registered, aliases))
                state = "registered" if registered else "unregistered"
                sys.stdout.write(f"phone aliases: {aliases}, HA {state}: cloud {'/'.join(methods)}; no HA marker\n")


if __name__ == "__main__":
    main()

"""Private TLS ingress. Only enrolled devices can reach the addressed transport."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Interface
import logging
import os
import re
import socket

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response

from marvin.core.config import atomic_write
from marvin.core.link import PATH, encode
from . import enrollment
from .link import LINK_CONCURRENCY
from .metadata import Metadata
from .n8n.history import read_file
from .n8n.runtime import private, serve

PORT = 8769
JOIN = "/v1/enroll"


def network(cidr):
    address = IPv4Interface(cidr)
    for ip in (address.network.network_address, address.network.broadcast_address):
        if ip.is_loopback or ip.is_unspecified:
            raise ValueError("invalid_address")
        private(str(ip))
    if address.network.prefixlen < 16 or address.ip in (address.network.network_address, address.network.broadcast_address):
        raise ValueError("invalid_address")
    return address


def identity(directory, address):
    directory.mkdir(mode=0o700, exist_ok=True)
    file = directory / "device.pem"
    try:
        bundle = read_file(file)
    except FileNotFoundError:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Marvin Server")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=3650))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
                .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .sign(key, hashes.SHA256()))
        bundle = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        atomic_write(file, bundle)
    cert = x509.load_pem_x509_certificate(bundle)
    if address not in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress):
        raise ValueError("address_changed")
    return file, cert.fingerprint(hashes.SHA256()).hex()


class PrivateLink:
    def __init__(self, devices, address, fingerprint, port):
        self.devices = devices
        self.funnel = ""
        self.portal = None
        self.address, self.pin = address, fingerprint
        self.host = f"{address.ip}:{port}"
        self.ticket = None
        self.announce = None
        self.metadata = Metadata(devices.app, lambda: [row for row in devices.clients()
                                                       if isinstance(row, enrollment.Paired)])

    def offer(self, group):
        if self.announce:
            self.announce.cancel()
        self.ticket = enrollment.Ticket(self.devices.server, group)
        if not self.address.ip.is_loopback:
            self.announce = asyncio.create_task(self.advertise(self.ticket))
        return self.ticket

    def announcement(self, ticket):
        # Discovery is a hint. Only an owner-provided pin may authorize the first TLS connection.
        return encode(dict(marvin=1, host=self.host, pin=self.pin, server=ticket.server, invitation=ticket.invitation))

    async def advertise(self, ticket):
        payload = self.announcement(ticket)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.bind((str(self.address.ip), 0))
                sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sender.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
                sender.setblocking(False)
                address = (str(self.address.network.broadcast_address), PORT)
                while self.ticket is ticket and ticket.active:
                    await asyncio.get_running_loop().sock_sendto(sender, payload, address)
                    await asyncio.sleep(3)
        except OSError:
            # Wi-Fi isolation and VPN routes may prohibit broadcast. QR and URLs still work.
            return

    async def join(self, receive):
        ticket = self.ticket
        if not ticket or not ticket.active:
            raise PermissionError
        data = bytearray()
        async with asyncio.timeout(5):
            while True:
                chunk = await receive()
                if chunk["type"] != "http.request":
                    raise ValueError
                data.extend(chunk["body"])
                if len(data) > 4096:
                    raise ValueError
                if not chunk.get("more_body"):
                    break
        if ticket is not self.ticket or self.devices.private_link is not self:
            raise PermissionError
        claim = enrollment.Claim.model_validate_json(data)
        return ticket.redeem(claim, self.devices.store, self.devices.legacy())

    async def __call__(self, scope, receive, send):
        headers = Headers(scope=scope)
        path = scope["path"]
        result = Response(status_code=403)
        try:
            if (self.devices.private_link is not self or scope["scheme"] != "https" or headers.getlist("host") != [self.host]
                    or IPv4Address(scope["client"][0]) not in self.address.network
                    or scope["raw_path"] != path.encode()
                    or any(k in {"forwarded", "origin", "cookie", "x-real-ip"} or k.startswith("x-forwarded-")
                           for k in headers)):
                raise PermissionError
            if (path == JOIN and scope["method"] == "POST" and not scope["query_string"]
                    and headers.getlist("content-type") == ["application/json"]):
                result = JSONResponse(await self.join(receive))
            elif path in (PATH, "/v1/device", "/v1/tools"):
                endpoint = self.devices if path == PATH else self.metadata
                return await endpoint(scope, receive, send, private_host=self.host)
        except (ValueError, KeyError, TypeError, TimeoutError, InvalidSignature, PermissionError):
            pass
        result.headers["Cache-Control"] = "private, no-store"
        await result(scope, receive, send)


class DeviceIngress:
    def __init__(self, link, host):
        self.link, self.host = link, host

    async def __call__(self, scope, receive, send):
        if (scope["scheme"] == "https" and scope["client"][0] == "127.0.0.1"
                and self.link.devices.private_link is self.link and self.link.funnel == self.host
                and scope["path"] == PATH):
            return await self.link.devices(scope, receive, send, private_host=self.host, remote=self.link)
        await Response(status_code=403, headers={"Cache-Control": "no-store"})(scope, receive, send)


@asynccontextmanager
async def away(link, file, host, ports):
    from .portal import Portal

    async with AsyncExitStack() as stack:
        if host:
            try:
                label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
                if not re.fullmatch(rf"{label}\.{label}\.ts\.net", host):
                    raise ValueError
                app = DeviceIngress(link, host)
                portal = Portal(link, host, file.parent / "portal.token")
                for port, endpoint, options in ((ports[0], app, {"ssl_certfile": str(file)}),
                                                (ports[1], portal, {})):
                    sock = stack.enter_context(socket.socket())
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("127.0.0.1", port))
                    await stack.enter_async_context(serve(endpoint, sock, **options))
                    if endpoint is app:
                        link.funnel = host
                        link.remote_port = sock.getsockname()[1]
                    else:
                        link.portal = portal
                        link.portal_port = sock.getsockname()[1]
            except (ValueError, OSError):
                logging.getLogger(__name__).warning("External device route unavailable")
        try:
            yield
        finally:
            link.funnel = ""
            link.portal = None


@asynccontextmanager
async def listener(devices, address, directory, port=PORT, *, funnel="", ports=(18769, 18770)):
    file, pin = await asyncio.to_thread(identity, directory, address.ip)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((str(address.ip), port))
        app = PrivateLink(devices, address, pin, sock.getsockname()[1])
        async with (serve(app, sock, limit_concurrency=LINK_CONCURRENCY, ssl_certfile=str(file)),
                    away(app, file, funnel, ports)):
            if devices.private_network is None or devices.private_network.enabled:
                devices.private_link = app
            try:
                yield app
            finally:
                app.ticket = None
                devices.private_link = None
                if app.announce:
                    app.announce.cancel()
                    await asyncio.gather(app.announce, return_exceptions=True)


class Network:
    def __init__(self, devices, cidr, directory):
        self.devices, self.directory = devices, directory
        self.address = network(cidr)
        self.enabled = devices.store.run(lambda db: bool(db.execute(
            "SELECT 1 FROM local_preferences WHERE name='server.device_network' AND value=?", (cidr,)).fetchone()))
        self.changed = asyncio.Event()
        self.failed = False

    def set_enabled(self, enabled):
        from marvin.core.storage import audit

        def update(db):
            if enabled:
                db.execute("INSERT OR REPLACE INTO local_preferences VALUES ('server.device_network', ?)",
                           (str(self.address),))
            else:
                db.execute("DELETE FROM local_preferences WHERE name='server.device_network'")
            audit(db, "network.enable" if enabled else "network.disable", self.devices.server)

        self.devices.store.run(update)
        self.enabled = enabled
        if not enabled:
            self.devices.private_link = None
            for device, session in list(self.devices.sessions.items()):
                if isinstance(session.row, enrollment.Paired):
                    self.devices.sessions.pop(device)
                    self.devices.watch.closed(device, False)
        self.changed.set()

    async def run(self):
        while True:
            self.changed.clear()
            if not self.enabled:
                await self.changed.wait()
                continue
            try:
                async with listener(self.devices, self.address, self.directory,
                                    funnel=os.environ.get("MARVIN_DEVICE_FUNNEL", "")):
                    self.failed = False
                    await self.changed.wait()
            except (OSError, ValueError):
                self.failed = True
                try:
                    await asyncio.wait_for(self.changed.wait(), 15)
                except TimeoutError:
                    pass


@asynccontextmanager
async def managed(devices, cidr, directory):
    service = devices.private_network = Network(devices, cidr, directory)
    task = asyncio.create_task(service.run())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        devices.private_network = None

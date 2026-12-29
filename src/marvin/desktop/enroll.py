"""Private first connection. Discovery never sends credentials, including the code."""

import asyncio
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import re
import secrets
import socket
import ssl
from typing import Literal

import httpx
from cryptography import x509
from pydantic import Field

from marvin.core.config import Model
from marvin.core.link import encode
from marvin.core.metadata import DeviceID, Digest, Request

PORT = 8769
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
FUNNEL = re.compile(rf"{LABEL}\.{LABEL}\.ts\.net")


def portal_url(host, request, ticket):
    if (not FUNNEL.fullmatch(host) or not request or not isinstance(ticket, dict)
            or ticket.get("request") != request or not isinstance(ticket.get("ticket"), str)
            or not re.fullmatch("[0-9a-f]{64}", ticket["ticket"])):
        raise ValueError("invalid portal response")
    return f"https://{host}:8443/start#" + ticket["ticket"]


class PrivateInvitation(Model):
    client: Request
    device_id: DeviceID
    certificate: str = Field(max_length=8192)
    token: str = Field(pattern=r"^md1_[a-f0-9]{64}$", repr=False)
    link_token: str = Field(pattern=r"^sc1_[a-f0-9]{64}$", repr=False)

    def context(self):
        return ssl.create_default_context(cadata=self.certificate)

    def remote_context(self, address):
        # The private, self-signed leaf is the only trust anchor. The DNS name
        # selects the raw TLS route, while identity remains the enrolled IP.
        cert = x509.load_pem_x509_certificate(self.certificate.encode())
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if IPv4Address(address) not in names.get_values_for_type(x509.IPAddress):
            raise ValueError("certificate")
        context = self.context()
        context.check_hostname = False
        return context

    async def verify_leaf(self, event, info):
        if event == "connection.start_tls.complete":
            tls = info["return_value"].get_extra_info("ssl_object")
            if not tls or not secrets.compare_digest(tls.getpeercert(binary_form=True),
                                                     ssl.PEM_cert_to_DER_cert(self.certificate)):
                raise httpx.ConnectError("Unexpected device certificate")


class Offer(Model):
    marvin: Literal[1]
    host: str = Field(max_length=24)
    pin: Digest
    server: DeviceID
    invitation: Digest

    def address(self):
        host, port = self.host.split(":")
        ip = IPv4Address(host)
        if port != str(PORT) or not any(ip in IPv4Network(net) for net in
                                        ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12")):
            raise ValueError
        return str(ip)


def parse_link(value):
    match = re.fullmatch(r"marvin://pair/([0-9.:]+)#([a-f0-9]+)/([a-f0-9-]+)/([a-f0-9]+)/([0-9]{6})", value.strip())
    if not match:
        raise ValueError
    host, pin, server, invitation, code = match.groups()
    offer = Offer(marvin=1, host=host, pin=pin, server=server, invitation=invitation)
    offer.address()
    return offer, code


async def discover():
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.bind(("", PORT))
        async with asyncio.timeout(7):
            while True:
                data, peer = await loop.sock_recvfrom(sock, 1024)
                try:
                    offer = Offer.model_validate_json(data)
                    if offer.address() == peer[0]:
                        return offer
                except ValueError:
                    continue


async def certificate(offer):
    # No application data on this connection. Before sending the code, pin the
    # exact owner-selected leaf and let the next handshake check SAN and expiry.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    _, writer = await asyncio.open_connection(offer.address(), PORT, ssl=context)
    try:
        leaf = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        if not secrets.compare_digest(sha256(leaf).hexdigest(), offer.pin):
            raise ValueError("certificate")
        return ssl.DER_cert_to_PEM_cert(leaf)
    finally:
        writer.close()
        await writer.wait_closed()


def claim(offer, code, client, key, pem):
    if offer.server == client.device_id or not re.fullmatch("[0-9]{6}", code):
        raise ValueError
    invitation = PrivateInvitation(client=client, device_id=offer.server, certificate=pem,
                                   token="md1_" + secrets.token_hex(32), link_token="sc1_" + secrets.token_hex(32))
    data = dict(server=offer.server, invitation=offer.invitation, code=code, kind="windows",
                device_id=client.device_id, label=client.label, key=client.key,
                digest=sha256(invitation.token.encode()).hexdigest(),
                link_digest=sha256(invitation.link_token.encode()).hexdigest())
    data["signature"] = key.sign(b"marvin-join-v1\0" + encode(data)).hex()
    return invitation, data


async def register(offer, invitation, body):
    async with httpx.AsyncClient(base_url="https://" + offer.host, verify=invitation.context(),
                                 trust_env=False, timeout=5) as http:
        async with http.stream("POST", "/v1/enroll", json=body, headers={"Accept-Encoding": "identity"}) as response:
            if response.status_code == 403:
                raise ValueError("invalid_code")
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_raw():
                raw.extend(chunk)
                if len(raw) > 1024:
                    raise ValueError
            if json.loads(raw) != dict(version=1, server=offer.server, device_id=invitation.client.device_id, accepted=True):
                raise ValueError("wrong_target")

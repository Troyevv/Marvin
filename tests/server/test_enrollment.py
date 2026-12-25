"""Private TLS onboarding and reconnect using fresh signed P5 frames."""

from base64 import b64encode
from hashlib import sha256
from ipaddress import IPv4Interface
from pathlib import Path
import ssl
import re
from types import SimpleNamespace
import tempfile
import unittest
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
import httpx

from marvin.core.link import PATH, Frame, proof, encode
from marvin.core.metadata import public_key
from marvin.server import enrollment, household, private_link
import test_link


class Enrollment(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route

    async def test_network_opt_in(self):
        devices = self.app.gateway.devices
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        address = "192.168.9.9/24"
        net = private_link.Network(devices, address, root)
        self.assertFalse(net.enabled)
        net.set_enabled(True)
        self.assertTrue(private_link.Network(devices, address, root).enabled)
        self.assertFalse(private_link.Network(devices, "192.168.9.10/24", root).enabled)
        net.set_enabled(False)
        self.assertFalse(private_link.Network(devices, address, root).enabled)

    async def test_offer(self):
        for cidr in ("127.0.0.1/8", "192.168.9.9/0", "8.8.8.8/24", "192.168.9.255/24"):
            with self.assertRaises(ValueError):
                private_link.network(cidr)
        self.assertEqual(private_link.network("192.168.9.9/24").network.prefixlen, 24)
        devices = self.app.gateway.devices
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        link = await self.enterAsyncContext(private_link.listener(devices, IPv4Interface("127.0.0.1/8"), root, port=0))
        cert = (root / "device.pem").read_text().split("-----BEGIN PRIVATE KEY-----")[0]
        self.assertEqual(sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest(), link.pin)
        tls = ssl.create_default_context(cadata=cert)
        http = await self.enterAsyncContext(httpx.AsyncClient(base_url="https://" + link.host, trust_env=False, verify=tls))
        self.assertEqual((await http.get("/mcp")).status_code, 403)
        devices.store.run(household.change, 0, {}, "create", "", "Первый")
        group, = devices.store.run(household.read).profiles
        from marvin.server.household_owner import panel
        from marvin.server.n8n.owner import FAMILY

        challenges = {}
        owner = SimpleNamespace(session=lambda token: challenges, shell=SimpleNamespace(core=self.core), origin="https://test")

        def submit(action, target="", value=""):
            html = panel(owner, "owner", None, FAMILY).body.decode()
            nonce = re.search('name="challenge" value="([^"]+)"', html)[1]
            response = panel(owner, "owner", dict(action=action, target=target, value=value,
                                                 challenge=nonce), FAMILY)
            self.assertEqual(response.status_code, 303)
            return panel(owner, "owner", None, FAMILY).body.decode()

        for kind in ("phone", "windows"):
            if kind == "phone":
                key = ec.generate_private_key(ec.SECP256R1())
                public = b64encode(key.public_key().public_bytes(
                    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

                def sign(message):
                    return key.sign(message, ec.ECDSA(hashes.SHA256())).hex()
            else:
                key = ed25519.Ed25519PrivateKey.generate()
                public = public_key(key.public_key())

                def sign(message):
                    return key.sign(message).hex()

            device = str(uuid4())
            token = "md1_" + sha256(uuid4().bytes).hexdigest()
            digest = sha256(token.encode()).hexdigest()
            secret = sha256(uuid4().bytes).hexdigest()

            def body(ticket, code=None):
                data = dict(server=devices.server, device_id=device, key=public, kind=kind, label="Дом",
                            digest=digest, link_digest=secret, code=code or ticket.code, invitation=ticket.invitation)
                return dict(data, signature=sign(b"marvin-join-v1\0" + encode(data)))

            old = link.offer(group)
            old.deadline = 0
            self.assertEqual((await http.post(private_link.JOIN, json=body(old))).status_code, 403)
            old = link.offer(group)
            wrong = "123456" if old.code != "123456" else "234567"
            for _ in range(5):
                self.assertEqual((await http.post(private_link.JOIN, json=body(old, wrong))).status_code, 403)
            self.assertEqual((await http.post(private_link.JOIN, json=body(old))).status_code, 403)
            submit("offer", value=group)
            cancelled = body(link.ticket)
            submit("cancel")
            self.assertEqual((await http.post(private_link.JOIN, json=cancelled)).status_code, 403)
            view = submit("offer", value=group)
            grant = link.ticket
            # Navigation icons are also SVG. Only the invitation contains a pairing QR.
            qr = re.search(r'<div class="qr">(<svg\b.*?</svg>)</div>', view, re.S)
            self.assertIsNotNone(qr)
            self.assertIn(grant.invitation, view)
            self.assertIn(grant.code, view)
            self.assertIn(link.pin, view)
            import json
            self.assertEqual(set(json.loads(link.announcement(grant))),
                             {"marvin", "host", "pin", "server", "invitation"})
            data = body(grant)
            self.assertEqual((await http.post(private_link.JOIN, json=data, headers={"Origin": "https://foreign.test"})).status_code, 403)
            wrong_key = dict(data, signature="00"*64)
            self.assertEqual((await http.post(private_link.JOIN, json=wrong_key)).status_code, 403)
            self.assertEqual((await http.post(private_link.JOIN, json=data)).status_code, 200)
            self.assertEqual((await http.post(private_link.JOIN, json=data)).status_code, 403)
            self.assertEqual(next(d for d in devices.roster() if d["device_id"] == device)["profile_id"], group)

            async def post(action, instance, session=None):
                frame = Frame(server=devices.server, device=device, action=action, sequence=int(bool(session)),
                              instance=instance, session=session)
                raw = frame.model_dump_json(exclude_none=True).encode()
                headers = {"X-Marvin-Proof": sign(raw), "X-Marvin-Link": proof(secret, raw)}
                return await http.post(PATH, content=raw, headers=headers)

            import time
            from marvin.core.metadata import proof as metadata_proof

            stamp = str(int(time.time()))
            headers = {"Authorization": "Bearer " + token, "X-Marvin-Desktop": device, "X-Marvin-Time": stamp,
                       "X-Marvin-Proof": sign(metadata_proof(devices.server, device, token, "/v1/device", stamp))}
            self.assertEqual((await http.get("/v1/device", headers=headers)).json()["device_id"], devices.server)
            first = str(uuid4())
            session = (await post("open", first)).json()["session"]
            self.assertEqual((await post("close", first, session)).status_code, 200)
            self.assertNotEqual((await post("open", str(uuid4()))).json()["session"], session)
            forgotten = submit("forget", target=device)
            self.assertNotIn(qr[1], forgotten)
            self.assertNotIn('class="qr"', forgotten)
            self.assertNotIn("marvin://pair/", forgotten)
            self.assertNotIn(grant.invitation, forgotten)
            self.assertEqual((await http.get("/v1/device", headers=headers)).status_code, 403)
            self.assertEqual((await post("open", str(uuid4()))).status_code, 403)

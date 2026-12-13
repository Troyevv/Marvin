"""Authenticated ASGI transport against the installed headless Core."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.link import PATH, STATUS, Frame, proof, revision
from marvin.core.metadata import LINK_HOST, Request, public_key
from marvin.server.link import listener
from marvin.server.pairing import add
from marvin.server.runtime import open_core
from marvin.server.transport import local_server


class Devices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = self.enterContext(open_core(path / "state"))
        self.core.set_policy("server_read", "session")
        server, _ = await self.enterAsyncContext(local_server(self.core, 0))
        self.app = server.config.app
        self.rows, self.peers = [], []
        host = public_key(Ed25519PrivateKey.generate().public_key())
        for version in [2, 2, 1]:
            key = Ed25519PrivateKey.generate()
            req = Request(version=version, device_id=str(uuid4()), label="Desktop", key=public_key(key.public_key()))
            self.rows, invite = add(self.rows, req, self.core.device_id, host, 22)
            self.peers.append((invite, key, str(uuid4())))
        port = await self.enterAsyncContext(listener(self.app, port=0, clients=lambda: self.rows))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False))

    def post(self, i, action="open", session=None, sequence=0, signer=None, *, metadata=False, **fields):
        invite, key, instance = self.peers[i]
        token = invite.token if metadata else invite.link_token
        if signer is not None:
            key = self.peers[signer][1]
        body = Frame(server=invite.device_id, device=invite.client.device_id, instance=instance, session=session,
                     sequence=sequence, action=action, **fields).model_dump_json().encode()
        digest = sha256(token.encode()).hexdigest()
        return self.http.post(PATH, content=body, headers={"Host": LINK_HOST, "X-Marvin-Proof": key.sign(body).hex(),
                                                         "X-Marvin-Link": proof(digest, body)})

    async def test_old_scope_key_swap_cross_session_replay_and_revoke(self):
        for i in [0, 2]:
            self.assertEqual((await self.post(i, metadata=True)).status_code, 403)
        self.assertEqual((await self.post(0, signer=1)).status_code, 403)
        a, b = [(await self.post(i)).json()["session"] for i in [0, 1]]
        self.assertEqual((await self.post(1, "close", a, 1)).status_code, 409)
        self.assertEqual((await self.post(0, "rename", a, 1, label="PC")).status_code, 200)
        self.assertEqual((await self.post(0, "revoke", a, 1)).status_code, 409)
        self.assertEqual((await self.post(0, "revoke", a, 2)).status_code, 200)
        self.assertEqual((await self.post(0)).status_code, 403)
        self.assertEqual(len(self.app.gateway.devices.roster()), 1)
        self.assertEqual((await self.post(1, "close", b, 1)).status_code, 200)

    async def test_only_status_in_probe_and_exact_reply(self):
        session = (await self.post(0)).json()["session"]
        tools = [dict(name=STATUS, read=True)]
        check = await self.post(0, "check", session, 1, tools=tools, revision=revision(tools))
        call = check.json()["call"]
        self.assertEqual(call["name"], STATUS)
        self.assertEqual(call["device_id"], self.rows[0].device_id)
        self.assertFalse(any(row["online"] for row in self.app.gateway.devices.roster()))
        self.assertEqual((await self.post(0, "reply", session, 2, result={"ok": True})).status_code, 400)
        self.rows.pop(0)
        self.assertEqual((await self.post(0, "reply", session, 3,
                                          result={"request_id": call["request_id"], "ok": True})).status_code, 403)

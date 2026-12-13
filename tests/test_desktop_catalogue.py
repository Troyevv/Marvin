"""Portable Desktop tests with an isolated replacement for the Windows profile protector."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core.metadata import Device, Invitation, Request, fingerprint, public_key
from marvin.core.models import now
from marvin.desktop import catalogue as desktop


class CatalogueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(desktop, "protect_key", lambda data: data.encode()[::-1]))
        self.enterContext(patch.object(desktop, "read_key", lambda *args: args[-1][::-1].decode()))
        self.client = desktop.Catalogue(self.root)
        self.client.start()
        self.assertIsNone(self.client.task)
        self.assertFalse(self.client.path.exists())
        self.req = Request.model_validate_json(self.client.begin("Ноутбук")["request"])
        self.host = public_key(Ed25519PrivateKey.generate().public_key())
        self.reply = Invitation(client=self.req, device_id=str(uuid4()), host_key=self.host,
                                port=22, token="md1_" + "1" * 64)
        self.device = Device(version=1, device_id=self.reply.device_id, instance_id=str(uuid4()),
                             label="Beelink", observed_at=now(), state="connected")

    async def test_no_trust_before_independent_check_and_stable_identity(self):
        answer = self.reply.model_dump_json()
        for address in ("127.0.0.1", "8.8.8.8", "metadata", "-oProxyCommand=bad", "0.0.0.0"):
            with self.assertRaises(ValueError):
                self.client.inspect(address, answer)
        self.client.inspect("192.168.1.25", answer)
        with self.assertRaises(ValueError):
            await self.client.confirm(fingerprint(self.req.key))
        self.assertFalse((self.client.path / "connection").exists())
        self.assertIsNone(self.client.task)
        with patch.object(self.client, "start"):
            await self.client.confirm(fingerprint(self.host))
        self.assertTrue((self.client.path / "connection").is_file())
        await self.client.forget()
        second = desktop.Catalogue(self.root)
        renamed = Request.model_validate_json(second.begin("Другое имя")["request"])
        self.assertEqual(self.req.device_id, renamed.device_id)
        self.assertEqual(self.req.key, renamed.key)
        with self.assertRaises(ValueError):
            second.inspect("10.0.0.2", answer)

    async def test_mismatch_blocks_until_reconfigured(self):
        self.client.inspect("10.0.0.2", self.reply.model_dump_json())
        with patch.object(self.client, "session", side_effect=desktop.Mismatch("device")):
            await self.client.confirm(fingerprint(self.host))
            await self.client.task
        second = desktop.Catalogue(self.root)
        second.start()
        self.assertEqual((second.state, second.reason), ("offline", "device"))
        self.assertIsNone(second.task)

    async def feed(self, responses, previous=None):
        def handler(request):
            self.assertEqual(request.headers["Host"], "127.0.0.1:8767")
            self.assertEqual(request.method, "GET")
            status, data = responses.pop(0)
            raw = json.dumps(data).encode()
            return httpx.Response(status, stream=httpx.ByteStream(raw), headers={"ETag": '"rev"'})

        async with httpx.AsyncClient(base_url="http://127.0.0.1:33333", transport=httpx.MockTransport(handler)) as http:
            return await desktop.fetch(http, self.reply, self.client.key, previous)

    async def test_conflict_restarts_once_and_never_joins_revisions(self):
        device = (200, self.device.model_dump())
        item = dict(name="stale", title="Снимок", description="Сводка", permissions=[], effect="read",
                    input_schema={}, output_schema={})
        page = dict(version=1, device_id=self.reply.device_id, catalogue_revision="a"*64,
                    items=[item], next_cursor="a"*64)
        stale = [(200, page), (409, {})]
        fresh = (200, dict(page, catalogue_revision="b"*64, items=[dict(item, name="new")], next_cursor=None))
        data = await self.feed([device, *stale, fresh])
        self.assertEqual([row["name"] for row in data.items], ["new"])
        self.assertEqual((await self.feed([device, (304, {})], data)).items, data.items)
        with self.assertRaises(ConnectionError):
            await self.feed([device, *stale, *stale])
        with self.assertRaises(desktop.Mismatch):
            await self.feed([device, (200, dict(page, device_id=str(uuid4())))])
        with self.assertRaises(desktop.Mismatch):
            await self.feed([(200, dict(self.device.model_dump(), device_id=str(uuid4())))])

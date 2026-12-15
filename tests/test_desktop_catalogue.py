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

    async def test_launch_failure_leaves_no_plaintext_or_workspace(self):
        self.client.inspect("10.0.0.2", self.reply.model_dump_json())
        self.client.connection = self.client.candidate
        before = set(self.client.path.iterdir())

        def fail(args, env, root):
            self.assertTrue((root / "identity").is_file())
            raise OSError("spawn failed")

        with patch.object(desktop.tunnel, "spawn", fail), self.assertRaisesRegex(OSError, "spawn failed"):
            await self.client.session()
        self.assertEqual(set(self.client.path.iterdir()), before)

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

    async def test_trusted_runtime_ipc_without_a_network_wait_or_tunnel_change(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import Mock
        from pydantic import TypeAdapter
        from marvin.core import ipc
        from marvin.runtime import Management

        token = "a" * 64
        tunnel = Mock()
        manager = Management(self.root, None, SimpleNamespace(is_alive=lambda: True, panel_token=token),
                             tunnel, None, None)
        manager.catalogue = self.client
        self.addAsyncCleanup(self.client.stop)
        commands = TypeAdapter(ipc.Command)

        async def call(op, **fields):
            cmd = commands.validate_python({"op": "server_" + op, "panel_token": token, **fields})
            return await manager.handle(cmd)

        with self.assertRaises(ValueError):
            commands.validate_python({"op": "server_catalogue"})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await call("forget", panel_token="b"*64)
        draft = await call("pair_begin", label=self.req.label)
        self.assertEqual(Request.model_validate_json(draft["request"]), self.req)
        check = await call("pair_inspect", address="10.1.1.1", answer=self.reply.model_dump_json())
        self.assertNotIn(self.reply.token, str(check))
        with self.assertRaises(ValueError):
            await call("pair_confirm", fingerprint=fingerprint(self.req.key))
        self.assertIsNone(self.client.task)
        network = asyncio.Event()
        with patch.object(self.client, "session", network.wait):
            result = await call("pair_confirm", fingerprint=fingerprint(self.host))
            self.assertEqual(result["state"], "connecting")
            self.assertFalse(self.client.task.done())
            self.client.snapshot = desktop.Snapshot(device=self.device, etag="rev", items=[
                dict(name=f"tool_{i}", title=f"Служба {i}", description="События") for i in range(12)])
            self.client.update("offline", "network")
            self.client.retry_delay = 8
            view = await call("catalogue", query="СЛУЖБА 11")
            self.assertEqual(view["items"][0]["name"], "tool_11")
            self.assertEqual((view["count"], view["total"], view["retry"]), (1, 12, 8))
            self.assertEqual(len((await call("catalogue", page=1))["items"]), 4)
            self.assertTrue((await call("refresh"))["refreshing"])
            self.assertNotIn(self.reply.token, str(view))
            self.assertEqual((await call("forget"))["state"], "unpaired")
            self.assertIsNone(self.client.task)
            self.assertFalse(network.is_set())
        self.assertFalse(tunnel.mock_calls)

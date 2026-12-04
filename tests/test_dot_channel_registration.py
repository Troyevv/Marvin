"""Exercise registration, independent consent and key rotation over the MCP HTTP endpoint."""
import asyncio
import base64
import json
import time
import unittest
from contextlib import asynccontextmanager

import httpx
import test_dot

from marvin.mcp.dot_events import install_events


class ChannelRegistrationTests(unittest.IsolatedAsyncioTestCase):
    setUp = test_dot.DotTests.setUp
    open_dot = test_dot.DotTests.open_dot

    @asynccontextmanager
    async def transport(self):
        app = self.mcp.streamable_http_app()
        headers = {"x-marvin-transport": "test-forwarder", "accept": "application/json, text/event-stream"}
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=install_events(app, self.mcp, self.requests)),
            base_url="http://127.0.0.1:8765", headers=headers
        ) as client:
            async def rpc(method, params):
                response = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                response.raise_for_status()
                return response.json()
            yield rpc

    def channels(self):
        return self.requests, self.requests.briefings, self.requests.proactive

    async def register(self, rpc):
        for grant in ("dot_events", "dot_proactive"):
            self.access.set_policy(grant, "always")
        def echo(sub, body, event, check):
            check()
            return 200, json.dumps({"challenge": body["challenge"]}).encode()
        tasks, params = [], []
        for i, channel in enumerate(self.channels()):
            channel.sender = echo
            delivery = dict(mode="webhook", url=f"https://example.org/test-channel-{i}",
                            secret="whsec_" + base64.b64encode(bytes([i+1])*32).decode())
            params.append(dict(name=channel.name, delivery=delivery))
            tasks.append(asyncio.create_task(rpc("events/subscribe", params[-1])))
        async with asyncio.timeout(5):
            while not all(c.pending_url for c in self.channels()):
                await asyncio.sleep(.01)
        for channel in reversed(self.channels()):
            channel.approve(channel.pending_url)
        results = await asyncio.gather(*tasks)
        self.assertEqual(len({row["result"]["id"] for row in results}), 3)
        return params

    async def test_catalog_and_receiver_receipts_are_independent(self):
        async with self.transport() as rpc:
            for grant in ("dot_events", "dot_proactive"):
                self.access.set_policy(grant, "always")
            handshake = await rpc("initialize", {"protocolVersion":"2025-11-25",
                                  "clientInfo":{"name":"fixture", "version":"1"}, "capabilities":{}})
            self.assertIn("events", handshake["result"]["capabilities"])
            catalog = await rpc("events/list", {})
            self.assertEqual({d["name"] for d in catalog["result"]["events"]}, {c.name for c in self.channels()})
            for channel in self.channels():
                stages = [r["stage"] for r in channel.describe()["registration"]]
                self.assertIn("catalog.returned", stages)
                self.assertNotIn("events/subscribe", stages)
                self.assertFalse(channel.describe()["subscribed"])
            params = await self.register(rpc)
            for channel in self.channels():
                view = channel.describe()
                self.assertTrue(view["subscribed"])
                self.assertIsNotNone(view["registered_at"])
                self.assertIsNone(view["last_renewed_at"])
            self.assertIn("result", await rpc("events/subscribe", params[1]))
            self.assertIsNotNone(self.requests.briefings.describe()["last_renewed_at"])
            self.assertIsNone(self.requests.describe()["last_renewed_at"])
            self.assertIsNone(self.requests.proactive.describe()["last_renewed_at"])
            for channel, p in zip(self.channels(), params, strict=True):
                diagnostic = json.dumps(channel.describe()["registration"])
                self.assertNotIn(p["delivery"]["url"], diagnostic)
                self.assertNotIn(p["delivery"]["secret"], diagnostic)

    async def test_live_receiver_and_key_overlap_survive_rotation_refresh_and_restart(self):
        async with self.transport() as rpc:
            params = await self.register(rpc)
            receipts = []
            for channel, args in zip(self.channels(), params, strict=True):
                old = channel.sub
                original_key, correlation = old.key, old.reply_key
                args["delivery"]["secret"] = "whsec_" + base64.b64encode(b"r"*32).decode()
                self.assertIn("result", await rpc("events/subscribe", args))
                # A lawful in-flight delivery still belongs to the same receiver.
                channel.authorize(old)
                self.assertEqual(channel.sub.reply_key, correlation)
                until = channel.sub.rotate_until
                self.assertGreater(until, time.time())
                self.assertIn("result", await rpc("events/subscribe", args))
                view = channel.describe()
                receipts.append((original_key, correlation, until, view["registered_at"], view["last_renewed_at"]))
        await self.requests.close()
        self.open_dot()
        for channel, (old_key, correlation, until, registered, refreshed) in zip(self.channels(), receipts, strict=True):
            view = channel.describe()
            self.assertTrue(view["subscribed"])
            self.assertEqual((channel.sub.old_key, channel.sub.rotate_until), (old_key, until))
            self.assertEqual(channel.sub.reply_key, correlation)
            self.assertEqual((view["registered_at"], view["last_renewed_at"]), (registered, refreshed))

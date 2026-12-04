"""Catalog switch, real event registrations and receiver withdrawal on a disposable profile."""
import asyncio
import base64
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from marvin.core import ipc
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import Outbox, Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe
from marvin.runtime import Management
from marvin.ui.panel import RuntimePanel


class DotSubscriptionLifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stores = {n: Store(self.profile, n) for n in ("core", "dot")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.delivered = []
        self.open_runtime()
        await self.toggle(True)
        for grant in ("dot_read", "dot_events", "dot_proactive"):
            self.access.set_policy(grant, "always")
        self.access.set_policy("dot_image", "session")
        await asyncio.gather(*(self.subscribe(c) for c in self.channels))

    def open_runtime(self):
        self.access = LocalAccess(self.profile)
        host = Mock(access=self.access, panel_token="a" * 64)
        probe = Probe(None, host, self.access, Outbox(self.stores["core"]))
        self.registry = Registry(self.stores, EventBus(), self.access, probe=probe)
        self.module = self.registry.modules["dot"]
        self.addAsyncCleanup(self.module.stop)
        self.runtime = Management(self.profile, None, host, None, self.registry, Mock())
        self.runtime.dot, self.runtime.requests = self.module.service, self.module.requests
        requests = self.module.requests
        self.channels = [requests, requests.briefings, requests.proactive]
        for channel in self.channels:
            channel.sender = self.receive

    def receive(self, sub, body, event_id, check):
        check()
        if "challenge" in body:
            return 200, json.dumps({"challenge": body["challenge"]}).encode()
        self.delivered.append(body)
        return 202, b""

    async def toggle(self, enabled):
        calls = []
        def request(op, fields, *, key, trusted=False):
            if trusted:
                fields = dict(fields, panel_token=self.runtime.windows.panel_token)
            calls.append(ipc.ModuleRequest(op=op, **fields))
        view = SimpleNamespace(start_action=lambda key: True, busyChanged=Mock(), request=request)
        RuntimePanel.module(view, "dot", enabled)
        await self.runtime.handle(calls.pop())
        pending = self.runtime.transitions.get("dot")
        if pending:
            await pending[2]
        self.assertEqual(self.module.state, "running" if enabled else "stopped")

    async def subscribe(self, channel, *, ttl=3600000):
        uri = "https://example.org/" + channel.name
        params = {"name": channel.name, "ttlMs": ttl, "delivery": {
            "mode": "webhook", "url": uri,
            "secret": "whsec_" + base64.b64encode(b"L" * 32).decode()}}
        operation = asyncio.create_task(self.module.requests.rpc("events/subscribe", params))
        async with asyncio.timeout(4):
            while channel.pending_url != uri and not operation.done():
                await asyncio.sleep(.01)
        if channel.pending_url:
            channel.approve(uri)
        return await operation

    async def test_catalog_off_restart_and_two_restores_keep_identity_and_leases(self):
        requests = self.module.requests
        self.module.service.configure({"auto_show_answers": False})
        initial = [(c.sub.id, c.sub.grant_id, c.sub.expires) for c in self.channels]
        device = requests.device
        key = await requests.submit("before off")
        await asyncio.gather(*requests.jobs)
        data = dict(self.delivered[-1]["data"])
        self.assertEqual(requests.started(key, device, data["reply_token"]).state, "running")
        for cycle in range(2):
            await self.toggle(False)
            self.assertEqual(self.registry.settings()["dot"], 0)
            self.assertTrue(all(c.file.path.is_file() for c in self.channels), "ordinary switch deleted verified leases")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.module.requests.rpc("events/list", {})
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.module.requests.submit("while disabled")
            if cycle == 0:
                self.open_runtime()
                await self.registry.change("dot", self.registry.settings()["dot"])
                self.access.restore_policy()
                self.assertFalse(self.access.enabled("dot"))
            await self.toggle(True)
            self.assertTrue(all(c.describe()["subscribed"] for c in self.channels))
            self.assertEqual(initial, [(c.sub.id, c.sub.grant_id, c.sub.expires) for c in self.channels])
            self.assertEqual(self.module.requests.device, device)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.access.require("dot_image")
        row = self.module.service.request_history()["items"][0]
        self.assertEqual((row["id"], row["state"]), (key, "module_disabled"))
        self.assertFalse(self.module.service.local_snapshot()["preferences"]["auto_show_answers"])
        with self.assertRaises(ValueError):
            self.module.requests.complete(key, device, data["reply_token"], answer="stale")
        self.assertEqual([e["eventId"] for e in self.delivered if e["name"] == requests.name], [key])
        await self.module.requests.submit("after resume")
        await asyncio.gather(*self.module.requests.jobs)
        self.assertEqual(sum(e["name"] == requests.name for e in self.delivered), 2)

    async def test_receiver_revoke_is_terminal_before_timeout_and_independent(self):
        key = await self.module.requests.submit("in flight")
        await asyncio.gather(*self.module.requests.jobs)
        token = self.delivered[-1]["data"]["reply_token"]
        self.module.requests.started(key, self.module.requests.device, token)
        await self.runtime.handle(ipc.DotCommand(op="dot_panel", panel_token=self.runtime.windows.panel_token,
                                                  action="forget_callback"))
        row = self.module.service.request_history()["items"][0]
        self.assertEqual((row["id"], row["state"]), (key, "revoked"))
        await self.toggle(False)
        await self.toggle(True)
        self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False, True, True])
        await self.subscribe(self.module.requests)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.module.requests.complete(key, self.module.requests.device, token, answer="old")

    async def policy(self, grant, scope):
        calls = []
        def request(op, fields, *, key, trusted):
            self.assertTrue(trusted)
            calls.append(ipc.DotCommand(op=op, panel_token=self.runtime.windows.panel_token, **fields))
        view = SimpleNamespace(access=self.access, sync_grants=Mock(), accessChanged=Mock(), request=request)
        RuntimePanel.grantPolicy(view, grant, scope)
        for cmd in calls:
            await self.runtime.handle(cmd)

    async def test_dot_grant_revocation_cancels_accepted_request_and_only_affected_receivers(self):
        requests = self.module.requests
        key = await requests.submit("accepted before explicit revoke")
        await asyncio.gather(*requests.jobs)
        token = self.delivered[-1]["data"]["reply_token"]
        old_id = self.access.grant_identity("dot_events")
        await self.policy("dot_events", "denied")
        self.assertEqual(self.module.service.request_history()["items"][0]["state"], "revoked")
        with self.assertRaises(ValueError):
            requests.complete(key, requests.device, token, answer="late")
        await self.policy("dot_events", "always")
        self.assertNotEqual(self.access.grant_identity("dot_events"), old_id)
        await self.toggle(False)
        await self.toggle(True)
        self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False, False, True])

    async def test_expiry_while_off_requires_new_consent_and_proof_of_receiver(self):
        channel = self.channels[1]
        await self.subscribe(channel, ttl=100)
        expiry = channel.sub.expires
        await self.toggle(False)
        await asyncio.sleep(max(0, expiry - time.time()) + .02)
        await self.toggle(True)
        self.assertEqual([c.describe()["subscribed"] for c in self.channels], [True, False, True])
        self.assertEqual(channel.describe()["state"], "expired")
        original = channel.approve
        with patch.object(channel, "approve", wraps=original) as approve:
            await self.subscribe(channel)
        approve.assert_called_once()
        self.assertTrue(channel.describe()["subscribed"])

    async def test_generic_ipc_cannot_reopen_saved_authority_and_locked_file_cannot_resurrect(self):
        channel = self.module.requests
        old = channel.sub.id
        with patch.object(channel.file, "clear", side_effect=PermissionError("credential file locked")):
            await self.runtime.handle(ipc.DotCommand(op="dot_panel", action="forget_callback",
                                                     panel_token=self.runtime.windows.panel_token))
        await self.toggle(False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.runtime.handle(ipc.ModuleRequest(op="module", name="dot", running=True))
        self.open_runtime()
        await self.registry.change("dot", False)
        self.access.restore_policy()
        await self.toggle(True)
        self.assertFalse(self.module.requests.describe()["subscribed"])
        await self.subscribe(self.module.requests)
        self.assertEqual(self.module.requests.sub.id, old)
        await self.toggle(False)
        await self.toggle(True)
        self.assertTrue(self.module.requests.describe()["subscribed"])


    async def test_failed_replacement_challenge_never_restores_displaced_consent(self):
        channel = self.module.requests
        key = await channel.submit("old receiver")
        await asyncio.gather(*channel.jobs)
        token = self.delivered[-1]["data"]["reply_token"]
        replacement = "https://other.invalid/replacement"
        params = {"name": channel.name, "delivery": {"mode": "webhook", "url": replacement,
                  "secret": "whsec_" + base64.b64encode(b"B" * 32).decode()}}
        channel.sender = lambda *args: (403, b"")
        request = asyncio.create_task(channel.rpc("events/subscribe", params))
        async with asyncio.timeout(4):
            while channel.pending_url != replacement:
                await asyncio.sleep(.01)
        self.assertEqual(channel.started(key, channel.device, token).state, "running")
        await self.runtime.handle(ipc.DotCommand(op="dot_panel", action="approve_callback",
            key=replacement, panel_token=self.runtime.windows.panel_token))
        with self.assertRaisesRegex(ValueError, "challenge_failed"):
            await request
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            channel.complete(key, channel.device, token, answer="displaced receiver")
        self.assertEqual(self.module.service.request_history()["items"][0]["state"], "recipient_changed")
        await self.module.stop()
        self.open_runtime()
        await self.registry.change("dot", self.registry.settings()["dot"])
        self.access.restore_policy()
        self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False, True, True])

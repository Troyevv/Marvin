"""Exercise registration, independent consent and key rotation over the MCP HTTP endpoint."""
import asyncio
import base64
import json
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager, closing

import httpx
import test_dot

from marvin.dot.subscription import decode, encode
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
            async def rpc(method, params, tag="test-forwarder"):
                response = await client.post("/mcp", headers={"x-marvin-transport": tag}, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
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
            channel.approve(channel.pending_url, channel.describe().get("proposal_token"))
        results = await asyncio.gather(*tasks)
        self.assertEqual(len({row["result"]["id"] for row in results}), 3)
        return params

    async def test_granted_deadlines_and_unchanged_refresh(self):
        from datetime import datetime

        async with self.transport() as rpc:
            params = await self.register(rpc)
            for channel, args in zip(self.channels(), params, strict=True):
                original = channel.sub
                channel.approval_seconds = .05
                for days in (None, 1, 7, 30, 90, 365):
                    request = args if days is None else dict(args, ttlMs=days * 86400000)
                    seconds = (days or 30) * 86400
                    start = time.time()
                    result = (await rpc("events/subscribe", request))["result"]
                    deadline = datetime.fromisoformat(result["refreshBefore"]).timestamp()
                    self.assertAlmostEqual(deadline, channel.sub.expires, places=5)
                    self.assertLessEqual(start + seconds, deadline + .000001)
                    self.assertLessEqual(deadline, time.time() + seconds)
                    self.assertIs(original, channel.sub)
                before = channel.file.path.read_bytes()
                for ttl in (False, 0, -1, 1.5, 10**400):
                    result = await rpc("events/subscribe", dict(args, ttlMs=ttl))
                    self.assertEqual(result["error"]["message"], "invalid_argument")
                self.assertEqual(channel.file.path.read_bytes(), before)

    async def test_rotation_needs_a_bound_decision_and_rejection_preserves_lease(self):
        async with self.transport() as rpc:
            params = await self.register(rpc)
            for c, args in zip(self.channels(), params, strict=True):
                c.approval_seconds = .05
                old_key = c.sub.key
                args["delivery"]["secret"] = "whsec_" + base64.b64encode(b"n"*32).decode()
                error = await rpc("events/subscribe", args)
                self.assertEqual(error["error"]["message"], "approval_required")
                self.assertEqual(c.describe()["approval_reason"], "key_changed")
                token = c.describe()["proposal_token"]
                c.reject(c.pending_url, token)
                with self.assertRaisesRegex(ValueError, "stale_target"):
                    c.approve(args["delivery"]["url"], token)
                self.assertEqual(c.sub.key, old_key)
                self.assertTrue(c.describe()["subscribed"])
                self.assertFalse(c.pending_url)
                await rpc("events/subscribe", args)
                c.approve(c.pending_url, c.describe()["proposal_token"])
                args["delivery"]["secret"] = "whsec_" + base64.b64encode(b"z"*32).decode()
                self.assertIn("error", await rpc("events/subscribe", args))
                self.assertEqual(c.sub.key, old_key)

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
                self.assertIn("result", await test_dot.approve_rotation(channel, rpc, args))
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

    async def test_invalid_optional_receipt_does_not_discard_or_extend_verified_lease(self):
        async with self.transport() as rpc:
            await self.register(rpc)
        observed = []
        beyond_lease = max(c.sub.expires for c in self.channels()) + 1
        for channel, invalid in zip(self.channels(), (10**400, -1, beyond_lease), strict=True):
            observed.append((channel.sub.id, channel.sub.expires))
            receipt, = channel.file.path.parent.glob(channel.file.path.name + ".receipt-*")
            observation = decode(receipt.read_bytes())
            observation.update(registered_at=invalid, last_renewed_at=beyond_lease)
            receipt.write_bytes(encode(observation))
        await self.requests.close()
        self.open_dot()
        for channel, (sid, expires) in zip(self.channels(), observed, strict=True):
            view = channel.describe()
            self.assertTrue(view["subscribed"])
            self.assertEqual((channel.sub.id, view["lease_expires_at"]), (sid, expires))
            self.assertIsNone(view["registered_at"])
            self.assertIsNone(view["last_renewed_at"])

    async def test_reconnected_transport_keeps_leases_and_retries_only_live_delivery(self):
        async with self.transport() as rpc:
            params = await self.register(rpc)
            ids = [c.sub.id for c in self.channels()]
            self.window.tunnel.current_transport.side_effect = lambda tag: tag == "replacement-forwarder"
            for args in params:
                with self.assertNoLogs(level="WARNING"):
                    self.assertIn("error", await rpc("events/unsubscribe", args))
            catalog = await rpc("events/list", {}, tag="replacement-forwarder")
            self.assertEqual({d["name"] for d in catalog["result"]["events"]}, {c.name for c in self.channels()})
            for args, sid in zip(params, ids, strict=True):
                response = await rpc("events/subscribe", args, tag="replacement-forwarder")
                self.assertEqual(response["result"]["id"], sid)

        delivered = []

        def receiver(sub, body, event_id, check):
            check()
            delivered.append((event_id, body["data"]))
            if len(delivered) == 1:
                raise ConnectionError("fixture interruption")
            return 202, b""

        self.requests.sender = receiver
        key = await self.requests.submit("network recovery fixture")
        await asyncio.gather(*self.requests.jobs)
        self.assertEqual(len(delivered), 2)
        self.assertEqual(delivered[0], delivered[1])
        self.assertEqual(delivered[0][0], key)
        entry = self.dot.request_history()["items"][0]
        self.assertIsNotNone(entry["delivered_at"])
        self.assertIsNone(entry["started_at"])
        self.assertIsNone(entry["answered_at"])
        self.assertEqual([c.sub.id for c in self.channels()], ids)

    async def test_tunnel_replaced_during_challenge_preserves_verified_lease(self):
        async with self.transport() as rpc:
            args = (await self.register(rpc))[0]
            channel = self.requests
            previous = channel.sub
            deadline, key = previous.expires, previous.key
            args["delivery"]["secret"] = "whsec_" + base64.b64encode(b"x" * 32).decode()

            def disconnected_receiver(sub, body, event_id, check):
                self.window.tunnel.current_transport.side_effect = lambda tag: tag == "new-forwarder"
                check()
                return 200, json.dumps({"challenge": body["challenge"]}).encode()

            channel.sender = disconnected_receiver
            failed = await test_dot.approve_rotation(channel, rpc, args)
            self.assertEqual(failed["error"]["message"], "permission_denied")
            self.assertIs(channel.sub, previous)
            self.assertEqual((channel.sub.expires, channel.sub.key), (deadline, key))
            self.assertEqual(channel.describe()["state"], "registered")
            channel.sender = lambda sub, body, event_id, check: (200, json.dumps({"challenge": body["challenge"]}).encode())
            ok = await test_dot.approve_rotation(channel, rpc, args, tag="new-forwarder")
            self.assertEqual(ok["result"]["id"], previous.id)

    async def test_late_key_challenge_cannot_change_a_withdrawn_or_replaced_receiver(self):
        async with self.transport() as rpc:
            registrations = await self.register(rpc)
            for channel, original, outcome in zip(self.channels(), registrations, ("reject", "disconnect", "echo"), strict=True):
                with self.subTest(channel=channel.name, outcome=outcome):
                    replacement = dict(original, delivery=dict(original["delivery"], url="https://example.org/next"))
                    if outcome == "disconnect":
                        # The next address may still await a late local decision after approval_required.
                        channel.approval_seconds = .02
                        proposed = await rpc("events/subscribe", replacement)
                        self.assertEqual(proposed["error"]["message"], "approval_required")
                        next_token = channel.describe()["proposal_token"]
                    entered = asyncio.Event()
                    release = threading.Event()
                    loop = asyncio.get_running_loop()

                    def slow_challenge(sub, body, event_id, check):
                        check()
                        loop.call_soon_threadsafe(entered.set)
                        if not release.wait(5):
                            raise TimeoutError("fixture did not release the callback")
                        if outcome == "disconnect":
                            raise ConnectionError("fixture interrupted after withdrawal")
                        if outcome == "reject":
                            return 403, b""
                        return 200, json.dumps({"challenge": body["challenge"]}).encode()

                    channel.sender = slow_challenge
                    rotation = dict(original, delivery=dict(original["delivery"],
                                    secret="whsec_" + base64.b64encode(b"k" * 32).decode()))
                    if outcome == "disconnect":
                        channel.verified_until = 0
                        call = asyncio.create_task(rpc("events/subscribe", original))
                    else:
                        call = asyncio.create_task(test_dot.approve_rotation(channel, rpc, rotation))
                    try:
                        await asyncio.wait_for(entered.wait(), 3)
                        self.assertIn("result", await rpc("events/unsubscribe", original))
                        if outcome == "disconnect":
                            channel.approve(replacement["delivery"]["url"], next_token)
                        expected = "approved" if outcome == "disconnect" else "unsubscribed"
                        self.assertEqual(channel.describe()["state"], expected)
                    finally:
                        release.set()
                        result = await call
                    self.assertEqual(channel.describe()["state"], expected)
                    self.assertIsNone(channel.sub)
                    self.assertEqual(result["error"]["message"], "permission_denied")

    async def test_cancelled_challenge_worker_cannot_resume_under_a_new_same_address_lease(self):
        async with self.transport() as rpc:
            args = (await self.register(rpc))[0]
            channel = self.requests
            old_lease = channel.sub
            echo = channel.sender
            entered = asyncio.Event()
            release = threading.Event()
            loop = asyncio.get_running_loop()
            checked = loop.create_future()

            def delayed_write(sub, body, event_id, check):
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(5):
                    raise TimeoutError("fixture did not release the callback")
                try:
                    check()
                except ValueError as exc:
                    loop.call_soon_threadsafe(checked.set_result, str(exc))
                    raise
                loop.call_soon_threadsafe(checked.set_result, "allowed")
                return 200, json.dumps({"challenge": body["challenge"]}).encode()

            channel.sender = delayed_write
            args["delivery"]["secret"] = "whsec_" + base64.b64encode(b"v" * 32).decode()
            stale = asyncio.create_task(test_dot.approve_rotation(channel, rpc, args))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                stale.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await stale
                self.assertIn("result", await rpc("events/unsubscribe", args))
                channel.sender = echo
                current = asyncio.create_task(rpc("events/subscribe", args))
                async with asyncio.timeout(3):
                    while not channel.pending_url:
                        await asyncio.sleep(.01)
                channel.approve(channel.pending_url, channel.describe()["proposal_token"])
                self.assertIn("result", await current)
                self.assertEqual(channel.sub.id, old_lease.id)
                self.assertNotEqual(channel.sub.reply_key, old_lease.reply_key)
            finally:
                release.set()
            self.assertEqual(await asyncio.wait_for(checked, 3), "permission_denied")

    async def test_null_ttl_over_http_never_silently_upgrades_or_follows_another_receiver(self):
        async with self.transport() as rpc:
            args = (await self.register(rpc))[0]
            c = self.requests
            original = c.sub
            params = dict(args, ttlMs=None)
            c.approval_seconds = .03
            self.assertEqual((await rpc("events/subscribe", params))["error"]["message"], "approval_required")
            view = c.describe()
            self.assertTrue(view["subscribed"])
            self.assertIs(original, c.sub)
            self.assertNotIn(view["indefinite_token"], json.dumps(view["registration"]))
            c.approve(c.pending_url, view["proposal_token"])
            limited = await rpc("events/subscribe", params)
            self.assertIsNotNone(limited["result"]["refreshBefore"])
            self.assertIsNotNone(c.expiry_timer)
            self.assertEqual((await rpc("events/subscribe", params))["error"]["message"], "approval_required")
            with self.assertRaisesRegex(ValueError, "stale_target"):
                c.approve(c.pending_url, view["indefinite_token"])
            c.approve(c.pending_url, c.describe()["indefinite_token"])
            old_key = c.sub.reply_key
            result = await rpc("events/subscribe", params)
            self.assertIsNone(result["result"]["refreshBefore"])
            self.assertIs(c.sub, original)
            self.assertIsNone(c.expiry_timer)
            self.assertTrue(c.describe()["indefinite"])
            params["delivery"]["secret"] = "whsec_" + base64.b64encode(b"x"*32).decode()
            c.approval_seconds = 3
            self.assertIsNone((await test_dot.approve_rotation(c, rpc, params))["result"]["refreshBefore"])
            c.approval_seconds = .03
            self.assertEqual(c.sub.reply_key, old_key)
            replacement = dict(params, delivery=dict(params["delivery"], url="https://example.org/other"))
            self.assertIn("error", await rpc("events/subscribe", replacement))
            self.assertIs(c.sub, original)
            self.assertIn("result", await rpc("events/unsubscribe", params))
            self.assertFalse(c.describe()["subscribed"])
            self.assertIsNone(c.file.load())

    async def test_session_grant_and_missing_ttl_never_offer_an_indefinite_lease(self):
        async with self.transport() as rpc:
            args = (await self.register(rpc))[0]
            c = self.requests
            c.approval_seconds = .03
            for scope, extra in (("session", {"ttlMs": None}), ("always", {}), ("always", {"ttlMs": 60000})):
                c.reset()
                self.access.set_policy("dot_events", scope)
                params = args | extra
                self.assertIn("error", await rpc("events/subscribe", params))
                self.assertNotIn("indefinite_token", c.describe())
                c.approve(c.pending_url, c.describe()["proposal_token"])
                before = time.time()
                result = await rpc("events/subscribe", params)
                self.assertIsNotNone(result["result"]["refreshBefore"])
                limit = 60 if extra.get("ttlMs") else 30 * 86400
                self.assertLessEqual(before + limit, c.sub.expires)
                self.assertLessEqual(c.sub.expires, time.time() + limit)
                raw = decode(c.file.path.read_bytes())
                raw["expires"] = None
                c.file.path.write_bytes(encode(raw))
                with self.assertRaisesRegex(ValueError, "unreadable_subscription"):
                    c.file.load()

    async def test_old_launcher_pr_profile_rejects_every_event_mutation_over_http(self):
        # An installed Preview predating isolation still copies all credentials.
        from pathlib import Path
        from unittest.mock import patch, Mock
        from marvin.core.storage import Store
        from marvin.mcp.access import LocalAccess
        from marvin.updates import transaction as tx

        async with self.transport() as rpc:
            args = await self.register(rpc)
        old_device = self.requests.device
        await self.requests.close()
        directory = self.profile
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = root / "Marvin/pr-testing/session-fixture/profile"
        self.profile.parent.mkdir(parents=True)
        tx.duplicate_profile(directory, self.profile)
        # Close both candidate databases before removing the temporary directory.
        # The fixture's deferred cleanup must still see the original store.
        self.core = self.enterContext(closing(Store(self.profile, "core")))
        candidate = self.enterContext(closing(Store(self.profile, "dot")))
        self.enterContext(patch.object(self, "store", candidate))
        with patch.dict("os.environ", LOCALAPPDATA=str(root)):
            self.access = LocalAccess(self.profile)
            self.access.module("dot", True)
            self.access.restore_policy()
            self.open_dot()
        sender = Mock(side_effect=lambda sub, body, key, check: (200, json.dumps({"challenge":body["challenge"]}).encode()))
        for channel in self.channels():
            channel.sender = sender
            channel.approval_seconds = .02
        replies = []
        async with self.transport() as rpc:
            for method, options in (("events/subscribe", {}), ("events/subscribe", {"ttlMs":None}),
                                    ("events/unsubscribe", {})):
                results = await asyncio.gather(*(rpc(method, arg | options) for arg in args))
                replies.extend(results)
            hello = await rpc("initialize", {"protocolVersion":"2025-11-25",
                "clientInfo":{"name":"test","version":"1"}, "capabilities":{}})
            catalog = await rpc("events/list", {})
            tools = await rpc("tools/list", {})
        self.assertTrue(all(r.get("error", {}).get("message") == "busy" and "result" not in r for r in replies))
        self.assertNotIn("events", hello["result"]["capabilities"])
        self.assertFalse(catalog["result"]["events"])
        self.assertTrue(tools["result"]["tools"])
        self.assertNotEqual(old_device, self.requests.device)
        for channel in self.channels():
            self.assertIsNone(channel.parked)
            self.assertIsNone(channel.sub)
            self.assertFalse(channel.pending_url)
        sender.assert_not_called()

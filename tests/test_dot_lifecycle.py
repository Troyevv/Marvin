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

    def delivered_question(self, key):
        # The startup briefing shares this receiver and can arrive after submit().
        events = [event for event in self.delivered
                  if event["name"] == self.module.requests.name and event["eventId"] == key]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["data"]["request_id"], key)
        return events[0]["data"]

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

    async def subscribe(self, channel, *, ttl=3600000, indefinite=False):
        uri = "https://example.org/" + channel.name
        params = {"name": channel.name, "ttlMs": ttl, "delivery": {
            "mode": "webhook", "url": uri,
            "secret": "whsec_" + base64.b64encode(b"L" * 32).decode()}}
        operation = asyncio.create_task(self.module.requests.rpc("events/subscribe", params))
        async with asyncio.timeout(4):
            while channel.pending_url != uri and not operation.done():
                await asyncio.sleep(.01)
        if channel.pending_url:
            actions = {self.channels[0]: "approve_callback", self.channels[1]: "approve_briefing",
                       self.channels[2]: "approve_initiative"}
            await self.runtime.handle(ipc.DotCommand(
                op="dot_panel", action=actions[channel], key=uri,
                changes={"proposal_token": channel.describe().get("indefinite_token" if indefinite else "proposal_token")},
                panel_token=self.runtime.windows.panel_token,
            ))
        return await operation

    async def test_panel_diagnostics_omit_private_error_text_and_recover(self):
        command = ipc.DotCommand(op="dot_panel", action="read", panel_token=self.runtime.windows.panel_token)
        for stage, owner, method in (("local_snapshot", self.module.service, "local_snapshot"),
                                     ("projection", self.channels[-1], "snapshot")):
            with patch.object(owner, method, side_effect=ValueError("private")), self.assertLogs("marvin.runtime") as logs:
                for _ in range(2):
                    with self.assertRaises(ValueError):
                        await self.runtime.handle(command)
            self.assertEqual([r.getMessage() for r in logs.records], [f"dot_panel stage={stage} code=ValueError"])
            self.assertTrue((await self.runtime.handle(command))["enabled"])

    async def test_resumed_panel_reads_large_projection_after_publication(self):
        import sys
        from datetime import UTC, datetime, timedelta

        from PySide6.QtCore import QCoreApplication

        from marvin.core.command_plan import CommandPlan, CommandStep
        from marvin.core.operations import Operations
        from marvin.dot.briefing_editions import latest
        from marvin.dot.contracts import CATEGORIES, Report

        self.app = QCoreApplication.instance() or QCoreApplication([])
        now = datetime.now(UTC)
        revision = "a" * 64

        def publish(key, stamp, categories):
            cards = [dict(category=c, title=c, text="Сводка", provenance="test", observed_at=stamp)
                     for c in categories]
            if "steam" in categories:
                cards[-1].update(source_revision=revision, rich_response=dict(
                    version=1, blocks=[dict(type="heading", text="Игра недели", level=2)]))
            self.module.service.publish(Report(
                version=1, briefing_id=key, generated_at=stamp, timezone="UTC",
                valid_until=stamp + timedelta(hours=1), cards=cards,
            ), lambda: None)

        self.module.service.configure({"allowed": list(CATEGORIES), "steam_briefing": True})
        publish("yesterday", now - timedelta(days=1), ["system"])
        leases = [c.sub.id for c in self.channels]
        await self.module.stop()
        self.open_runtime()
        self.access.restore_policy()
        await self.toggle(True)
        self.assertTrue(all(c.describe()["subscribed"] for c in self.channels))
        self.assertEqual(leases, [c.sub.id for c in self.channels])
        steam = Mock(state="running")
        steam.briefing_access.return_value = {"revision": revision}
        steam.briefing_status.return_value = {"state": "available"}
        self.registry.modules["steam"] = steam
        self.module.service.steam_source = lambda: steam
        ops = Operations(self.stores["core"], None, Mock(), backend=Mock())
        self.runtime.jobs.operations = ops
        server = ipc.Server(self.profile, self.runtime.handle)
        server.start()
        self.addAsyncCleanup(server.close)

        async def read(key=""):
            # Match the separate panel process (blocking Qt socket calls may hold the GIL).
            client = await asyncio.create_subprocess_exec(
                sys.executable, "-c",
                "import json, sys; from pathlib import Path; from marvin.core import ipc; "
                "print(json.dumps(ipc.request(Path(sys.argv[1]), 'dot_panel', action='read', "
                "key=sys.argv[2], panel_token='a'*64)))", str(self.profile), key,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            data, err = await client.communicate()
            self.assertEqual(client.returncode, 0, err.decode(errors="replace"))
            return json.loads(data)

        self.assertEqual((await read())["report"]["briefing_id"], "yesterday")
        # Valid local plans appear in both recent and pending pages. Never execute them.
        ops.register_provider("windows_command", Mock())

        def build(oid, profile, expires):
            step = CommandStep(shell="powershell", cwd="C:\\", command="# " + "я" * 3900, timeout=1)
            return CommandPlan(operation_id=oid, profile=profile, expires=expires, steps=(step,))

        for i in range(10):
            ops.prepare_provider("windows_command", str(i), {}, build, 1)
        for channel in self.channels:
            for _ in range(32):
                channel.trace("capability.advertised")
        publish("today", now, [*CATEGORIES, "steam"])
        remote = latest(self.module.service, lambda: None).report
        self.assertEqual(len(remote.cards), 8)
        before = list(self.delivered)
        expected = await self.runtime.handle(ipc.DotCommand(
            op="dot_panel", action="read", panel_token=self.runtime.windows.panel_token))
        packet = ipc.Reply(version=1, id="a" * 32, result=expected)
        size = len(packet.model_dump_json().encode())
        self.assertGreater(size, ipc.REPLY_LIMIT)
        with self.subTest(reply_bytes=size):
            view = await read()
            self.assertEqual(view["report"]["briefing_id"], remote.briefing_id)
            self.assertEqual([c["category"] for c in view["report"]["cards"]], [c.category for c in remote.cards])
            self.assertEqual(view["initiative"]["operations"], expected["initiative"]["operations"])
            self.assertEqual(view["initiative"]["pending_operations"], expected["initiative"]["pending_operations"])
            self.assertEqual((await read("yesterday"))["report"]["briefing_id"], "yesterday")
            self.assertEqual((await read())["history"], view["history"])
            self.assertEqual(self.delivered, before)

    async def test_catalog_off_restart_and_two_restores_keep_identity_and_leases(self):
        requests = self.module.requests
        self.module.service.configure({"auto_show_answers": False})
        initial = [(c.sub.id, c.sub.grant_id, c.sub.expires) for c in self.channels]
        device = requests.device
        key = await requests.submit("before off")
        await asyncio.gather(*requests.jobs)
        data = dict(self.delivered_question(key))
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

    async def test_preview_manual_lease_renews_with_every_supported_signing_key_length(self):
        from dataclasses import replace

        original = self.module.requests.sub
        for length in (24, 64):
            with self.subTest(length=length):
                manual = self.module.requests
                # preview.31 stored only the signing key for its manual receiver.
                manual.file.save(replace(original, key=b"x" * length, correlation_key=None))
                await self.toggle(False)
                await self.toggle(True)
                self.assertTrue(manual.describe()["subscribed"])
                request = await manual.submit("before renewing the migrated lease")
                await asyncio.gather(*manual.jobs)
                token = self.delivered_question(request)["reply_token"]
                await self.subscribe(manual)
                self.assertEqual(manual.complete(request, manual.device, token, answer="ready").state, "answered")
                await self.toggle(False)
                await self.toggle(True)
                self.assertTrue(manual.describe()["subscribed"])

    async def test_receiver_revoke_is_terminal_before_timeout_and_independent(self):
        key = await self.module.requests.submit("in flight")
        await asyncio.gather(*self.module.requests.jobs)
        token = self.delivered_question(key)["reply_token"]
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
        view.closed = False
        view.access_pending = set()
        view.check_pending_consent = Mock()
        view.edit_grant = lambda *args: RuntimePanel.edit_grant(view, *args)
        def schedule(key, work, finished):
            work()
            finished(None)
        view.access_work = schedule
        RuntimePanel.grantPolicy(view, grant, scope)
        for cmd in calls:
            await self.runtime.handle(cmd)

    async def test_dot_grant_revocation_cancels_accepted_request_and_only_affected_receivers(self):
        requests = self.module.requests
        key = await requests.submit("accepted before explicit revoke")
        await asyncio.gather(*requests.jobs)
        token = self.delivered_question(key)["reply_token"]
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

    async def test_live_lease_expiry_retires_accepted_request_without_open_panel(self):
        channel = self.channels[0]
        now = time.time()
        # Use a fixed wall clock during registration and the real event loop for
        # its one-shot deadline. A slow CI runner cannot expire setup itself.
        with patch("marvin.core.receiver.time", wraps=time) as clock:
            clock.time.side_effect = lambda: now
            await self.subscribe(channel, ttl=250)
            await channel.submit("manual request before live lease expiration")
            await asyncio.gather(*channel.jobs)
            history = self.module.service.request_history
            self.assertEqual(history()["items"][0]["state"], "sent")
            now = channel.sub.expires + .01
            # No describe(), new registration, panel read or webhook arrives.
            async with asyncio.timeout(3):
                while history()["items"][0]["state"] != "lease_expired":
                    await asyncio.sleep(.025)
            self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False, True, True])
            self.assertEqual(channel.describe()["state"], "expired")
            self.assertEqual(sum(r["stage"] == "subscription.expired" for r in channel.diagnostics), 1)
            self.assertFalse(channel.tokens)
            await self.subscribe(channel)
            self.assertTrue(channel.describe()["subscribed"])
            self.assertEqual(history()["items"][0]["state"], "lease_expired")

    async def test_expiring_receiver_keeps_other_receivers_pending_approval(self):
        channel = self.channels[0]
        url = "https://test.invalid/next"
        params = {"name": channel.name, "delivery": {"mode": "webhook", "url": url,
                  "secret": "whsec_" + base64.b64encode(b"N" * 32).decode()}}
        now = time.time()
        with patch("marvin.core.receiver.time", wraps=time) as clock:
            clock.time.side_effect = lambda: now
            await self.subscribe(channel, ttl=250)
            proposal = asyncio.create_task(self.module.requests.rpc("events/subscribe", params))
            try:
                async with asyncio.timeout(3):
                    while channel.pending_url != url:
                        await asyncio.sleep(.01)
                token = channel.describe()["proposal_token"]
                now = channel.sub.expires + .01
                async with asyncio.timeout(3):
                    while channel.sub:
                        await asyncio.sleep(.025)
                pending = channel.describe()
                self.assertFalse(pending["subscribed"])
                self.assertEqual((pending["state"], pending["proposal_token"]), ("waiting_approval", token))
                await self.runtime.handle(ipc.DotCommand(op="dot_panel", action="approve_callback",
                    key=url, changes={"proposal_token": token}, panel_token=self.runtime.windows.panel_token))
                result = await proposal
                self.assertEqual((channel.sub.url, result["id"]), (url, channel.receiver_id(url)))
            finally:
                proposal.cancel()
                await asyncio.gather(proposal, return_exceptions=True)

    async def test_expiry_while_off_requires_new_consent_and_proof_of_receiver(self):
        channel = self.channels[1]
        # A slow encrypted save can outlive a 100 ms lease before shutdown.
        # Commit a valid lease, then cross its deadline only while offline.
        await self.subscribe(channel, ttl=60000)
        expiry = channel.sub.expires
        self.assertTrue(channel.describe()["subscribed"])
        await self.toggle(False)
        with patch.object(time, "time", return_value=expiry + 1):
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


    async def test_update_and_rollback_preserve_expired_consent_and_live_leases(self):
        from marvin.updates.service import Updates
        from marvin.updates import transaction as tx
        from marvin.updates.transaction import duplicate_profile, migrate

        self.channels[0].expire_lease(self.channels[0].sub.expires)
        original = self.profile
        expected = [c.file.load_consent() for c in self.channels]
        saved = [c.file.load() for c in self.channels]
        self.assertTrue(all(expected))
        await self.module.stop()
        candidate = Path(self.enterContext(tempfile.TemporaryDirectory())) / "trial"
        await asyncio.to_thread(duplicate_profile, original, candidate)
        await asyncio.to_thread(migrate, candidate)
        for location in (candidate, original):
            self.profile = location
            self.stores = {name: Store(location, name) for name in ("core", "dot")}
            for store in self.stores.values():
                self.addCleanup(store.close)
            self.open_runtime()
            await self.registry.change("dot", self.registry.settings()["dot"])
            self.access.restore_policy()
            self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False, True, True])
            # Exercise the actual owner descriptions, including a parked lease after migration.
            self.runtime.tunnel = SimpleNamespace(user_disconnected=False)
            self.runtime.jobs.stores = self.stores
            updates = Updates(self.runtime, 0)
            updates.view["current"] = "v1.1.0"
            updates.operation = dict(outcome="installed", phase="commit", target="v1.1.0", previous="v1.0.0",
                                     running=["dot"], stores=["core", "dot"], channel="Stable")
            with patch.object(tx, "PROFILE", location):
                result = updates.snapshot(True, True, [self.runtime.module_status(self.module)], dict(configured=False))["result"]
            self.assertEqual(result["status"], "partial")
            self.assertIn("Dot · Запросы: Подписка истекла", result["diagnostic"])
            self.assertEqual(result["diagnostic"].count(": Подключено"), 2)
            for forbidden in ("example.org", "https:", "whsec_", str(location)):
                self.assertNotIn(forbidden, result["diagnostic"])
            self.assertEqual([c.consent for c in self.channels], expected)
            self.assertEqual([c.file.load() for c in self.channels], saved)
            await self.module.stop()

    async def test_primary_write_failure_cannot_leave_unrevocable_consent(self):
        channel = self.channels[0]
        channel.reset()
        replace = Path.replace

        def locked(source, dest):
            if dest == channel.file.path:
                raise PermissionError("locked primary")
            return replace(source, dest)

        with patch.object(Path, "replace", locked), self.assertRaisesRegex(ValueError, "storage_unavailable"):
            await self.subscribe(channel)
        self.assertFalse(channel.describe()["subscribed"])
        self.assertTrue(channel.describe()["consent_saved"])
        channel.reset()
        self.assertIsNone(channel.file.load_consent())

    async def test_refresh_does_not_consume_pending_replacement_decision(self):
        channel = self.channels[0]
        params = {"name": channel.name, "delivery": {"mode": "webhook", "url": "https://example.org/other",
                  "secret": "whsec_" + base64.b64encode(b"B" * 32).decode()}}
        channel.approval_seconds = .04
        with self.assertRaisesRegex(ValueError, "approval_required"):
            await channel.rpc("events/subscribe", params)
        token = channel.describe()["proposal_token"]
        await channel.rpc("events/subscribe", {"name": channel.name, "delivery": {
            "mode": "webhook", "url": channel.sub.url,
            "secret": "whsec_" + base64.b64encode(channel.sub.key).decode()}})
        channel.approve(params["delivery"]["url"], token)
        await channel.rpc("events/subscribe", params)
        self.assertEqual(channel.sub.url, params["delivery"]["url"])

    async def test_rejection_expiry_and_queued_rotation_cannot_replace_a_withdrawal(self):
        for channel in self.channels:
            url = channel.sub.url
            params = {"name": channel.name, "delivery": {"url": url, "mode": "webhook",
                      "secret": "whsec_" + base64.b64encode(b"N" * 32).decode()}}
            for decision in ("reject", "expire", "unsubscribe"):
                first = asyncio.create_task(channel.rpc("events/subscribe", params))
                async with asyncio.timeout(3):
                    while not channel.pending_url:
                        await asyncio.sleep(.01)
                token = channel.describe()["proposal_token"]
                if decision == "reject":
                    await self.runtime.handle(ipc.DotCommand(
                        op="dot_panel", action="reject_receiver", key=url, panel_token=self.runtime.windows.panel_token,
                        changes={"event_name": channel.name, "proposal_token": token}))
                elif decision == "expire":
                    channel.proposal_until = time.monotonic() - 1
                    self.assertFalse(channel.describe()["pending_url"])
                    first.cancel()
                else:
                    queued = asyncio.create_task(channel.rpc("events/subscribe", params))
                    await asyncio.sleep(0)
                    await channel.rpc("events/unsubscribe", params)
                    with self.assertRaisesRegex(ValueError, "permission_denied"):
                        await asyncio.wait_for(queued, 2)
                with self.assertRaises((ValueError, asyncio.CancelledError)):
                    await first
                with self.assertRaisesRegex(ValueError, "stale_target"):
                    channel.approve(url, token)
                self.assertEqual(channel.describe()["subscribed"], decision != "unsubscribe")
                self.assertEqual(channel.describe()["consent_saved"], decision != "unsubscribe")

    async def test_panel_decision_is_bound_to_the_presented_registration_attempt(self):
        channel = self.module.requests
        url = "https://test.invalid/replacement"
        params = {"name": channel.name, "delivery": {"mode": "webhook", "url": url,
                  "secret": "whsec_" + base64.b64encode(b"N" * 32).decode()}}
        def view_command(action, **fields):
            return ipc.DotCommand(op="dot_panel", panel_token=self.runtime.windows.panel_token,
                                  action=action, **fields)

        async def proposal():
            previous = sum(item["stage"] == "approval.requested" for item in channel.diagnostics)
            job = asyncio.create_task(channel.rpc("events/subscribe", params))
            async with asyncio.timeout(3):
                while sum(item["stage"] == "approval.requested" for item in channel.diagnostics) == previous:
                    await asyncio.sleep(.01)
            snapshot = await self.runtime.handle(view_command("read"))
            return job, view_command("approve_callback", key=snapshot["pending_url"],
                                     changes={"proposal_token": snapshot.get("proposal_token")})

        first, old_click = await proposal()
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        second, current_click = await proposal()
        try:
            with self.assertRaisesRegex(ValueError, "stale_target"):
                await self.runtime.handle(old_click)
            self.assertFalse(second.done())
            with self.assertRaisesRegex(ValueError, "stale_target"):
                await self.runtime.handle(view_command("approve_callback", key=url))
            await self.runtime.handle(current_click)
            self.assertEqual((await second)["id"], channel.sub.id)
            self.assertEqual(channel.sub.url, url)
            self.assertNotIn(current_click.changes["proposal_token"], json.dumps(channel.describe()["registration"]))
        finally:
            if not second.done():
                second.cancel()
                await asyncio.gather(second, return_exceptions=True)

    async def test_failed_replacement_challenge_never_restores_displaced_consent(self):
        channel = self.module.requests
        key = await channel.submit("old receiver")
        await asyncio.gather(*channel.jobs)
        token = self.delivered_question(key)["reply_token"]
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
            key=replacement, changes={"proposal_token": channel.describe()["proposal_token"]},
            panel_token=self.runtime.windows.panel_token))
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

    async def test_pr_testing_restores_three_leases_and_keeps_profile_decisions_isolated(self):
        from marvin.pr_testing.session import copy_profile

        def leases():
            return [(c.sub.id, c.sub.grant_id, c.sub.expires)
                    if c.describe()["subscribed"] else None for c in self.channels]

        original = self.profile, self.stores
        registered = leases()
        consent = [c.file.consent_path.read_bytes() for c in self.channels]
        device = self.module.requests.device
        self.module.service.configure({"frequency": "always"})
        self.module.requests.proactive.configure({"level": "active"})
        await self.module.stop()

        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "candidate"
        await asyncio.to_thread(copy_profile, original[0], self.profile)
        self.stores = {n: Store(self.profile, n) for n in ("core", "dot")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.open_runtime()
        await self.registry.change("dot", self.registry.settings()["dot"])
        self.access.restore_policy()
        # PR Testing no longer exercises the owner's live receivers.
        self.assertEqual(leases(), [None] * 3)
        self.assertNotEqual(self.module.requests.device, device)
        self.assertFalse(list(self.profile.glob("*subscription.bin*")))
        self.assertTrue(all(c.describe()["state"] == "pr_testing" for c in self.channels))
        self.assertEqual(self.module.service.local_snapshot()["preferences"]["frequency"], "new")
        self.assertEqual(self.module.requests.proactive.snapshot()["policy"]["level"], "off")
        with self.assertRaises(ValueError):
            await self.module.requests.submit("no delivery")
        # The history may contain a cancelled full-start request from the donor.
        previous = self.module.requests.briefings.snapshot()
        self.assertFalse(self.module.requests.briefings.request(True))
        self.assertEqual(self.module.requests.briefings.snapshot(), previous)
        self.assertNotIn(previous.get("state"), {"waiting","waiting_registration","sending","retry","running"})
        await self.toggle(False)

        self.profile, self.stores = original
        self.open_runtime()
        await self.registry.change("dot", self.registry.settings()["dot"])
        self.access.restore_policy()
        self.assertEqual(self.module.state, "running")
        self.assertEqual(leases(), registered)
        self.assertEqual([c.file.consent_path.read_bytes() for c in self.channels], consent)
        self.assertTrue(all(c.describe()["consent_saved"] for c in self.channels))
        self.assertEqual(self.module.requests.device, device)
        self.assertEqual(self.module.service.local_snapshot()["preferences"]["frequency"], "always")
        self.assertEqual(self.module.requests.proactive.snapshot()["policy"]["level"], "active")

    async def test_long_pr_session_expires_only_due_leases_then_requires_real_registration(self):
        from marvin.pr_testing.session import copy_profile

        q, b, e = self.channels
        await self.subscribe(q, ttl=None, indefinite=True)
        await self.subscribe(e, ttl=60_000)
        ids = [(c.sub.id, c.sub.grant_id, c.sub.expires, c.sub.reply_key) for c in self.channels]
        original = self.profile, self.stores
        self.module.service.configure({"frequency":"new"})
        await self.module.stop()
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory())) / "candidate"
        await asyncio.to_thread(copy_profile, original[0], self.profile)
        self.stores = {n: Store(self.profile, n) for n in ("core", "dot")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.open_runtime()
        await self.toggle(True)
        self.access.restore_policy()
        with patch("time.time", return_value=ids[2][2] + 1):
            self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False] * 3)
            await self.module.stop()
            self.profile, self.stores = original
            self.open_runtime()
            await self.toggle(True)
            self.access.restore_policy()
            q, b, e = self.channels
            self.assertEqual([c.describe()["state"] for c in self.channels], ["registered","registered","expired"])
            self.assertEqual([(c.sub.id, c.sub.grant_id, c.sub.expires, c.sub.reply_key) for c in (q,b)], ids[:2])
            self.assertFalse(e.file.path.exists())
            self.assertEqual(e.describe()["lease_expires_at"], ids[2][2])
            self.access.set_policy("dot_notify", "always")
            def command(action):
                return ipc.DotCommand(op="dot_panel", action=action, panel_token=self.runtime.windows.panel_token)
            await self.runtime.handle(command("connect_initiative"))
            await asyncio.gather(*q.jobs)
            data = next(x["data"] for x in self.delivered if x["name"] == q.name)
            q.complete(data["request_id"], q.device, data["reply_token"], answer="updated")
            view = (await self.runtime.handle(command("read")))["initiative"]
            self.assertEqual(view["setup_request"]["state"], "answered")
            self.assertEqual(view["subscription"]["state"], "expired")
            self.assertFalse(view["subscription"]["subscribed"])
            with patch.object(e, "approve", wraps=e.approve) as approve:
                await self.subscribe(e)
                approve.assert_called_once()
            self.assertTrue(e.describe()["subscribed"])
            self.assertEqual((e.sub.id, e.sub.grant_id), ids[2][:2])
            self.assertNotEqual(e.sub.reply_key, ids[2][3])
            self.assertIn("challenge.verified", [r["stage"] for r in e.diagnostics])

    async def test_late_http_acceptance_cannot_restore_revoked_channel_status(self):
        from dot_receipt_peer import DelayedReceiver

        channel = self.module.requests
        receiver = DelayedReceiver()
        channel.sender = receiver
        rid = await channel.submit("Подтверждение транспорта после отзыва")
        try:
            await asyncio.wait_for(receiver.event, 3)
            await self.runtime.handle(ipc.DotCommand(op="dot_panel", action="forget_callback",
                                                     panel_token=self.runtime.windows.panel_token))
            self.assertEqual(channel.describe()["state"], "revoked")
        finally:
            receiver.release.set()
            await asyncio.gather(*channel.jobs)
        row = self.module.service.request_history()["items"][0]
        self.assertEqual((row["id"], row["state"]), (rid, "revoked"))
        self.assertIsNotNone(row["delivered_at"])
        self.assertIsNone(row["answered_at"])
        self.assertFalse(channel.describe()["subscribed"])
        self.assertEqual(channel.describe()["state"], "revoked")

    async def test_recreated_dot_store_requires_new_registration_for_each_old_device_lease(self):
        old_device = self.module.requests.device
        old_generation = self.module.requests.receiver_generation
        old_ids = [c.sub.id for c in self.channels]
        grants = [c.sub.grant_id for c in self.channels]
        self.module.service.configure({"auto_show_answers": False})
        key = await self.module.requests.submit("stored in the retired device history")
        await asyncio.gather(*self.module.requests.jobs)
        token = self.delivered_question(key)["reply_token"]
        await self.module.stop()
        # Only retire the disposable profile's closed module DB. Core, the policy files
        # and all three encrypted subscription records remain exactly as the user had them.
        old = self.stores["dot"]
        old.close()
        old.path.rename(self.profile / "retired-dot.sqlite")
        self.stores["dot"] = Store(self.profile, "dot")
        self.addCleanup(self.stores["dot"].close)
        for restart in range(2):
            self.open_runtime()
            await self.registry.change("dot", self.registry.settings()["dot"])
            self.access.restore_policy()
            snapshots = [c.describe() for c in self.channels]
            self.assertTrue(all(s["catalog_available"] for s in snapshots))
            self.assertFalse(any(s["subscribed"] for s in snapshots))
            self.assertEqual([s["state"] for s in snapshots], ["restore_required"] * 3)
            self.assertEqual([s["approval_reason"] for s in snapshots], ["identity_changed"] * 3)
            self.assertTrue(all(not c.file.path.is_file() for c in self.channels))
            self.assertEqual(self.module.requests.device, old_device)
            self.assertNotEqual(self.module.requests.receiver_generation, old_generation)
            self.assertTrue(all(c.receiver_generation == self.module.requests.receiver_generation for c in self.channels))
            self.assertEqual(self.module.service.request_history()["items"], [])
            self.assertTrue(self.module.service.local_snapshot()["preferences"]["auto_show_answers"])
            self.assertEqual([self.access.grant_identity(c.permission) for c in self.channels], grants)
            if restart == 0:
                await self.module.stop()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.module.requests.complete(key, old_device, token, answer="old device")
        await asyncio.gather(*(self.subscribe(c) for c in self.channels))
        self.assertTrue(all(c.describe()["subscribed"] for c in self.channels))
        self.assertTrue(all(c.sub.id != old_id for c, old_id in zip(self.channels, old_ids, strict=True)))

    async def test_restoring_backup_keeps_later_local_receiver_withdrawal(self):
        store = self.stores["dot"]
        backup = self.profile / "backups" / "before-withdrawal" / store.path.name
        store.backup(backup)
        manual = self.module.requests
        other_ids = [c.sub.id for c in self.channels[1:]]
        with patch.object(manual.file, "clear", side_effect=PermissionError("temporary storage lock")):
            await self.runtime.handle(ipc.DotCommand(op="dot_panel", action="forget_callback",
                                                     panel_token=self.runtime.windows.panel_token))
        self.assertFalse(manual.describe()["subscribed"])
        await self.module.stop()
        await asyncio.to_thread(store.restore, backup)
        self.open_runtime()
        await self.registry.change("dot", self.registry.settings()["dot"])
        self.access.restore_policy()
        current = [c.describe() for c in self.channels]
        self.assertEqual([c["subscribed"] for c in current], [False, True, True])
        self.assertEqual(current[0]["state"], "revoked")
        self.assertEqual([c.sub.id for c in self.channels[1:]], other_ids)
        with self.assertRaises(ValueError):
            await self.module.requests.submit("after restore")
        await self.subscribe(self.module.requests)
        self.assertTrue(self.module.requests.describe()["subscribed"])

    async def test_explicit_null_requires_separate_consent_and_survives_offline_restart(self):
        original = [(c.sub.id, c.sub.grant_id, c.sub.reply_key) for c in self.channels]
        for channel in self.channels:
            result = await self.subscribe(channel, ttl=None, indefinite=True)
            self.assertIsNone(result["refreshBefore"])
            self.assertIsNone(channel.expiry_timer)
            self.assertTrue(channel.describe()["indefinite"])
        # Isolate resume from the independent automatic full-start briefing.
        self.module.service.configure({"frequency": "new"})
        await self.toggle(False)
        before = len(self.delivered)
        self.open_runtime()
        await self.registry.change("dot", False)
        self.access.restore_policy()
        with patch("time.time", return_value=time.time() + 86400):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.module.requests.submit("paused")
            await self.toggle(True)
            for c, identity in zip(self.channels, original, strict=True):
                self.assertTrue(c.describe()["subscribed"])
                self.assertEqual((c.sub.id, c.sub.grant_id, c.sub.reply_key), identity)
                self.assertIsNone(c.sub.expires)
            self.assertEqual(len(self.delivered), before)
            await self.policy("dot_events", "denied")
            await self.policy("dot_events", "always")
            self.assertEqual([c.describe()["subscribed"] for c in self.channels], [False, False, True])

    async def test_expired_consent_survives_restart_until_unsubscribe_or_revoke(self):
        urls = [c.sub.url for c in self.channels]
        deadline = max(c.sub.expires for c in self.channels)
        self.module.service.configure({"frequency": "new"})
        with patch("time.time", return_value=deadline + 1):
            for c in self.channels:
                self.assertEqual(c.describe()["state"], "expired")
                self.assertTrue(c.describe()["consent_saved"])
                self.assertFalse(c.file.path.exists())
            await self.module.stop()
            self.open_runtime()
            await self.toggle(True)
            self.access.restore_policy()
            for c, url in zip(self.channels, urls, strict=True):
                self.assertTrue(c.describe()["consent_saved"])
                self.assertFalse(c.describe()["subscribed"])
                args = {"name": c.name, "delivery": {"mode": "webhook", "url": url}}
                await c.rpc("events/unsubscribe", dict(args, delivery=dict(args["delivery"], url=url+"x")))
                self.assertTrue(c.describe()["consent_saved"])
                for _ in range(2):
                    self.assertEqual(await c.rpc("events/unsubscribe", args), {})
                self.assertFalse(c.describe()["consent_saved"])
                self.assertEqual(c.describe()["state"], "unsubscribed")
                await self.subscribe(c)
                self.assertTrue(c.describe()["consent_saved"])
                c.reset()
                self.assertFalse(c.describe()["consent_saved"])

    async def test_expiry_keeps_last_verified_times_without_restoring_credentials(self):
        c = self.channels[0]
        await self.subscribe(c, ttl=60000)
        dates = c.sub.registered_at, c.sub.last_renewed_at, c.sub.expires
        await self.toggle(False)
        with patch("time.time", return_value=dates[-1] + 30):
            await self.toggle(True)
            self.assertEqual(c.describe()["state"], "expired")
            self.assertFalse(c.file.path.exists())
            await self.toggle(False)
            await self.toggle(True)
            status = c.describe()
            self.assertEqual(tuple(status[k] for k in ("registered_at", "last_renewed_at", "lease_expires_at")), dates)
            self.assertFalse(status["subscribed"])
            self.assertEqual([x.describe()["subscribed"] for x in self.channels[1:]], [True, True])

    async def test_server_pair_isolates_three_leases_and_correlated_reply(self):
        from uuid import uuid4, UUID
        from marvin.core.link import revision
        from marvin.desktop.link import Link
        from marvin.mcp.gateway import Gateway
        from marvin.mcp.dot_tools import register

        requests = self.module.requests
        direct = [c.sub.id for c in self.channels]
        probe = Probe(None, SimpleNamespace(process=SimpleNamespace(is_alive=lambda: True)), self.access)
        gateway = Gateway("Desktop", probe=probe)
        gateway.requests, gateway.dot = requests, self.module.service
        register(gateway, gateway.dot, requests, probe)
        device = str(UUID(requests.device))
        invite = SimpleNamespace(device_id=str(uuid4()), client=SimpleNamespace(device_id=device, label="PC"), link_token=uuid4().hex)
        link = Link(None, invite, None, str(uuid4()), gateway)
        link.session = str(uuid4())
        requests.server_mode(True, link.binding)
        link.revision = revision(await link.catalogue(), link.session)
        self.assertTrue(all(not c.describe()["subscribed"] for c in self.channels))
        self.assertTrue(all(not c.consent for c in self.channels))
        calls = []
        for c in self.channels:
            params = dict(name=c.name, ttlMs=60000, arguments={}, delivery=dict(
                mode="webhook", url="https://example.org/" + c.name,
                secret="whsec_" + base64.b64encode(b"Z" * 32).decode()))
            call = dict(event_method="events/subscribe", device_id=device, request_id=uuid4().hex,
                        params=params, revision=link.revision)
            calls.append(call)
            task = asyncio.create_task(link.execute(call, lambda: True))
            async with asyncio.timeout(4):
                while not c.pending_url and not task.done():
                    await asyncio.sleep(.01)
            self.assertTrue(c.pending_url)
            c.approve(c.pending_url, c.proposal_token)
            self.assertEqual((await task)["receipt"]["id"], c.sub.id)
            self.assertNotIn(c.sub.id, direct)
        key = await requests.submit("Addressed question")
        await asyncio.gather(*requests.jobs)
        payload = self.delivered_question(key)
        arguments = dict(request_id=key, device_id=payload["device_id"], reply_token=payload["reply_token"],
                         answer="OK")
        command = dict(name="dot_answer_request", device_id=device, request_id=uuid4().hex,
                       arguments=arguments, revision=link.revision)
        wrong = dict(command, arguments=dict(arguments, device_id=uuid4().hex))
        self.assertEqual((await link.execute(wrong, lambda: True))["error"], "permission_denied")
        # A real pending request and all three leases must survive the UI's
        # refresh followed by a search, without another open or a new proof.
        client = self.runtime.catalogue
        client.connection = SimpleNamespace(invitation=invite)
        client.key = link.key
        client.connected_mode = True
        client.snapshot = SimpleNamespace(device=None, devices=[], items=[], server_watch=None)
        client.task = asyncio.current_task()
        client.observed = time.monotonic()
        session, rev = link.session, link.revision
        leases = [c.sub for c in self.channels]
        child = SimpleNamespace(poll=Mock(return_value=None))
        trace = []

        async def exchange(action, **fields):
            trace.append(action)
            self.assertEqual((link.session, link.revision), (session, rev))
            if action == "poll":
                self.assertIsNone(fields["tools"])
                self.assertEqual(fields["revision"], rev)
                if trace.count("poll") == 1:
                    for op in ("server_refresh", "server_catalogue"):
                        await client.command(SimpleNamespace(op=op, query="dot", page=0, device=device))
                else:
                    await asyncio.sleep(0)
                    self.assertTrue(all(c.sub is lease for c, lease in zip(self.channels, leases)))
                    saved.assert_called_once_with("snapshot", client.snapshot)
                    return dict(call=command)
            if action == "reply":
                answer = fields["result"]["reply"]
                self.assertFalse(answer["isError"])
                self.assertEqual(answer["structuredContent"]["state"], "answered")
                child.poll.return_value = 1
            return dict(addressed=True, devices=[])

        with (patch.object(link, "exchange", side_effect=exchange),
              patch.object(link, "check", return_value=True),
              patch.object(client, "seal") as saved,
              patch("marvin.desktop.catalogue.fetch", return_value=client.snapshot) as read):
            async with asyncio.timeout(4):
                await client.link_session(link, child, None)
            read.assert_awaited_once()
        self.assertEqual(trace, ["open", "poll", "poll", "reply"])
        # The simulated transport exit, unlike the refresh, parks the leases.
        self.assertTrue(all(c.sub is None for c in self.channels))
        self.assertTrue(all(c.transport == link.binding and c.transport_paused for c in self.channels))
        self.assertTrue(all(c.file.path != c.direct_file for c in self.channels))
        self.assertEqual((await link.execute(calls[0], lambda: True))["error"], "permission_denied")
        requests.server_mode(True, uuid4().hex)
        self.assertTrue(all(not c.describe()["subscribed"] for c in self.channels))
        requests.server_mode(True, link.binding)
        self.assertTrue(all(c.describe()["subscribed"] for c in self.channels))
        for call, channel in zip(calls, self.channels, strict=True):
            unsub = dict(call, event_method="events/unsubscribe")
            self.assertEqual((await link.execute(unsub, lambda: True))["receipt"], {})
            self.assertIsNone(channel.sub)
        requests.server_mode(False)
        self.assertTrue(all(c.describe()["subscribed"] for c in self.channels))
        self.assertEqual([c.sub.id for c in self.channels], direct)

"""Dot's real durable inbox and sender with a controlled Core analysis source.

These are event/permission tests, not Windows scanning or physical-disk evidence.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import uuid4

from marvin.core.catalog import CATALOG
from marvin.core.observations import EventKind, Facts, Observation
from marvin.core.storage import Outbox, Store
from marvin.dot.events import Requests, Subscription
from marvin.dot.proactive import Correlation
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe, create_server
from marvin.system.analysis_events import FileAnalysisEvents, FileAnalysisFacts, KIND


class ControlledAnalysis:
    def __init__(self, owner):
        self.owner, self.calls, self.values = owner, [], {}
        self.selection, self.revoked = uuid4().hex, False
        self.scope = SimpleNamespace(current=self.current)
        self.before_return = None
        self.reads = 0

    def current(self, selection):
        if self.revoked or selection not in (None, self.selection):
            raise ValueError("permission_denied")
        return None, self.selection

    async def submit(self, directory, key, selection, **options):
        self.calls.append((directory, key, selection, options))
        identifier = uuid4().hex
        self.values[identifier] = dict(request_id=identifier, state="deferred", snapshot_id=None, completed_at=None)
        if self.before_return:
            await self.before_return(identifier)
        return identifier

    def receipt(self, identifier):
        self.owner.probe.check("system_file_metadata")
        self.current(self.selection)
        return self.values[identifier]

    def completion_receipt(self, identifier):
        self.reads += 1
        value = self.receipt(identifier)
        return None if value["state"] in {"deferred", "running", "paused", "queued"} else value

    def finish(self, identifier, state="completed"):
        self.values[identifier] = dict(request_id=identifier, state=state,
                                      snapshot_id=uuid4().hex if state == "completed" else None,
                                      completed_at=time.time() if state == "completed" else None)
        return self.values[identifier]


class DotFileAnalysis(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core, self.dot = Store(profile, "core"), Store(profile, "dot")
        self.addCleanup(self.core.close)
        self.addCleanup(self.dot.close)
        self.access = LocalAccess()
        for module in ("system", "dot"):
            self.access.module(module, True)
        self.grants = {"dot_proactive", "dot_read", "dot_events", "system_file_metadata", "jobs"}
        self.access.configure(self.grants)
        window = Mock(durable_messages=True)
        window.process.is_alive.return_value = True
        self.probe = Probe(None, window, self.access, Outbox(self.core))
        self.service = Service(self.dot, self.core)
        self.analysis = ControlledAnalysis(self)
        self.delivered = []
        self.install_engine()

    def install_engine(self, previous=None):
        requests = Requests(self.service, self.probe.check,
                            authority=self.access.grant_identity, generation=self.access.generation)
        self.addAsyncCleanup(requests.close)
        self.requests, self.engine = requests, requests.proactive
        engine = self.engine
        engine.registry = SimpleNamespace(kinds=dict(CATALOG.events.kinds) | {
            KIND: ("system", EventKind(KIND, "system", "system_file_metadata", ("point",), FileAnalysisFacts, scoped=True)),
            "system.fixture": ("system", EventKind("system.fixture", "system", "system_file_metadata", ("point",), Facts)),
        })
        engine.source_access = lambda owner, kind, subject: self.analysis.completion_receipt(subject)
        engine.file_analysis = FileAnalysisEvents(engine, lambda: self.analysis)
        engine.sub = previous or Subscription(
            id=engine.receiver_id("https://fixture.invalid/events"), url="https://fixture.invalid/events",
            key=b"k" * 32, epoch=self.access.generation("dot_proactive"), expires=time.time() + 3600,
            correlation_key=b"c" * 32, grant_id=self.access.grant_identity("dot_proactive"))
        engine.approved_url, engine.phase = engine.sub.url, "registered"
        engine.configure(dict(level="active", categories=["system"], quiet_start=0, quiet_end=0,
                              debounce=300, cooldown=86400, per_day=1, interval=86400))

        def sender(sub, event, key, check):
            check()
            self.delivered.append(event)
            return 200, b""

        engine.sender = sender

    def row(self, event):
        return self.dot.run(lambda db: db.execute("SELECT * FROM significant_events WHERE id=?", (event,)).fetchone())

    async def request(self, key="one", directory="selected-folder", **kwargs):
        return await self.engine.file_analysis.request(directory, key, **kwargs)

    async def deliver(self):
        stop = asyncio.Event()
        worker = asyncio.create_task(self.engine.run(stop, None))
        try:
            async with asyncio.timeout(3):
                while not self.delivered:
                    await asyncio.sleep(.01)
        finally:
            stop.set()
            self.engine.wake.set()
            await worker
        return self.delivered[-1]

    def ordinary_event(self):
        stamp = datetime.now(UTC)
        observation = Observation(schema_version=1, source_event_id=uuid4().hex, subject_id="ordinary",
                                  kind="system.fixture", position=1, observed_at=stamp,
                                  expires_at=stamp + timedelta(hours=1), transition="point", historical=False, facts={})
        kind = self.engine.registry.kinds[observation.kind][1]
        receipt = self.engine.receive("system", kind, observation)
        self.dot.run(lambda db: db.execute("UPDATE significant_events SET due=? WHERE id=?", (time.time(), receipt.event_id)))
        envelope = self.dot.run(self.engine.claim, self.engine.sub)
        self.dot.run(lambda db: db.execute("UPDATE significant_events SET state='answered' WHERE id=?", (receipt.event_id,)))
        return Correlation(**{key: envelope["data"][key] for key in Correlation.model_fields})

    async def test_autonomous_request_is_deferred_and_stores_no_file_data(self):
        response = await self.request()
        self.assertEqual(response.state, "deferred")
        self.assertEqual(self.analysis.calls[0][3], {"admission": "when_idle", "origin": "dot"})
        row = self.row(response.completion_event_id)
        self.assertEqual((row["state"], row["work_request_id"]), ("pending_work", response.request_id))
        self.assertNotIn("selected-folder", json.dumps(dict(row)))
        self.assertEqual(json.loads(row["body"]), {"parent_event_id": None})
        self.assertEqual(self.delivered, [])

    async def test_duplicate_inputs_reuse_request_and_changed_inputs_conflict(self):
        first, repeated = await asyncio.gather(self.request(), self.request())
        self.assertEqual(first, repeated)
        self.assertEqual(len(self.analysis.calls), 1)
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.request(directory="different")
        self.assertEqual(len(self.analysis.calls), 1)

    async def test_completion_before_registration_is_reconciled_and_idempotent(self):
        async def early(identifier):
            await self.engine.file_analysis.completed(identifier, self.analysis.finish(identifier))

        self.analysis.before_return = early
        response = await self.request()
        row = self.row(response.completion_event_id)
        self.assertEqual((response.state, row["state"]), ("completed", "waiting"))
        facts = json.loads(row["body"])["facts"]
        self.assertEqual(set(facts), {"request_id", "snapshot_id", "state", "completed_at"})
        await self.engine.file_analysis.completed(response.request_id, self.analysis.values[response.request_id])
        self.assertEqual(self.row(response.completion_event_id)["body"], row["body"])

    async def test_accepted_completion_bypasses_initiative_budget_and_is_correlated(self):
        parent = self.ordinary_event()  # fills the one-event daily budget
        response = await self.request(correlation=parent)
        self.dot.run(lambda db: db.execute("UPDATE significant_events SET expires=?,reply_by=? WHERE id=?",
                                           (time.time() - 1, time.time() - 1, parent.event_id)))
        hour = datetime.now().hour
        self.engine.configure(dict(level="important", quiet_start=hour, quiet_end=(hour + 1) % 24))
        await self.engine.file_analysis.completed(response.request_id, self.analysis.finish(response.request_id))
        delivered = await self.deliver()
        self.assertEqual(delivered["eventId"], response.completion_event_id)
        correlation = Correlation(**{key: delivered["data"][key] for key in Correlation.model_fields})
        evidence = self.engine.investigate(correlation)
        self.assertEqual(evidence["kind"], KIND)
        self.assertEqual({fact["name"]: fact["value"] for fact in evidence["facts"]}["request_id"], response.request_id)
        body = json.loads(self.row(response.completion_event_id)["body"])
        self.assertEqual(body["parent_event_id"], parent.event_id)
        self.assertIn("initiative." + response.completion_event_id, self.engine.visible_categories())

    async def test_one_analysis_per_episode_even_with_new_request_key(self):
        parent = self.ordinary_event()
        one = await self.request(key="first", correlation=parent)
        two = await self.request(key="other", correlation=parent)
        self.assertEqual(one, two)
        self.assertEqual(len(self.analysis.calls), 1)
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.request(key="third", directory="other", correlation=parent)

    async def test_invalid_parent_correlation_cannot_start_a_scan(self):
        correlation = Correlation(event_id=uuid4().hex, device_id=self.engine.device, reply_token="0" * 64)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.request(correlation=correlation)
        self.assertEqual(self.analysis.calls, [])

    async def test_each_required_permission_is_checked_before_acceptance(self):
        for grant in ("dot_proactive", "system_file_metadata", "jobs"):
            with self.subTest(grant=grant):
                self.access.set_grant(grant, False)
                with self.assertRaises(ValueError):
                    await self.request(key=grant)
                self.access.set_grant(grant, True)
                self.engine.sub = replace(self.engine.sub, epoch=self.access.generation("dot_proactive"),
                                          grant_id=self.access.grant_identity("dot_proactive")) if self.engine.sub else Subscription(
                    self.engine.receiver_id("https://fixture.invalid/events"), "https://fixture.invalid/events", b"k"*32,
                    self.access.generation("dot_proactive"), time.time()+3600, correlation_key=b"c"*32,
                    grant_id=self.access.grant_identity("dot_proactive"))
        self.assertEqual(self.analysis.calls, [])

    async def test_metadata_regrant_does_not_revive_accepted_delivery(self):
        response = await self.request()
        self.access.set_grant("system_file_metadata", False)
        self.access.set_grant("system_file_metadata", True)
        await self.engine.file_analysis.completed(response.request_id, self.analysis.finish(response.request_id))
        self.assertEqual(self.row(response.completion_event_id)["state"], "revoked")
        self.assertIsNone(self.dot.run(self.engine.claim, self.engine.sub))

    async def test_dot_regrant_does_not_revive_accepted_delivery(self):
        response = await self.request()
        self.access.set_grant("dot_proactive", False)
        self.access.set_grant("dot_proactive", True)
        self.engine.sub = replace(self.engine.sub, epoch=self.access.generation("dot_proactive"),
                                  grant_id=self.access.grant_identity("dot_proactive"))
        await self.engine.file_analysis.completed(response.request_id, self.analysis.finish(response.request_id))
        self.assertEqual(self.row(response.completion_event_id)["state"], "revoked")

    async def test_unrequested_completion_kind_does_not_bypass_delivery_budget(self):
        self.ordinary_event()
        identifier = uuid4().hex
        self.analysis.finish(identifier)
        stamp = datetime.now(UTC)
        observation = Observation(schema_version=1, source_event_id=uuid4().hex, subject_id=identifier,
                                  kind=KIND, position=1, observed_at=stamp, expires_at=stamp + timedelta(minutes=10),
                                  transition="point", historical=False, facts=self.analysis.values[identifier])
        event = self.engine.receive("system", self.engine.registry.kinds[KIND][1], observation)
        self.dot.run(lambda db: db.execute("UPDATE significant_events SET due=? WHERE id=?", (time.time(), event.event_id)))
        self.assertIsNone(self.dot.run(self.engine.claim, self.engine.sub))
        self.assertEqual(self.row(event.event_id)["state"], "rate_limited")

    async def test_receiver_change_or_scope_revocation_suppresses_completion(self):
        first = await self.request()
        original = self.engine.sub
        self.engine.sub = replace(original, id="different-receiver")
        await self.engine.file_analysis.completed(first.request_id, self.analysis.finish(first.request_id))
        self.assertEqual(self.row(first.completion_event_id)["state"], "revoked")
        self.engine.sub = original
        second = await self.request(key="second")
        self.analysis.revoked = True
        await self.engine.file_analysis.completed(second.request_id, self.analysis.finish(second.request_id))
        self.assertEqual(self.row(second.completion_event_id)["state"], "revoked")

    async def test_existing_engine_start_reconciles_cancelled_request_without_callback(self):
        response = await self.request()
        self.analysis.finish(response.request_id, "cancelled")
        delivered = await self.deliver()
        self.assertEqual(delivered["eventId"], response.completion_event_id)
        facts = json.loads(self.row(response.completion_event_id)["body"])["facts"]
        self.assertEqual((facts["state"], facts["snapshot_id"], facts["completed_at"]), ("cancelled", None, None))

    async def test_pending_inbox_survives_engine_recreation_and_reports_expiry(self):
        response = await self.request()
        sub = self.engine.sub
        await self.requests.close()
        self.analysis.finish(response.request_id, "expired")
        self.install_engine(previous=sub)
        delivered = await self.deliver()
        self.assertEqual(delivered["eventId"], response.completion_event_id)
        self.assertEqual(json.loads(self.row(response.completion_event_id)["body"])["facts"]["state"], "expired")

    async def test_pending_work_has_no_polling_timer_and_off_revokes_it(self):
        response = await self.request()
        stopping = asyncio.Event()
        worker = asyncio.create_task(self.engine.run(stopping, None))
        try:
            await asyncio.sleep(.04)
            reads = self.analysis.reads
            await asyncio.sleep(.08)
            self.assertEqual(self.analysis.reads, reads)
        finally:
            stopping.set()
            self.engine.wake.set()
            await worker
        self.engine.configure(dict(level="off"))
        self.assertEqual(self.row(response.completion_event_id)["state"], "revoked")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.request(key="after-off")

    async def test_public_tool_does_not_accept_immediate_or_user_origin(self):
        server = create_server(self.probe, dot=self.service, requests=self.requests)
        tool = next(tool for tool in await server.list_tools() if tool.name == "dot_request_file_analysis")
        self.assertEqual(set(tool.inputSchema["properties"]), {"idempotency_key", "scope_id", "directory", "correlation"})
        self.assertFalse(tool.inputSchema["additionalProperties"])
        response = await server.call_tool("dot_request_file_analysis", {"idempotency_key": "wire"})
        self.assertEqual(response[1]["state"], "deferred")
        self.assertEqual(self.analysis.calls[0][3]["origin"], "dot")


if __name__ == "__main__":
    unittest.main()

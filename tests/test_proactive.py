import asyncio
import base64
import json
import secrets
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from marvin.core.discoveries import PROJECT_CATALOG_V1, ProjectQuery, catalog_revision, project_page
from marvin.core.catalog import CATALOG
from marvin.core.observations import EventKind, Facts, Observation
from marvin.core.operations import Operations
from marvin.core.storage import Store, Outbox
from marvin.dot.events import Requests
from marvin.dot.proactive import Correlation, DEFINITION, NAME
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe, create_server


class ProactiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core, self.store = (Store(directory, name) for name in ("core", "dot"))
        self.addCleanup(self.core.close)
        self.addCleanup(self.store.close)
        self.access = LocalAccess()
        for module in ("codex", "dot", "system"):
            self.access.module(module, True)
        self.grants = {
            "codex",
            "codex_observations",
            "dot_proactive",
            "dot_events",
            "dot_notify",
            "dot_read",
            "operations",
            "dot_delegate",
        }
        self.access.configure(self.grants)
        window = Mock(durable_messages=True)
        window.process.is_alive.return_value = True
        self.probe = Probe(None, window, self.access, Outbox(self.core))
        self.service = Service(self.store, self.core)
        self.requests = Requests(
            self.service, self.probe.check, authority=self.access.grant_identity
        )
        self.engine = self.requests.proactive
        self.engine.registry = CATALOG.events
        self.ops = self.engine.operations = Operations(
            self.core,
            None,
            lambda epoch: self.probe.check("operations", epoch),
            backend=Mock(read=Mock(return_value=0)),
        )
        self.ops.proposal_check = self.engine.check_proposal
        self.server = create_server(
            self.probe, dot=self.service, requests=self.requests
        )
        self.sink = CATALOG.events.bind("codex", self.engine.receive)
        self.addAsyncCleanup(self.requests.close)

    async def test_connected_github_catalog_and_durable_project_selection(self):
        modules = {}
        query = ProjectQuery(revision="account-1", query="engine", cursor="next")
        self.assertIsNone(catalog_revision(modules))
        provider = Mock(revision=query.revision)
        provider.projects = AsyncMock(return_value={"repositories":["owner/engine"], "next_cursor":""})
        github = modules["github"] = Mock(state="running", project_catalog=provider)
        github.manifest.capabilities = (PROJECT_CATALOG_V1,)
        self.assertEqual(await project_page(modules,query), {"state":"ready","repositories":["owner/engine"],"next_cursor":""})
        provider.projects.assert_awaited_once_with(query)

        self.engine.configure({"repositories":["manual/project"]})
        self.engine.configure({}, add_repositories=["owner/engine","MANUAL/project","owner/engine"])
        github.state = "stopped"
        self.assertEqual(await project_page(modules,query), {"state":"unavailable"})
        restored = Requests(self.service, self.probe.check, authority=self.access.grant_identity)
        self.assertEqual(restored.proactive.snapshot()["policy"]["repositories"], ["manual/project","owner/engine"])
        self.assertEqual(self.engine.snapshot()["policy"]["delegate"], False)

        async def change_account(_):
            provider.revision = "account-2"
            return {"repositories":["private/old"]}
        github.state = "running"
        provider.projects.side_effect = change_account
        self.assertEqual(await project_page(modules,query), {"state":"unavailable"})
        github.manifest.capabilities = ()
        self.assertIsNone(catalog_revision(modules))

    async def subscribe(self):
        def sender(sub, event, key, check):
            check()
            if event.get("type") == "verification":
                return 200, json.dumps({"challenge": event["challenge"]}).encode()
            self.delivered.append(event)
            return 202, b""

        self.delivered = []
        self.engine.sender = sender
        url = "https://receiver.example/dot"
        subscription = asyncio.create_task(
            self.requests.rpc(
                "events/subscribe",
                dict(
                    name=NAME,
                    delivery=dict(
                        mode="webhook",
                        url=url,
                        secret="whsec_"
                        + base64.b64encode(secrets.token_bytes(32)).decode(),
                    ),
                ),
            )
        )
        await asyncio.sleep(0)
        self.engine.approve(url)
        await subscription
        self.engine.configure(
            dict(
                level="active",
                categories=["development"],
                quiet_start=0,
                quiet_end=0,
                debounce=0,
                interval=1,
            )
        )

    def observation(self, **changes):
        now = datetime.now(UTC)
        data = dict(
            schema_version=1,
            source_event_id=uuid4().hex,
            subject_id="subject",
            kind="codex.task_completed",
            transition="point",
            historical=False,
            position=1,
            observed_at=now,
            expires_at=now + timedelta(minutes=2),
            facts={},
        )
        return Observation(**(data | changes))

    async def event(self):
        await self.subscribe()
        observation = self.observation()
        receipt = await asyncio.to_thread(self.sink, observation)
        stop = asyncio.Event()
        task = asyncio.create_task(self.engine.run(stop, None))
        try:
            async with asyncio.timeout(3):
                while not self.delivered:
                    await asyncio.sleep(0.01)
        finally:
            stop.set()
            self.engine.wake.set()
            await task
        (event,) = self.delivered
        self.assertEqual(event["eventId"], receipt.event_id)
        self.assertNotIn("facts", event["data"])
        self.assertEqual(self.sink(observation).status, "duplicate")
        return Correlation(**{k: event["data"][k] for k in Correlation.model_fields})

    async def test_setup_request_uses_existing_receiver_without_granting_initiative(self):
        from marvin.dot.events import NAME as REQUEST
        from marvin.dot.proactive import CONNECTION_PROMPT
        seen = []

        def receive(sub, event, key, check):
            check()
            if "challenge" in event:
                return 200, json.dumps({"challenge":event["challenge"]}).encode()
            seen.append(event)
            return 202, b""

        self.requests.sender = receive
        url = "https://receiver.example/requests"
        registering = asyncio.create_task(self.requests.rpc("events/subscribe",dict(name=REQUEST,delivery=dict(
            mode="webhook",url=url,secret="whsec_"+base64.b64encode(secrets.token_bytes(32)).decode()
        ))))
        async with asyncio.timeout(2):
            while self.requests.pending_url != url:
                await asyncio.sleep(.01)
        self.requests.approve(url)
        await registering
        first, retry = await asyncio.gather(
            *(self.requests.submit(CONNECTION_PROMPT,initiative_setup=True) for _ in range(2))
        )
        self.assertEqual(first,retry)
        await asyncio.gather(*self.requests.jobs)
        self.assertEqual([e["data"]["text"] for e in seen], [CONNECTION_PROMPT])
        self.assertEqual(self.engine.snapshot()["setup_request"]["state"],"sent")
        self.assertFalse(self.engine.describe()["subscribed"])
        self.assertFalse(self.engine.approved_url)

    async def test_subscription_reply_retry_and_real_outbox(self):
        c = await self.event()
        names = [
            e["name"] for e in (await self.requests.rpc("events/list", {}))["events"]
        ]
        self.assertEqual(
            names, ["marvin.request.created", "marvin.briefing.requested", NAME]
        )
        self.assertEqual(
            len(
                {
                    x.file.path
                    for x in (self.requests, self.requests.briefings, self.engine)
                }
            ),
            3,
        )
        self.assertEqual(self.engine.investigate(c)["kind"], "codex.task_completed")
        args = dict(
            message_id="dot-message",
            title="Анализ завершён",
            source="Dot",
            initiative=c.model_dump(),
            rich_response={
                "version": 1,
                "blocks": [{"type": "markdown", "text": "Готов результат анализа."}],
            },
        )
        for _ in range(2):
            response = await self.server.call_tool("marvin_show_message", args)
            self.assertFalse(getattr(response, "isError", False), response)
        self.assertEqual(
            self.core.run(
                lambda db: db.execute("SELECT count(*) FROM messages").fetchone()[0]
            ),
            1,
        )
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["history"][0]["state"], "answered")
        self.assertEqual(snapshot["stats"]["messages"], 1)
        self.assertEqual(snapshot["messages"][0]["title"], "Анализ завершён")
        self.engine.configure({"categories": []})
        self.assertRaises(ValueError, self.engine.investigate, c)
        self.assertFalse(self.engine.visible_categories())

    async def test_action_requires_local_immutable_decision(self):
        c = await self.event()
        op = self.engine.propose_probe(c, "Контрольный тест", "user", ["A"], 1)
        again = self.engine.propose_probe(c, "Контрольный тест", "user", ["A"], 1)
        self.assertEqual(again.digest, op.digest)
        self.assertEqual(self.ops.center(True)["pending"], 1)
        from marvin.runtime import Management
        manager = Mock(requests=self.requests, jobs=Mock(operations=self.ops))
        reference = dict(id="overlay", event_id=c.event_id, operation_id=op.plan.operation_id, plan_digest=op.digest)
        self.assertEqual(Management.initiative_presentation(manager, reference)["operation_state"], "awaiting_approval")
        self.assertNotIn("operation_state", Management.initiative_presentation(manager, dict(reference,plan_digest="0"*64)))
        self.assertIsNone(self.ops.pending())
        self.assertEqual(self.ops.pending(op.plan.operation_id)["digest"], op.digest)
        self.assertRaises(
            ValueError, self.ops.decide, op.plan.operation_id, "0" * 64, True
        )
        self.assertEqual(
            self.core.run(
                lambda db: db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            ),
            0,
        )
        self.ops.decide(op.plan.operation_id, op.digest, False)
        self.assertEqual(Management.initiative_presentation(manager, reference)["operation_state"], "cancelled")
        self.assertRaises(
            ValueError, self.ops.decide, op.plan.operation_id, op.digest, True
        )
        self.assertEqual(self.ops.center(True)["pending"], 0)

    async def test_delegation_unknown_quota_and_no_grant(self):
        c = await self.event()
        self.engine.configure(
            {"delegate": True, "delegate_categories": ["development"]}
        )
        codex = self.engine.codex = Mock()
        codex.availability.return_value = dict(ready=True, limits=None)
        with self.assertRaisesRegex(ValueError, "quota_unknown"):
            await self.engine.delegation.start(c, "analyze_technical_event", "low")
        codex.availability.return_value = dict(
            ready=True, limits={"primary": {"usedPercent": 80}}
        )
        with self.assertRaisesRegex(ValueError, "codex_limits"):
            await self.engine.delegation.start(c, "analyze_technical_event", "low")
        self.access.configure(self.grants - {"dot_delegate"})
        with self.assertRaises(ValueError):
            await self.engine.delegation.start(c, "analyze_technical_event", "low")
        codex.submit.assert_not_called()

    async def test_measurement_hysteresis_reordering_and_quiet_hours(self):
        await self.subscribe()
        self.engine.configure(
            dict(categories=["system"], debounce=5, low_bytes=10, recovered_bytes=20)
        )
        kind = EventKind(
            "system.volume_space", "system", "operations", ("measurement",), Facts
        )
        start = datetime.now(UTC)

        def measure(position, free, historical=False):
            observation = self.observation(
                kind=kind.name,
                source_event_id=str(position),
                position=position,
                transition="measurement",
                observed_at=start,
                historical=historical,
                facts={"free_bytes": free},
            )
            return self.engine.receive("system", kind, observation)

        with patch("marvin.dot.proactive.time.time", return_value=start.timestamp()):
            measure(1, 9)
            measure(2, 15)
            self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
            measure(4, 21)
            measure(3, 8)
            measure(5, 8, True)
            waiting = self.store.run(
                lambda db: db.execute(
                    "SELECT transition FROM significant_events WHERE state='waiting'"
                ).fetchall()
            )
            self.assertEqual([r[0] for r in waiting], ["cleared"])
            self.engine.configure(
                dict(
                    quiet_start=start.astimezone().hour,
                    quiet_end=(start.astimezone().hour + 1) % 24,
                )
            )
            measure(6, 5)
            self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))

    async def test_changed_observation_invalidates_prepared_plan(self):
        c = await self.event()
        op = self.engine.propose_probe(c, "Проверка состояния", "user", ["A"], 1)
        self.sink(self.observation(position=2))
        with self.assertRaisesRegex(ValueError, "stale_target"):
            self.ops.decide(op.plan.operation_id, op.digest, True)
        self.assertEqual(
            self.core.run(
                lambda db: db.execute("SELECT count(*) FROM jobs").fetchone()[0]
            ),
            0,
        )

    async def test_published_schema_and_denied_legacy_rights(self):
        self.access.configure({"dot_proactive"})
        self.assertEqual(
            (await self.requests.rpc("events/list", {}))["events"], [DEFINITION]
        )
        docs = Path(__file__).resolve().parents[1] / "docs/integration"
        self.assertEqual(
            json.loads((docs / "significant-event.schema.json").read_text()), DEFINITION
        )
        tools = {t.name: t for t in await self.server.list_tools()}
        schemas = json.loads((docs / "dot-tools.schema.json").read_text())
        for name in (
            "dot_begin_research",
            "dot_complete_research",
            "dot_get_discovery_scope",
            "dot_investigate_event",
            "dot_propose_probe_operation",
            "dot_get_delegation_availability",
            "dot_delegate_event",
            "dot_get_delegation",
            "dot_cancel_delegation",
        ):
            self.assertEqual(
                schemas[name],
                dict(input=tools[name].inputSchema, output=tools[name].outputSchema),
            )

import asyncio
import base64
import json
import secrets
import os
import tempfile
import time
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
            "dot_briefing_read",
            "dot_publish",
            "operations",
            "dot_delegate",
        }
        self.access.configure(self.grants)
        window = Mock(durable_messages=True)
        window.process.is_alive.return_value = True
        self.probe = Probe(None, window, self.access, Outbox(self.core))
        self.service = Service(self.store, self.core)
        self.requests = Requests(
            self.service, self.probe.check, authority=self.access.grant_identity, generation=self.access.generation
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

    async def test_desktop_sources_correlation_grants_and_sliding_budget(self):
        await self.subscribe()
        self.access.configure(self.grants | {"system_inventory", "system_app_inventory", "system_network"})
        before = self.engine.snapshot()["policy"]
        self.assertNotIn("network", before["sources"])
        self.assertNotIn("desktop", before["sources"])
        sub = self.engine.sub
        self.engine.configure(dict(categories=["system"], per_day=1))
        publish = CATALOG.events.bind("system", self.engine.receive)
        network = self.observation(kind="system.network_degraded", transition="entered",
                                   facts={"reason":"gateway", "consecutive":3})
        publish(network)
        self.assertEqual(self.engine.snapshot()["history"][0]["skip"], "source")
        self.engine.configure({"sources":["network", "resources"]})
        self.assertIs(sub, self.engine.sub)
        self.assertEqual(self.engine.snapshot()["policy"]["interval"], before["interval"])
        self.assertIsNone(self.store.run(self.engine.claim, sub))
        ram = self.observation(kind="system.resource_alert", transition="entered", facts={
            "metric":"ram_percent", "value":96., "threshold":95., "duration_seconds":60.})
        growth = self.observation(kind="system.process_growth", transition="entered", subject_id="proc", facts={
            "metric":"memory_growth_mib_s", "value":24., "threshold":16., "duration_seconds":60.})
        publish(ram)
        publish(growth)
        event = self.store.run(self.engine.claim, sub)
        token = Correlation(**{k:event["data"][k] for k in Correlation.model_fields})
        self.assertNotIn("facts", event["data"])
        self.assertIn("system.process_growth.value", [f["name"] for f in self.engine.investigate(token)["facts"]])
        self.access.set_grant("system_app_inventory", False)
        self.assertNotIn("system.process_growth.value", [f["name"] for f in self.engine.investigate(token)["facts"]])
        publish(network.model_copy(update={"position":2, "source_event_id":"another"}))
        self.assertIsNone(self.store.run(self.engine.claim, sub))
        self.assertEqual(self.engine.snapshot()["used"], 1)
        self.assertEqual(self.engine.snapshot()["history"][0]["skip"], "budget")
        self.engine.configure({"sources":[]})
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.engine.investigate(token)

    async def test_storage_episode_and_real_gateway_fallback(self):
        from types import SimpleNamespace
        from marvin.system import history, tools
        from marvin.system.contracts import Disk, SourceReport
        from marvin.system.module import SystemDiagnostics
        await self.subscribe()
        self.access.configure(self.grants | {"system_inventory"})
        self.engine.configure(dict(categories=["system"], low_bytes=10, recovered_bytes=20))
        store = Store(self.store.path.parent, "system")
        self.addCleanup(store.close)
        system = SystemDiagnostics(SimpleNamespace(stores={"system":store}, jobs=None, bus=None, probe=self.probe))
        system.jobs = SimpleNamespace(core=self.core)
        system.state = "running"
        tools.register(self.server, system)
        at = datetime.now(UTC)
        disk = Disk(name="Local", source="volumes", observed_at=at, kind="volume", device_id="volume",
                    volume_role="system", drive_letter="C:", metrics=[
                        dict(name="capacity",value=200,unit="bytes"), dict(name="free",value=9,unit="bytes")])
        snap = uuid4().hex
        store.run(history.save, snap, "storage", [SourceReport(source="volumes", coverage="test",
                  observed_at=at, rows=1, issues=[])], [disk], lambda:None)
        measure = Observation.model_validate(history.evidence(disk).model_dump(mode="json"))
        publish = CATALOG.events.bind("system", self.engine.receive)
        publish(measure.model_copy(update={"kind":"system.free_space_drop", "source_event_id":"loss",
            "transition":"point", "facts":measure.facts | {"lost_bytes":50, "interval_seconds":120.}}))
        publish(measure)
        event = self.store.run(self.engine.claim, self.engine.sub)
        self.assertEqual(event["data"]["priority"], "critical")
        self.assertEqual(len(self.engine.snapshot()["history"]), 1)
        args = dict(correlation={k:event["data"][k] for k in Correlation.model_fields})
        async def investigate(**opts):
            return await self.server.call_tool("dot_investigate_event", args | opts)
        original = (await investigate())[1]
        self.assertFalse(any(f["name"].startswith("checks.") for f in original["facts"]))
        with patch.object(self.server, "call_tool", wraps=self.server.call_tool) as calls:
            answer = (await investigate(checks=["storage"]))[1]
            self.assertEqual([x.args[0] for x in calls.await_args_list],
                             ["dot_investigate_event","system_list_snapshots","system_get_snapshot"])
        facts = {f["name"]:f["value"] for f in answer["facts"]}
        self.assertEqual(facts["checks.storage.data.snapshot.snapshot_id"], snap)
        self.assertEqual(facts["checks.storage.data.items[0].metrics[1].value"], 9)
        for bad in (["modules"],["storage"]*5,["storage","storage"],["system_prepare_command"],[{"scope":"C:"}]):
            self.assertEqual((await investigate(checks=bad)).structuredContent["code"], "invalid_argument")
        self.assertEqual((await investigate(checks=["displays"])).structuredContent["code"], "permission_denied")
        self.engine.configure({"sources":["storage","desktop"]})
        self.assertIn({"name":"checks.displays.status","value":"partial"},
                      (await investigate(checks=["displays"]))[1]["facts"])
        for _ in range(5):
            direct = await self.server.call_tool("system_get_snapshot",dict(category="storage",snapshot_id=snap))
            self.assertEqual(direct[1]["data"]["snapshot"]["snapshot_id"], snap)
        self.access.set_grant("system_inventory", False)
        self.access.set_grant("system_inventory", True)
        self.assertEqual((await investigate(checks=["storage"])).structuredContent["code"], "permission_denied")

    async def test_network_fallback_reports_local_gateway_and_missing_adapter_page(self):
        from types import SimpleNamespace
        from marvin.system import history, tools
        from marvin.system.contracts import Network, SourceReport
        from marvin.system.module import SystemDiagnostics
        await self.subscribe()
        self.access.configure(self.grants | {"system_inventory", "system_network"})
        self.engine.configure(dict(categories=["system"], sources=["network"]))
        store = Store(self.store.path.parent, "system")
        self.addCleanup(store.close)
        system = SystemDiagnostics(SimpleNamespace(stores={"system":store}, jobs=None, bus=None, probe=self.probe))
        system.jobs = SimpleNamespace(core=self.core)
        system.state = "running"
        tools.register(self.server, system)
        at = datetime.now(UTC)
        rows = [Network(kind="ping", name=address, state=state, source="ping", observed_at=at)
                for address, state in (("127.0.0.1", "Success"), ("192.0.2.1", "TimedOut"))]
        store.run(history.save, uuid4().hex, "reachability", [SourceReport(source="ping", coverage="test",
                  observed_at=at, rows=2, issues=[])], rows, lambda: None)
        CATALOG.events.bind("system", self.engine.receive)(self.observation(
            kind="system.network_degraded", transition="entered", facts={"reason":"gateway", "consecutive":3}))
        event = self.store.run(self.engine.claim, self.engine.sub)
        result = await self.server.call_tool("dot_investigate_event", dict(
            correlation={k:event["data"][k] for k in Correlation.model_fields}, checks=["adapters","reachability"]))
        facts = {f["name"]:f["value"] for f in result[1]["facts"]}
        self.assertEqual(facts["checks.reachability.data.items[1].state"], "TimedOut")
        self.assertEqual(facts["checks.adapters.status"], "partial")
        self.assertEqual(facts["checks.adapters.limitation"], "source_unavailable")

    async def test_successful_check_retires_pending_failure_without_a_new_notification(self):
        from marvin.core.initiative import update_check
        from marvin.core.observations import drain_outbox

        await self.subscribe()
        self.access.configure(self.grants | {"read"})
        self.engine.configure(dict(categories=["system"], sources=["core"]))
        publish = CATALOG.events.bind("core", self.engine.receive)
        for reason in ("api_quota", "api_quota", "forbidden"):
            self.core.run(update_check, "Stable", reason, 403)
        self.assertEqual(drain_outbox(self.core, publish), 1)
        event, = self.engine.snapshot()["history"]
        self.assertEqual((event["state"], event["check_reason"]), ("waiting", "api_quota"))
        self.assertFalse(self.core.run(update_check, "Preview", "recovered", None))
        self.assertTrue(self.core.run(update_check, "Stable", "recovered", None))
        self.assertEqual(drain_outbox(self.core, publish), 1)
        self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
        self.assertEqual(self.engine.snapshot()["history"][0]["state"], "superseded")
        self.assertEqual(self.engine.snapshot()["used"], 0)

    async def test_optional_display_metadata_uses_existing_read_and_never_opens_an_episode(self):
        from types import SimpleNamespace
        from marvin.desktop.contracts import Display, Rect
        from marvin.mcp import desktop_tools

        await self.subscribe()
        self.access.module("desktop", True)
        self.access.configure(self.grants | {"read", "desktop_metadata"})
        self.engine.configure(dict(categories=["system"], sources=["core", "desktop"]))
        bounds = Rect(x=0, y=0, width=1920, height=1080)
        display = Display(display_id="a"*32, name="Demo", primary=True, bounds=bounds, work_area=bounds,
                          dpi=96, orientation_degrees=0, active_window_display=True, revision="b"*32)
        desktop = Mock(inventory=AsyncMock(return_value=SimpleNamespace(displays=[display])))
        desktop_tools.register(self.server, desktop)
        publish = CATALOG.events.bind("core", self.engine.receive)
        publish(self.observation(kind="core.update_check_failed", subject_id="Stable", transition="entered",
                                 facts=dict(channel="Stable", phase="checking", reason="api_quota", http_status=403)))
        event = self.store.run(self.engine.claim, self.engine.sub)
        args = dict(correlation={k: event["data"][k] for k in Correlation.model_fields}, checks=["displays"])
        response = await self.server.call_tool("dot_investigate_event", args)
        facts = {f["name"]: f["value"] for f in response[1]["facts"]}
        self.assertEqual(facts["checks.displays.data[0].dpi"], 96)
        self.assertEqual((facts["reason"], facts["http_status"]), ("api_quota", 403))
        desktop.inventory.assert_awaited_once_with(False)
        self.access.set_grant("desktop_metadata", False)
        response = await self.server.call_tool("dot_investigate_event", args)
        self.assertIn({"name":"checks.displays.status", "value":"partial"}, response[1]["facts"])
        desktop.inventory.assert_awaited_once()
        self.assertEqual(len(self.engine.snapshot()["history"]), 1)
        self.assertFalse(any(k.startswith("desktop.") for k in CATALOG.events.kinds))

    def test_rollback_receipt_at_float_clock_boundary(self):
        from math import nextafter, inf
        from marvin.core.initiative import Lifecycle
        from marvin.updates.transaction import operation

        host = Mock(maintenance=False, closing=False, observed=None)
        host.registry.modules = {}
        host.jobs.core = self.core
        host.updates.view = {"phase": "idle"}
        host.updates.snapshot.return_value = dict(current="1.0", result=dict(status="error"))
        lifecycle = Lifecycle(host)
        now = nextafter(1_790_000_000.0, inf)
        rounded = datetime.fromtimestamp(now, UTC)
        self.assertLess(rounded.timestamp(), now)
        with patch("time.time", return_value=now), patch(
            "marvin.core.initiative.datetime", wraps=datetime
        ) as clock:
            clock.now.return_value = rounded
            state = {"old": {"version": "1.0"}, "new": {"channel": "Stable"}}
            receipt = operation(Path(uuid4().hex), state, "rollback", "restored")
            host.updates.operation = receipt
            self.assertTrue(lifecycle.sample())
            self.assertFalse(lifecycle.sample())
            self.assertFalse(Lifecycle(host).sample())
            rows = self.core.run(lambda db: db.execute("SELECT observation FROM observation_outbox").fetchall())
            self.assertEqual([json.loads(r[0])["kind"] for r in rows], ["core.update_rollback"])
            receipt.update(id=uuid4().hex, time=nextafter(now, inf))
            self.assertFalse(lifecycle.sample())
            receipt.pop("time")
            self.assertFalse(lifecycle.sample())
            receipt.update(time=now - 3600)
            self.assertTrue(lifecycle.sample())
            receipt.pop("channel")
            self.assertFalse(Lifecycle(host).sample())

    async def test_core_transitions_use_shared_outbox_and_only_after_running(self):
        from marvin.core.initiative import Lifecycle, Release, stage
        from marvin.core.observations import drain_outbox

        await self.subscribe()
        self.access.configure(self.grants | {"read"})
        self.engine.configure(dict(categories=["system"], sources=["core"]))
        host = Mock(maintenance=False, closing=False, observed=None)
        host.registry.modules = {"system": object()}
        host.jobs.core = self.core
        host.updates.view = {"phase": "idle"}
        host.updates.operation = None
        component = {"name": "system", "state": "degraded"}
        host.module_status.return_value = component
        lifecycle = Lifecycle(host)
        for state in ("degraded", "running", "stopping", "degraded", "running"):
            component["state"] = state
            self.assertFalse(lifecycle.sample())
        component["state"] = "degraded"
        self.assertTrue(lifecycle.sample())
        self.assertFalse(lifecycle.sample())
        host.maintenance = True
        self.assertFalse(lifecycle.sample())
        host.maintenance = False
        # Windows can return the same wall-clock tick at different precision
        # through time.time() and datetime.now(). Exercise both sides explicitly.
        observed = datetime.now(UTC)
        op = dict(id=uuid4().hex, outcome="restored", previous="1.0",
                  time=observed.timestamp() + 1, channel="Stable")
        host.updates.operation = op
        host.updates.snapshot.return_value = dict(current="1.0", result=dict(status="error"))
        with patch("time.time", return_value=observed.timestamp()):
            self.assertFalse(lifecycle.sample())
            op["time"] = observed.timestamp()
            self.assertTrue(lifecycle.sample())
        self.assertFalse(Lifecycle(host).sample())
        op.update(id=uuid4().hex, outcome="installed")
        host.updates.snapshot.return_value["result"]["status"] = "partial"
        self.assertFalse(lifecycle.sample())
        lifecycle.partial = op["id"], time.time() - 61
        self.assertTrue(lifecycle.sample())
        self.assertFalse(lifecycle.sample())
        offer = Release(version="2.0", channel="Stable")
        for expected in (True, False):
            self.assertEqual(self.core.run(stage, "core.update_available", "signature", "Stable", offer), expected)
        self.assertEqual(drain_outbox(self.core, CATALOG.events.bind("core", self.engine.receive)), 4)
        self.assertEqual({e["kind"] for e in self.engine.snapshot()["history"]},
                         {"core.component_failed", "core.readiness_degraded", "core.update_available", "core.update_rollback"})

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
        restored = Requests(
            self.service, self.probe.check,
            authority=self.access.grant_identity, generation=self.access.generation,
        )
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
        self.engine.approve(url, self.engine.describe().get("proposal_token"))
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

    async def test_legacy_folder_growth_never_revives_from_a_new_snapshot(self):
        from types import SimpleNamespace
        from marvin.system.module import SystemDiagnostics

        provider = SimpleNamespace(files=SimpleNamespace(analysis=object()))
        for subject in ("a" * 32, "b" * 32):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                SystemDiagnostics.authorize_observation(provider, "system.folder_growth", subject)
        # Accepted analysis completions have separate correlation/scope/receiver
        # gates in test_dot_file_analysis; old per-file witnesses grant none.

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
        self.requests.approve(url, self.requests.describe().get("proposal_token"))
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

    async def steam_to_briefing(self, disposition):
        from marvin.core.modules import EventBus, Registry
        from marvin.steam import sync
        from marvin.steam.profile import Connection, Profile
        from test_steam import store_item

        db = Store(self.core.path.parent, "steam")
        self.addCleanup(db.close)
        registry = Registry({"core": self.core, "steam": db}, EventBus(), self.access)
        await registry.change("steam", True)
        steam = registry.modules["steam"]
        self.addAsyncCleanup(steam.stop)
        self.access.configure(self.grants | {"steam_wishlist_read"})
        await self.subscribe()
        self.engine.configure(dict(categories=["games"], sources=["steam"]))
        registry.observation_receiver = self.engine.receive
        self.engine.source_access = registry.authorize_observation
        t = int(time.time()) - 25
        steam.connection = c = Connection(
            profile=Profile(steam_id="76561198000000001", wishlist=True, store=True),
            configured=t,
            scope="test",
        )
        db.run(
            sync.apply,
            c,
            "wishlist",
            0,
            t,
            {"response": {"items": [dict(appid=620)]}},
            steam.grant,
        )
        db.run(sync.apply, c, "store", 620, t + 1, store_item(soon=True), steam.grant)
        db.run(sync.apply, c, "store", 620, t + 2, store_item(), steam.grant)
        steam.drain(c)
        delivery = self.store.run(self.engine.claim, self.engine.sub)
        correlation = Correlation(**{k: delivery["data"][k] for k in Correlation.model_fields})
        self.engine.investigate(correlation)
        args = dict(
            message_id="release-note",
            title="Новость",
            source="Dot",
            initiative=correlation.model_dump(),
            finding=dict(
                kind="interesting_update",
                title="Ожидание окончено",
                summary="Игра доступна",
            ),
            rich_response={
                "version": 1,
                "blocks": [{"type": "markdown", "text": "Игра вышла"}],
            },
        )
        reply = await self.server.call_tool("marvin_show_message", args)
        self.assertFalse(getattr(reply, "isError", False), reply)

        async def publish(key, delta):
            stamp = datetime.fromtimestamp(t + delta, UTC)
            report = dict(
                version=1,
                briefing_id=key,
                timezone="UTC",
                generated_at=stamp.isoformat(),
                valid_until=(stamp + timedelta(hours=2)).isoformat(),
                cards=[
                    dict(
                        category="system",
                        title="Обзор",
                        text="Система",
                        provenance="test",
                        observed_at=stamp.isoformat(),
                    )
                ],
            )
            result = await self.server.call_tool("dot_publish_briefing", dict(report=report))
            self.assertFalse(getattr(result, "isError", False), result)

        def section():
            return [
                card["text"]
                for card in self.service.local_snapshot(steam=steam)["report"]["cards"]
                if card["category"] == "steam"
            ]

        self.service.configure({"allowed": ["system"]})
        await publish("edition", 10)
        self.assertEqual(section(), [])
        self.service.configure({"steam_briefing": True})
        (text,) = section()
        self.assertIn("A — состоялся релиз · Dot — Ожидание окончено", text)

        def quiet():
            (text,) = section()
            self.assertIn("В желаемом · 1", text)
            self.assertIn("6340,00 KZT", text)
            self.assertNotIn("релиз", text)
            self.assertNotIn("Ожидание окончено", text)

        remote = await self.server.call_tool("dot_get_latest_briefing", {})
        self.assertFalse(getattr(remote, "isError", False))
        self.assertNotIn("Ожидание окончено", str(remote))
        self.service.configure({"steam_briefing": False})
        self.assertEqual(section(), [])
        self.service.configure({"steam_briefing": True})
        if disposition == "shown":
            (item,) = self.engine.discoveries.findings("steam")["items"]
            Outbox(self.core).acknowledge(item["report_message_id"])
            quiet()
        elif disposition == "archive":
            self.engine.discoveries.decide(correlation.event_id, "archive", steam=True)
            quiet()
        else:
            self.service.briefing_displayed("edition")
        await publish("tomorrow", 15)
        quiet()

    async def test_dot_requests_independent_steam_research_and_links_verified_game(self):
        from marvin.core.modules import EventBus, Registry
        from marvin.steam import sync
        from marvin.steam.profile import Connection, Profile

        db = Store(self.core.path.parent, "steam")
        self.addCleanup(db.close)
        registry = Registry({"core": self.core, "steam": db}, EventBus(), self.access)
        await registry.change("steam", True)
        steam = registry.modules["steam"]
        self.addAsyncCleanup(steam.stop)
        self.service.steam_source = lambda: steam
        registry.observation_receiver = self.engine.receive
        self.engine.source_access = registry.authorize_observation
        self.access.configure(self.grants | {"steam_wishlist_read", "steam_library_read", "dot_discovery"})
        await self.subscribe()
        self.engine.configure(dict(categories=["games"], sources=["steam"], research_per_day=1))
        steam.connection = c = Connection(
            profile=Profile(steam_id="76561198000000001", wishlist=True, library=True, store=True),
            configured=time.time(), scope="test")
        db.run(sync.apply, c, "library", 0, time.time(),
               {"response": {"game_count": 1, "games": [dict(appid=620)]}}, steam.grant)
        db.run(sync.apply, c, "wishlist", 0, time.time(),
               {"response": {"items": [dict(appid=621)]}}, steam.grant)
        queue = self.engine.discoveries
        queue.request_steam()
        self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
        self.engine.configure({"discovery": True})
        queue.request_steam()
        queue.request_steam()
        batch = self.store.run(self.engine.claim, self.engine.sub)
        self.assertIsNotNone(batch)
        self.assertEqual(batch["data"]["kind"], "steam.research_requested")
        self.assertEqual(queue.scope().remaining_today, 0)
        token = Correlation(**{k: batch["data"][k] for k in Correlation.model_fields})
        evidence = self.engine.investigate(token)
        self.assertIn("task", [f["name"] for f in evidence["facts"]])

        async def submit(app):
            return await self.server.call_tool("marvin_show_message", dict(
                message_id="steam-research", source="Dot", title="Новая игра",
                initiative=token.model_dump(), finding=dict(kind="store_recommendation",
                app_id=app, title="Новая игра", summary="Сходство с любимой игрой"),
                rich_response={"version": 1, "blocks": [{"type": "markdown",
                    "text": f"Советую проверить https://store.steampowered.com/app/{app}/"}]}))

        for app in (620, 621):
            self.assertTrue((await submit(app)).isError)
        for _ in range(2):
            reply = await submit(730)
            self.assertFalse(getattr(reply, "isError", False), reply)
        item, = queue.findings("steam")["items"]
        self.assertEqual(item["app_id"], 730)
        self.assertTrue(item["report_message_id"].startswith("notify:"))
        queue.request_steam()
        self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
        self.access.set_grant("steam_library_read", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.engine.investigate(token)

    async def test_steam_interval_waits_then_groups_same_source_without_duplicate_push(self):
        await self.subscribe()
        self.access.module("steam", True)
        self.access.set_grant("steam_wishlist_read", True)
        self.engine.source_access = lambda *args: None
        self.engine.configure(dict(categories=["games", "development"], sources=["steam", "codex"], interval=300))
        self.sink(self.observation())
        self.assertTrue(self.store.run(self.engine.claim, self.engine.sub))
        sink = CATALOG.events.bind("steam", self.engine.receive)
        for app in (620, 621):
            sink(self.observation(kind="steam.price_dropped", source_event_id=str(app),
                 expires_at=datetime.now(UTC) + timedelta(hours=24),
                 subject_id=f"account.{app}", facts=dict(
                     app_id=app, country="KZ", currency="KZT", episode_id="sample",
                     previous=dict(minor=50000, currency="KZT", scale=2),
                     current=dict(minor=40000, currency="KZT", scale=2),
                     previous_observed_at=datetime.now(UTC).isoformat(),
                     evidence=dict(source="steam_store", observed_at=datetime.now(UTC).isoformat()))))
        self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
        # The previous answer arrived one minute after the task was delivered.
        answered = datetime.now(UTC) + timedelta(seconds=60)
        self.core.run(lambda db: db.execute(
            "INSERT INTO audit(at,event,object_id) VALUES (?,'message.accept','notify:previous')",
            (answered.isoformat(),)))
        with patch("marvin.dot.proactive.time.time", return_value=time.time() + 301):
            self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
        with patch("marvin.dot.proactive.time.time", return_value=time.time() + 361):
            batch = self.store.run(self.engine.claim, self.engine.sub)
            self.assertIsNotNone(batch)
            token = Correlation(**{k: batch["data"][k] for k in Correlation.model_fields})
            facts = self.engine.investigate(token)["facts"]
            self.assertEqual({f["value"] for f in facts if f["name"].endswith("app_id")}, {620, 621})
            self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
            reply = await self.server.call_tool("marvin_show_message", dict(
                message_id="steam-sale", title="Скидки", source="Dot", initiative=token.model_dump(),
                rich_response={"version": 1, "blocks": [{"type": "markdown", "text": "Игры подешевели"}]}))
            self.assertFalse(getattr(reply, "isError", False), reply)
            saved, = self.engine.discoveries.findings("steam")["items"]
            self.assertEqual((saved["kind"], saved["summary"]), ("deal", "Игры подешевели"))

    async def test_steam_to_finding_to_local_briefing(self):
        await self.steam_to_briefing("edition")

    async def test_steam_briefing_skips_displayed_report(self):
        await self.steam_to_briefing("shown")

    async def test_steam_briefing_respects_archived_findings(self):
        await self.steam_to_briefing("archive")

    async def test_steam_finding_reconciles_one_real_report_and_preserves_github_view(self):
        await self.subscribe()
        self.access.module("steam", True)
        self.access.set_grant("steam_wishlist_read", True)
        self.engine.configure(dict(categories=["games"], sources=["steam"]))
        self.engine.source_access = lambda owner, kind, subject: self.assertEqual(subject, "account.game")
        sink = CATALOG.events.bind("steam", self.engine.receive)
        observation = self.observation(kind="steam.wishlist_released", subject_id="account.game",
            facts=dict(app_id=620, prior_state="coming_soon", new_state="released",
                       evidence=dict(source="steam_store", observed_at=datetime.now(UTC).isoformat())))
        receipt = sink(observation)
        delivery = self.store.run(self.engine.claim, self.engine.sub)
        correlation = Correlation(**{k: delivery["data"][k] for k in Correlation.model_fields})
        self.assertEqual(receipt.event_id, correlation.event_id)
        args = dict(message_id="analysis", title="Новость", source="Dot", initiative=correlation.model_dump(),
                    finding=dict(kind="interesting_update", title="Релиз", summary="Игра доступна"),
                    rich_response={"version": 1, "blocks": [{"type":"markdown","text":"Игра вышла"}]})
        self.assertTrue((await self.server.call_tool("marvin_show_message", args)).isError)
        self.engine.investigate(correlation)
        # Simulate the Core -> Dot crash window after the Core message is durable.
        with patch.object(self.engine, "commit_report", side_effect=RuntimeError("crash")):
            self.assertTrue((await self.server.call_tool("marvin_show_message", args)).isError)
        self.engine.reconcile_messages()
        queue = self.engine.discoveries
        item, = queue.findings("steam")["items"]
        self.assertEqual(item["title"], "Релиз")
        self.assertEqual(item["app_id"], 620)
        self.assertEqual(queue.page()["items"], [])
        self.assertRaises(ValueError, queue.decide, item["id"], "send")
        self.assertFalse(getattr(await self.server.call_tool("marvin_show_message", args), "isError", False))
        self.assertEqual(len(queue.findings()["items"]), 1)
        self.assertEqual(self.core.db.execute("SELECT id FROM messages").fetchone()[0], item["report_message_id"])
        self.access.set_grant("steam_wishlist_read", False)
        self.assertTrue((await self.server.call_tool("marvin_show_message", args)).isError)
        queue.decide(item["id"], "defer", steam=True)
        self.assertEqual(queue.findings("steam")["items"][0]["state"], "deferred")
        queue.decide(item["id"], "archive", steam=True)
        self.assertEqual(queue.findings("steam")["items"][0]["state"], "archived")
        queue.decide(item["id"], "delete")
        self.assertEqual(queue.findings()["items"], [])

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
        self.assertEqual(self.engine.snapshot()["stats"]["research"],0)
        self.assertEqual(self.engine.investigate(c)["kind"], "codex.task_completed")
        self.engine.investigate(c)
        running = self.engine.snapshot()
        self.assertEqual(running["stats"]["research"],1)
        self.assertIsNotNone(running["history"][0]["investigated_at"])
        args = dict(
            message_id="dot-message",
            title="Анализ завершён",
            source="ChatGPT",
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
        self.assertEqual(snapshot["stats"]["research"], 1)
        self.assertEqual(snapshot["history"][0]["executor_source"],"ChatGPT")
        # Simulate a stop after Core committed but before the Dot state transition.
        self.engine.service.store.run(lambda db: db.execute(
            "UPDATE significant_events SET state='delivered',message_id=NULL WHERE id=?", (c.event_id,)))
        self.engine.reconcile_messages()
        recovered = self.engine.snapshot()
        self.assertEqual(recovered["history"][0]["executor_source"], "ChatGPT")
        self.assertEqual(recovered["stats"]["research"], 1)
        report, = recovered["reports"]
        self.assertEqual((report["event_id"],report["detail"]),(c.event_id,"Готов результат анализа."))
        Outbox(self.core).acknowledge(report["id"])
        self.assertEqual(self.engine.snapshot()["reports"][0]["delivery"],"displayed")
        self.engine.configure({"categories": []})
        self.assertRaises(ValueError, self.engine.investigate, c)
        self.assertFalse(self.engine.visible_categories())

    async def test_initiative_receipts_preserve_message_before_http_confirmation(self):
        from dot_receipt_peer import DelayedReceiver

        await self.subscribe()
        receiver = DelayedReceiver()
        self.engine.sender = receiver
        receipt = self.sink(self.observation())
        stop = asyncio.Event()
        worker = asyncio.create_task(self.engine.run(stop, None))
        try:
            data = await asyncio.wait_for(receiver.event, 3)
            correlation = {k: data[k] for k in Correlation.model_fields}
            evidence = await self.server.call_tool("dot_investigate_event", {"correlation": correlation})
            self.assertFalse(getattr(evidence, "isError", False), evidence)
            result = await self.server.call_tool("marvin_show_message", dict(message_id="delayed-notice",
                title="Проверка", source="ChatGPT", initiative=correlation,
                rich_response={"version": 1, "blocks": [{"type": "markdown", "text": "Получено"}]}))
            self.assertFalse(getattr(result, "isError", False), result)
            before = self.engine.snapshot()["history"][0]
            self.assertEqual(before["state"], "answered")
            self.assertIsNone(before["delivered_at"])
        finally:
            receiver.release.set()
            stop.set()
            self.engine.wake.set()
            await worker
        snapshot = self.engine.snapshot()
        row = snapshot["history"][0]
        self.assertEqual((row["id"], row["state"]), (receipt.event_id, "answered"))
        self.assertLessEqual(row["first_attempt_at"], row["investigated_at"])
        self.assertLessEqual(row["investigated_at"], row["delivered_at"])
        self.assertEqual(snapshot["messages"][0]["delivery"], "queued")

    async def test_correlated_investigation_closes_retry_after_lost_http_receipt(self):
        await self.subscribe()
        attempts = []
        correlations = []
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def receiver(sub, event, event_id, check):
            check()
            attempts.append(event_id)
            correlation = Correlation(**{key: event["data"][key] for key in Correlation.model_fields})
            self.engine.investigate(correlation)
            correlations.append(correlation)
            loop.call_soon_threadsafe(stop.set)
            raise ConnectionResetError("HTTP response lost after investigation")

        self.engine.sender = receiver
        receipt = self.sink(self.observation())
        await asyncio.wait_for(self.engine.run(stop, None), 5)
        row = self.engine.snapshot()["history"][0]
        self.assertIsNotNone(row["investigated_at"])
        self.assertIsNone(row["delivered_at"])
        # Resume the worker beyond the normal retry delay, within the reply deadline.
        with patch("marvin.dot.proactive.time", wraps=time) as clock:
            clock.time.return_value = row["due"] + 1
            retry = self.store.run(self.engine.claim, self.engine.sub)
            self.assertFalse(bool(retry), "the worker reclaimed an event already received by Dot")
        self.assertEqual(attempts, [receipt.event_id])
        response = await self.server.call_tool("marvin_show_message", dict(
            message_id="after-investigation", title="Проверка", source="Dot",
            initiative=correlations[0].model_dump(),
            rich_response={"version": 1, "blocks": [{"type": "markdown", "text": "Готово"}]},
        ))
        self.assertFalse(getattr(response, "isError", False), response)
        row = self.engine.snapshot()["history"][0]
        self.assertEqual((row["state"], row["attempts"], row["delivered_at"]), ("answered", 1, None))

    async def test_source_names_do_not_establish_dot_research(self):
        for source in ("ChatGPT","Dot"):
            payload = dict(source=source,title="Отдельный запрос",content_markdown="Ответ пользователю")
            from marvin.core.storage import Outbox
            Outbox(self.core).accept("local-"+source,json.dumps(payload),lambda:None)
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["stats"]["research"],0)
        self.assertFalse(snapshot["reports"])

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

    async def test_file_plan_and_dot_proposal_share_the_local_queue(self):
        from types import SimpleNamespace
        from marvin.system.file_operations import Change
        from marvin.core.jobs import Jobs
        from marvin.system.module import SystemDiagnostics

        self.access.configure(self.grants | {"system_file_changes"})
        store = Store(self.core.path.parent, "system")
        self.addCleanup(store.close)
        stores = {"core": self.core, "system": store}
        jobs = Jobs(stores, self.core.path.parent)
        jobs.operations = self.ops
        system = SystemDiagnostics(SimpleNamespace(stores=stores, jobs=jobs, bus=None, probe=self.probe))
        system.state = "running"
        system.bind_operations(self.ops)
        files = system.files
        from marvin.core.config import prepare_profile
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.home() if os.name == "nt" else None))).resolve()
        prepare_profile(folder)
        files.scope.select(str(folder))
        event = await self.event()
        proposal = self.engine.propose_probe(event, "Контрольный тест", "user", ["A"], 1)
        change = files.operations.prepare(
            self.ops, "shared-queue", [Change(method="create_text", path="note.txt", text="local")],
            self.access.require("operations"),
        )
        self.assertEqual(self.ops.center(pending_only=True)["pending"], 2)
        center = {row["digest"]: row for row in self.ops.center()["items"]}
        result = await self.server.call_tool("dot_propose_probe_operation", {
            "correlation": event.model_dump(mode="json"), "reason": "Контрольный тест",
            "scope": "user", "slots": ["A"], "value": 1,
        })
        self.assertEqual(result[1]["digest"], proposal.digest)
        self.assertEqual(result[1]["plan"]["action"], "set_probe_dword")
        self.assertEqual(center[proposal.digest]["event_id"], event.event_id)
        self.assertIsNone(center[change.digest]["event_id"])
        self.assertNotIn("file_preview", self.ops.pending())
        self.assertEqual(self.ops.pending(local_details=True)["file_preview"], ["local"])
        review = self.ops.pending(proposal.plan.operation_id, local_details=True)
        self.assertEqual(review["digest"], proposal.digest)
        self.assertNotIn("file_preview", review)
        self.assertFalse((folder / "note.txt").exists())
        self.ops.decide(proposal.plan.operation_id, proposal.digest, False)
        self.ops.decide(change.plan.operation_id, change.digest, True)
        self.ops.execute(self.ops.get(change.plan.operation_id).task_id)
        self.assertEqual((folder / "note.txt").read_text(), "local")
        self.assertEqual(self.ops.get(proposal.plan.operation_id).state, "cancelled")
        self.assertEqual(self.ops.get(change.plan.operation_id).state, "succeeded")
        self.assertEqual(self.ops.center(pending_only=True)["pending"], 0)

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

    async def test_dwell_preserves_fresh_source_and_explains_expiration(self):
        await self.subscribe()
        self.access.set_grant("system_inventory", True)
        publish = CATALOG.events.bind("system", self.engine.receive)
        origin = int(time.time())
        tick = origin
        stopping = asyncio.Event()
        with patch("marvin.dot.proactive.time.time", side_effect=lambda: tick):
            worker = asyncio.create_task(self.engine.run(stopping, None))
            try:
                for index, (dwell, ttl) in enumerate((
                    (0, 720), (299, 720), (300, 720), (0, 1), (299, 90), (300, 300)
                )):
                    with self.subTest(dwell=dwell, ttl=ttl):
                        tick = origin + index * 480
                        self.engine.configure({"categories": ["system"], "debounce": dwell})
                        observed = datetime.fromtimestamp(tick, UTC)
                        obs = self.observation(
                            kind="system.free_space_drop", subject_id=f"test-volume-{index}",
                            observed_at=observed, expires_at=observed + timedelta(seconds=ttl),
                            facts={"volume_role": "user", "free_bytes": 5, "capacity_bytes": 40,
                                   "lost_bytes": 20, "interval_seconds": 60},
                        )
                        receipt = publish(obs)
                        self.assertEqual(publish(obs).status, "duplicate")
                        # The worker need not run exactly on the requested second.
                        tick += dwell + 2
                        self.engine.signal()
                        async with asyncio.timeout(3):
                            while True:
                                record = next(row for row in self.engine.snapshot()["history"]
                                              if row["id"] == receipt.event_id)
                                if record["state"] in {"delivered", "expired", "failed"}:
                                    break
                                await asyncio.sleep(.01)
                        sent = [e for e in self.delivered if e["eventId"] == receipt.event_id]
                        if ttl > dwell + 2:
                            self.assertEqual(record["state"], "delivered")
                            self.assertEqual(len(sent), 1)
                            data = sent[0]["data"]
                            self.assertEqual(datetime.fromisoformat(data["expires_at"]), obs.expires_at)
                            deadline = datetime.fromisoformat(data["deliver_by"])
                            self.assertGreater(deadline.timestamp(), tick)
                            self.assertLessEqual(deadline, obs.expires_at)
                        else:
                            self.assertEqual(record["state"], "expired")
                            self.assertEqual(sent, [])
                            self.assertIsNone(record["first_sent"])
                            self.assertEqual(record.get("expiry_reason"), "source_expired_during_dwell"
                                             if ttl <= dwell else "source_expired_before_delivery")
            finally:
                stopping.set()
                self.engine.wake.set()
                await worker

    async def test_measurement_hysteresis_reordering_and_quiet_hours(self):
        await self.subscribe()
        self.engine.configure(
            dict(categories=["system"], debounce=5, low_bytes=10, recovered_bytes=20)
        )
        kind = EventKind(
            "system.volume_space", "system", "operations", ("measurement",), Facts
        )
        start = datetime.now(UTC)

        def measure(position, free, historical=False, role="system"):
            observation = self.observation(
                kind=kind.name,
                source_event_id=str(position),
                position=position,
                transition="measurement",
                observed_at=start,
                historical=historical,
                facts={"free_bytes": free, "capacity_bytes": 100, "volume_role": role},
            )
            return self.engine.receive("system", kind, observation)

        with patch("marvin.dot.proactive.time.time", return_value=start.timestamp()):
            for i, role in enumerate(("unknown", "service", "recovery"), -3):
                measure(i+3, 1, role=role)
            self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
            measure(3, 9)
            measure(4, 15)
            self.assertIsNone(self.store.run(self.engine.claim, self.engine.sub))
            measure(6, 21)
            measure(5, 8)
            measure(7, 8, True)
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
            measure(8, 5)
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

    async def test_event_briefing_concurrency_permissions_and_recovery(self):
        from marvin.dot.contracts import Report
        from marvin.dot.service import append

        async def call(name, **args):
            reply = await self.server.call_tool(name, args)
            return reply[1] if isinstance(reply, tuple) else reply.structuredContent

        async def read():
            return await call("dot_get_latest_briefing")

        async def update(data, base, *cards):
            return await call("dot_update_briefing_for_event", base_revision=base,
                              cards=list(cards), correlation={k: data[k] for k in Correlation.model_fields})

        def card(category, text, observed):
            return dict(category=category, title=category, provenance="Test source", text=text, observed_at=observed)

        self.service.configure({"allowed": ["projects", "system", "tasks"]})
        self.assertEqual(await read(), {"report": None, "revision": None})
        t = datetime.now(UTC) - timedelta(minutes=3)
        with patch("marvin.dot.service.time.time", return_value=t.timestamp()):
            self.store.run(lambda db: append(db, event_id="sample", category="system", kind="cpu", source="test",
                           severity="info", observed=t.timestamp(), summary="original"))
        unchanged = card("system", "restricted contents", t) | {
            "event_ids": ["sample"], "links": [{"label": "source", "url": "https://example.org/evidence"}],
            "rich_response": {"version": 1, "blocks": [{"type":"markdown", "text":"**original**"}]}}
        initial = Report(version=1, briefing_id="initial", generated_at=t, valid_until=t+timedelta(days=1),
                         timezone="UTC", cards=[unchanged, card("projects", "start", t)])
        self.service.publish(initial, lambda: None)
        first = await read()
        original_card = first["report"]["cards"][0]
        self.assertEqual(original_card["links"], unchanged["links"])
        self.assertEqual(original_card["rich_response"]["blocks"][0]["text"], "**original**")
        original_samples = self.service.local_snapshot()["report"]["cards"][0]["observations"]
        # Legacy receipts and journal arrivals are wall times. Give the fixture
        # distinct instants even on hosts whose clock ticks span both writes.
        later_arrival = time.time() + 1
        with patch("marvin.dot.service.time.time", return_value=later_arrival):
            self.store.run(lambda db: append(db, event_id="sample", revision=2, category="system", kind="cpu",
                           source="test", severity="info", observed=later_arrival, summary="newer sample"))
        # Simulate an older installation that had not materialized evidence per edition.
        self.store.run(lambda db: db.execute("UPDATE briefings SET observation_limits=NULL WHERE id='initial'"))
        self.assertEqual(self.service.local_snapshot()["report"]["cards"][0]["observations"], original_samples)
        await self.event()
        event_a = self.delivered[0]["data"]

        # Two deliveries may be researched concurrently even when separated by the notification cooldown.
        await asyncio.sleep(1.05)
        later = self.observation(subject_id="second")
        self.sink(later)
        event_b = self.store.run(self.engine.claim, self.engine.sub)["data"]
        a = card("projects", "new project state", event_a["observed_at"])
        b = card("tasks", "new task state", event_b["observed_at"])
        self.service.configure({"allowed": ["projects", "tasks"]})
        self.assertNotIn("restricted contents", json.dumps(await read()))
        denied = await update(event_a, first["revision"], unchanged | {"observed_at": event_a["observed_at"]})
        self.assertEqual(denied["code"], "permission_denied")

        self.service.configure({"allowed": ["projects"]})
        self.assertEqual((await update(event_b, first["revision"], b))["code"], "permission_denied")
        self.service.configure({"allowed": ["projects", "tasks"]})

        receipts = await asyncio.gather(update(event_a, first["revision"], a), update(event_b, first["revision"], b))
        self.assertCountEqual([row.get("code", "published") for row in receipts], ["published","briefing_changed"])
        loser = next(i for i, row in enumerate(receipts) if "code" in row)
        changes = [(event_a, a), (event_b, b)]
        event, replacement = changes[loser]
        receipts[loser] = await update(event, (await read())["revision"], replacement)
        self.assertIn("briefing_id", receipts[loser])
        self.assertEqual(await update(event, first["revision"], replacement), receipts[loser])
        self.assertEqual((await update(event, None, replacement | {"text":"other"}))["code"], "conflict")
        self.assertEqual(len(self.service.local_snapshot()["history"]), 3)

        self.service.configure({"allowed": ["projects", "system", "tasks"]})
        latest = await read()
        by_category = {c["category"]: c for c in latest["report"]["cards"]}
        self.assertEqual(by_category["system"], original_card)
        self.assertEqual(by_category["projects"]["text"], a["text"])
        self.assertEqual(by_category["tasks"]["text"], b["text"])
        self.assertLessEqual(by_category["tasks"]["fresh_for_seconds"], 120)
        self.assertEqual(self.service.local_snapshot()["report"]["cards"][0]["observations"], original_samples)
        stale_full = initial.model_copy(update={"briefing_id":"late-full", "generated_at":datetime.now(UTC)})
        with self.assertRaisesRegex(ValueError, "stale_observation"):
            self.service.publish(stale_full, lambda: None)

        # A late observation has a valid lease but cannot replace a fresher card after a re-read.
        await asyncio.sleep(1.05)
        old = self.observation(subject_id="third", observed_at=t + timedelta(seconds=1))
        self.sink(old)
        event_c = self.store.run(self.engine.claim, self.engine.sub)["data"]
        self.assertEqual((await update(event_c, latest["revision"],
                                       card("projects", "older project", event_c["observed_at"]),
                                       card("tasks", "older task", event_c["observed_at"])))["code"], "stale_observation")
        self.assertEqual(await read(), latest)

        # Reopen SQLite and restore its registered receiver from the persisted subscription.
        directory = self.store.path.parent
        self.store.close()
        self.store = Store(directory, "dot")
        self.addCleanup(self.store.close)
        self.service = Service(self.store, self.core)
        self.requests = Requests(
            self.service, self.probe.check,
            authority=self.access.grant_identity, generation=self.access.generation,
        )
        self.addAsyncCleanup(self.requests.close)
        self.engine = self.requests.proactive
        self.engine.registry = CATALOG.events
        self.engine.reconcile()
        self.server = create_server(self.probe, dot=self.service, requests=self.requests)
        self.assertEqual(await read(), latest)
        self.assertEqual(await update(event, first["revision"], replacement), receipts[loser])
        self.service.configure({"allowed": []})
        self.assertEqual(await read(), {"report": None, "revision": None})
        self.assertEqual((await update(event, first["revision"], replacement))["code"], "permission_denied")
        self.access.configure(self.grants - {"dot_briefing_read"})
        self.assertEqual((await read())["code"], "permission_denied")
        self.assertEqual(len(self.service.local_snapshot()["history"]), 3)

    async def test_event_patch_uses_visible_revision_and_keeps_current_hidden_cards(self):
        async def call(name, **args):
            response = await self.server.call_tool(name, args)
            return response[1] if isinstance(response, tuple) else response.structuredContent

        self.service.configure({"allowed": ["projects", "system", "tasks"]})
        stamp = datetime.now(UTC) - timedelta(minutes=3)
        for key, categories in (("visible", ["projects", "tasks"]), ("private", ["system"])):
            stamp += timedelta(seconds=1)
            result = await call("dot_publish_briefing", report={
                "version": 1, "briefing_id": key, "timezone": "UTC",
                "generated_at": stamp.isoformat(), "valid_until": (stamp + timedelta(hours=1)).isoformat(),
                "cards": [{"category": c, "title": c, "text": key + "-" + c, "observed_at": stamp.isoformat(),
                           "provenance": "test"} for c in categories],
            })
            self.assertEqual(result["briefing_id"], key)
        self.service.configure({"allowed": ["projects", "tasks"]})
        before = await call("dot_get_latest_briefing")
        self.assertIsNotNone(before["report"])
        self.assertEqual(before["report"]["briefing_id"], "visible")

        await self.event()
        payload = self.delivered[0]["data"]
        published = await call("dot_update_briefing_for_event", base_revision=before["revision"],
                               correlation={k: payload[k] for k in Correlation.model_fields},
                               cards=[{"category": "projects", "title": "Change", "text": "updated",
                                       "provenance": "test", "observed_at": payload["observed_at"]}])
        self.assertIn("briefing_id", published)
        current = await call("dot_get_latest_briefing")
        self.assertEqual(current["report"]["briefing_id"], published["briefing_id"])
        self.assertEqual({c["category"]: c["text"] for c in current["report"]["cards"]},
                         {"projects": "updated", "tasks": "visible-tasks"})
        self.service.configure({"allowed": ["projects", "system", "tasks"]})
        current = await call("dot_get_latest_briefing")
        self.assertIn("private-system", [c["text"] for c in current["report"]["cards"]])

    def test_existing_briefing_migrates_with_backup(self):
        import pysqlite3
        from marvin.dot import briefing_editions
        from marvin.dot.schema import SCHEMA

        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        before = 10  # Published schema with significant-event investigation and no delivery receipts.
        db = pysqlite3.connect(str(directory / "dot.sqlite"))
        t = datetime.now(UTC)
        legacy = dict(version=1, briefing_id="existing", generated_at=t.isoformat(),
                      valid_until=(t + timedelta(hours=1)).isoformat(), timezone="UTC",
                      cards=[dict(category="projects", title="P", text="Previously published", provenance="test",
                                  observed_at=(t-timedelta(minutes=2)).isoformat())])
        with db:
            for migration in SCHEMA[1][:before]:
                for statement in migration:
                    db.execute(statement)
            db.execute(f"pragma application_id={SCHEMA[0]}")
            db.execute(f"pragma user_version={before}")
            db.execute("INSERT INTO briefings(id,generated,received,report,observation_limits) VALUES (?,?,?,?,?)",
                       ("existing",t.timestamp(),t.isoformat(),json.dumps(legacy),None))
            db.execute("INSERT INTO settings VALUES ('preferences',?)", (json.dumps({"allowed":["projects"]}),))
            db.execute("""INSERT INTO briefing_requests(id,created,expires,state,day,trigger,max_attempts,retry_at,published_id)
                          VALUES ('old-briefing',0,10,'published','today','manual',1,0,'existing')""")
            db.execute("""INSERT INTO significant_events(id,provider,source_id,digest,kind,category,subject,observed,
                          expires,body,created,transition,priority,state,due,deliver_by,first_sent,investigated_at)
                          VALUES ('old-event','provider','source','digest','kind','projects','subject',0,100,'{}',
                                  0,'point',2,'answered',0,100,1,2)""")
        db.close()
        store = Store(directory, "dot")
        self.addCleanup(store.close)
        migrated = briefing_editions.latest(Service(store, self.core), lambda: None)
        self.assertEqual(migrated.report.cards[0].observed_at, t-timedelta(minutes=2))
        self.assertEqual(migrated.report.briefing_id, "existing")
        # Old terminal states alone establish neither a transport receipt nor an ACK time.
        self.assertEqual(tuple(store.db.execute(
            "SELECT first_attempt_at,delivered_at,started_at FROM briefing_requests").fetchone()), (None,None,None))
        self.assertEqual(tuple(store.db.execute(
            "SELECT first_attempt_at,delivered_at,first_sent,investigated_at FROM significant_events").fetchone()), (None,None,1,2))
        self.assertTrue((directory / "backups" / f"before-v{before}" / "dot.sqlite").is_file())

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
        messages = json.loads((docs / "message-tools.schema.json").read_text(encoding="utf8"))
        self.assertEqual(messages["marvin_show_message"], tools["marvin_show_message"].inputSchema)
        schemas = json.loads((docs / "dot-tools.schema.json").read_text())
        for name in (
            "dot_get_latest_briefing",
            "dot_update_briefing_for_event",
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

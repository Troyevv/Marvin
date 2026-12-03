import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.system import history
from marvin.system.collect import read_lines
from marvin.system.contracts import Disk, Event, EventFilter, Hardware, SourceReport
from marvin.system.sources import SOURCES

class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stores = {key: Store(self.profile, key) for key in ("core","system")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        probe = SimpleNamespace(access=self.access, check=self.access.require, window=SimpleNamespace())
        self.jobs = Jobs(self.stores, self.profile)
        self.registry = Registry(self.stores, EventBus(), self.access, self.jobs, probe)
        self.system = self.registry.modules["system"]
        self.gateway = Gateway("system-test", probe=probe)
        self.registry.register_tools(self.gateway)
        await self.registry.change("system", True)
        self.access.configure({"jobs", "system_inventory", "system_network", "system_event_metadata"})
        await self.jobs.start()
        self.addAsyncCleanup(self.jobs.stop)

    async def finish(self, identifier, timeout=6):
        async with asyncio.timeout(timeout):
            while (task := self.jobs.get(identifier, True))["state"] in ("running","queued"):
                await asyncio.sleep(.03)
        return task

    async def test_live_gateway_catalog_and_retries(self):
        catalog = {t.name: t for t in await self.gateway.list_tools()}
        for name in ("system_collect_snapshot","system_get_snapshot","system_list_snapshots","system_get_observations"):
            tool = catalog[name]
            for schema in (tool.inputSchema, tool.outputSchema):
                self.assertIsNotNone(schema)
                def check(node):
                    if isinstance(node, dict):
                        if "$ref" in node:
                            self.assertIn(node["$ref"].split("/")[-1], schema["$defs"])
                        for v in node.values(): check(v)
                    if isinstance(node, list):
                        for v in node: check(v)
                check(schema)
        with patch("marvin.system.collect.sys.platform", "linux"):
            arguments = {"category":"gpu","idempotency_key":"screen"}
            first = await self.gateway.call_tool("system_collect_snapshot", arguments)
            task = first[1]["task_id"]
            self.assertEqual((await self.gateway.call_tool("system_collect_snapshot",arguments))[1]["task_id"], task)
            self.assertEqual((await self.finish(task))["state"], "succeeded")
            page = await self.gateway.call_tool("system_get_snapshot", {"category":"gpu","snapshot_id":task})
            self.assertEqual(page[1]["snapshot"]["status"], "unavailable")
            self.assertIsNone(page[1]["items"][0]["metrics"][0]["value"])
            self.assertEqual(page[1]["items"][0]["metrics"][0]["reason"], "unsupported")
            with self.assertRaisesRegex(ValueError,"conflict"):
                await self.system.submit("resources","screen",None)
        self.access.set_grant("system_event_metadata", False)
        denied = await self.gateway.call_tool("system_list_snapshots", {"category":"events"})
        self.assertTrue(denied.isError)
        self.assertEqual(denied.structuredContent["code"], "permission_denied")

    async def test_cancellation_revoke_shutdown_and_storage_jobs(self):
        for action in ("cancel","revoke","disable","shutdown"):
            with self.subTest(action=action):
                started, closed = asyncio.Event(), asyncio.Event()
                async def hanging(*args):
                    started.set()
                    try:
                        await asyncio.Future()
                    finally:
                        closed.set()
                with patch("marvin.system.module.collect", hanging):
                    task = await self.system.submit("resources",action,None)
                    await asyncio.wait_for(started.wait(), 4)
                    for kind in ("backup", "verify_storage"):
                        job = self.jobs.submit(kind,"mcp-"+kind+action)
                        self.jobs.wake.set()
                        self.assertEqual((await self.finish(job))["state"],"succeeded")
                    if action == "cancel":
                        self.jobs.cancel(task, True)
                    elif action == "revoke":
                        self.access.set_grant("system_inventory", False)
                    elif action == "disable":
                        await self.registry.change("system", False)
                    else:
                        await asyncio.wait_for(self.jobs.stop(), 3)
                    self.assertIn((await self.finish(task))["state"], ("cancelled","failed"))
                    self.assertTrue(closed.is_set())
                    self.assertFalse(self.stores["system"].run(history.history,"resources",None,20).items)
                await self.registry.change("system",True)
                self.access.configure({"jobs","system_inventory"})

    async def test_partial_sources_frozen_pages_and_evidence(self):
        at = datetime.now(UTC)
        async def storage(src, options):
            rows = [] if src.key=="physical" else [Disk(
                kind="volume", name=f"volume{i}", device_id=f"id{i}", source=src.key, observed_at=at,
                metrics=[{"name":"free","value":1,"unit":"bytes"},{"name":"capacity","value":100,"unit":"bytes"}])
                for i in range(5)]
            return SourceReport(source=src.key,coverage=src.coverage,observed_at=at,rows=len(rows),
                                issues=[] if rows else ["access_denied"]), rows
        with patch("marvin.system.module.collect",storage):
            task = await self.system.submit("storage","page",None)
            self.assertEqual((await self.finish(task))["state"],"succeeded")
        store = self.stores["system"]
        pg = store.run(history.page,task,"storage",0,2,"VOLUME")
        self.assertEqual(pg.snapshot.status,"partial")
        self.assertEqual([r.name for r in pg.items], ["volume0","volume1"])
        self.assertEqual(store.run(history.page,task,"storage",pg.next_offset,2,"volume").items[0].name,"volume2")
        obs = store.run(history.observations,task,"storage",0,10).items
        self.assertEqual(len(obs),5)
        self.assertEqual(obs[0].expires_at,at+timedelta(minutes=15))
        self.assertEqual(obs[0].facts.free_bytes,1)
        self.assertEqual(pg.items[0].observed_at,at)
        self.assertEqual(len(store.run(history.page,task,"storage",0,2,"%").items),0)
        with self.assertRaisesRegex(ValueError,"source_unavailable"):
            store.run(history.page,task,"events",0,2,"")
        stream = asyncio.StreamReader()
        stream.feed_data(b'{"issue":"access_denied"}\n{"unknown":1}\n')
        stream.feed_eof()
        issues = set()
        await read_lines(stream,"event",[],issues)
        self.assertEqual(issues, {"invalid_source_data","access_denied"})
        with self.assertRaises(ValueError):
            EventFilter(start=at-timedelta(days=12),end=at)

    async def test_native_windows_sources(self):
        if sys.platform != "win32":
            self.skipTest("Windows APIs")
        import ctypes
        if os.getenv("MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"):
            self.assertFalse(ctypes.windll.shell32.IsUserAnAdmin())
        required = {"hardware":{"os","computer","cpu"}, "resources":{"cpu","memory"},
                    "processes":{"process"}, "applications":{"application"}, "services":{"service"},
                    "adapters":{"adapter"}, "connections":{"tcp"}, "storage":{"volume"},
                    "reachability":{"ping"}, "scheduler":{"scheduled_task"}}
        for category in SOURCES:
            with self.subTest(category=category):
                task = await self.system.submit(category,"native-"+category,
                    EventFilter() if category=="events" else None)
                finished = await self.finish(task,timeout=100)
                self.assertEqual(finished["state"],"succeeded", finished["error"])
                pg = self.stores["system"].run(history.page,task,category,0,20,"")
                reports = {s.source:(s.rows,s.issues) for s in pg.snapshot.sources}
                print("R3.1", category, reports, flush=True)
                kinds = {r.kind for r in pg.items}
                while pg.next_offset is not None:
                    pg = self.stores["system"].run(history.page,task,category,pg.next_offset,20,"")
                    kinds.update(r.kind for r in pg.items)
                self.assertTrue(required.get(category,set()) <= kinds, reports)
                self.assertFalse(any("invalid_source_data" in issues for _,issues in reports.values()))

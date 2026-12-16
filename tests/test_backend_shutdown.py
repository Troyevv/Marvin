"""Deterministic shutdown boundaries using real SQLite stores, not elapsed sleeps."""
import asyncio
from contextlib import ExitStack, closing
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from marvin.core.jobs import Jobs
from marvin.core.storage import Store


class QueueShutdownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.profile = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stores = {name: self.stack.enter_context(closing(Store(self.profile, name)))
                       for name in ("core", "system", "edgpt")}
        self.jobs = Jobs(self.stores, self.profile)

    async def stop_at_backup_boundary(self, final):
        entered, release = threading.Event(), threading.Event()
        target = self.jobs.databases[-1] if final else self.jobs.databases[0]
        original = self.stores[target].backup

        def backup(destination):
            original(destination)
            entered.set()
            if not release.wait(10):
                raise RuntimeError("test barrier not released")

        identifier = self.jobs.submit("backup", "boundary")
        with patch.object(self.stores[target], "backup", side_effect=backup):
            await self.jobs.start()
            stopping = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                stopping = asyncio.create_task(self.jobs.stop())
                async with asyncio.timeout(5):
                    while not self.jobs.stopping:
                        await asyncio.sleep(0)
                release.set()
                await asyncio.wait_for(stopping, 5)
            finally:
                release.set()
                if stopping is not None:
                    await stopping
                else:
                    await self.jobs.stop()
        return identifier, self.jobs.get(identifier)

    async def test_stop_after_last_backup_commits_success(self):
        identifier, job = await self.stop_at_backup_boundary(final=True)
        self.assertEqual(job["state"], "succeeded", job)
        self.assertEqual(job["checkpoint"], len(self.stores))
        self.assertEqual(job["result"]["backup_id"], identifier)
        self.assertEqual(job["result"]["databases"], list(self.jobs.databases))
        for name in self.stores:
            with closing(__import__("pysqlite3").connect(
                    self.profile / "backups" / identifier / (name + ".sqlite"))) as db:
                self.assertEqual(db.execute("pragma quick_check").fetchone()[0], "ok")

    async def test_stop_mid_backup_records_completed_step_without_false_success(self):
        identifier, job = await self.stop_at_backup_boundary(final=False)
        self.assertEqual(job["state"], "interrupted", job)
        self.assertEqual(job["checkpoint"], 1)
        self.assertEqual(job["error"], "runtime_stopped")
        self.assertIsNone(job["result"])
        self.assertEqual(len(list((self.profile / "backups" / identifier).glob("*.sqlite"))), 1)

    async def test_cancel_provider_supervisor_joins_its_handler(self):
        entered, exited = asyncio.Event(), asyncio.Event()
        children = []

        async def handler(identifier, plan, progress):
            children.append(asyncio.current_task())
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                exited.set()

        self.jobs.register_handler("test_read", handler)
        identifier = self.jobs.submit_provider("test_read", "provider", ["read"], None)
        self.stores["core"].run(self.jobs.claim)
        supervisor = asyncio.create_task(self.jobs.run_provider(identifier, "test_read", '["read"]'))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            supervisor.cancel()
            await asyncio.wait_for(supervisor, 5)
            self.assertTrue(exited.is_set(), "provider handler survived its supervisor")
            self.assertTrue(children[0].done())
            self.assertEqual(self.jobs.get(identifier)["state"], "cancelled")
        finally:
            for child in children:
                if not child.done():
                    child.cancel()
            await asyncio.gather(*children, return_exceptions=True)

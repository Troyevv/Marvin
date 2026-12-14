"""One panel-bound read-only UAC session; Windows QA uses a disposable split logon."""

import asyncio
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from marvin.core import ipc
from marvin.core.jobs import Jobs
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.system import analysis_uac as admin
from marvin.system.file_service import Files


class PanelSession(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile, self.root = base / "profile", base / "root"
        profile.mkdir()
        self.root.mkdir()
        stores = {name: Store(profile, name) for name in ("core", "system")}
        for store in stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        self.access.configure({"system_file_metadata", "jobs"})
        probe = SimpleNamespace(access=self.access, check=self.access.require)
        jobs = Jobs(stores, profile)
        self.files = Files(SimpleNamespace(jobs=jobs, state="running", probe=probe, store=stores["system"]))
        self.scope = self.files.scope.select(self.root)
        self.window = SimpleNamespace(is_alive=lambda: True, panel_token="f"*64)
        self.addAsyncCleanup(self.files.analysis.stop)

    def call(self, action, identifier=None, **fields):
        cmd = ipc.FileAnalysisView(op="file_analysis", action=action, panel_token="f"*64, key=uuid4().hex,
                                   scope_id=self.scope, elevated=True, request_id=identifier, **fields)
        return admin.local_view(self.files, cmd, self.window)

    async def test_only_live_owner_can_request_a_fixed_root(self):
        with patch.object(admin.Session, "_host") as host:
            with self.assertRaises(ValueError):
                await self.call("analyze", directory="other")
            with self.assertRaises(ValueError):
                await self.call("read", "a"*32)
            self.window.panel_token = "b"*64
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                await self.call("analyze")
            host.assert_not_called()
        for field in ("root", "command", "action", "scope_id", "elevated", "panel_token"):
            with self.assertRaises(ValueError):
                ipc.AnalysisPage(**{field: "other"})

    async def test_never_attached_to_jobs_or_public_snapshots(self):
        with patch.object(admin.Session, "_host", lambda session: session.stop.wait(10)):
            key = (await self.call("analyze"))["request_id"]
            analysis = self.files.analysis
            self.assertIsNone(analysis.latest(self.scope))
            self.assertFalse(analysis.snapshots or analysis.requests or analysis.pending)
            with self.assertRaises(ValueError):
                analysis.report(key, self.scope)
            with self.assertRaises(ValueError):
                await self.call("analyze")
            with self.assertRaises(ValueError):
                await self.call("read", "0"*32)
            session = analysis.local_admin
            self.access.configure({"system_file_metadata"})
            with self.assertRaises(ValueError):
                await self.call("read", key)
            await self.call("cancel", key)
            self.assertTrue(session.task.done())
            self.assertIsNone(analysis.local_admin)

    async def test_gateway_and_dot_cannot_use_the_local_identifier_or_start_uac(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        self.access.module("dot", True)
        self.access.configure({"system_file_metadata", "system_file_analysis", "jobs", "dot_proactive"})
        gateway = Gateway("analysis", probe=self.files.module.probe)
        file_tools.register(gateway, self.files)
        with patch.object(admin.Session, "_host", lambda session: session.stop.wait(10)):
            key = (await self.call("analyze"))["request_id"]
            session = self.files.analysis.local_admin
            try:
                for verb in ("get", "cancel", "release"):
                    result = await gateway.call_tool(f"system_{verb}_file_analysis",
                                                     dict(scope_id=self.scope, request_id=key))
                    self.assertTrue(result.isError)
                    self.assertEqual(result.structuredContent["code"], "source_unavailable")
                    self.assertFalse(session.stop.is_set())
                for field in ("elevated", "origin", "panel_token", "local"):
                    result = await gateway.call_tool("system_request_file_analysis",
                        dict(idempotency_key="test-key", scope_id=self.scope, **{field: True}))
                    self.assertTrue(result.isError)
                    self.assertEqual(result.structuredContent["code"], "invalid_argument")
                analysis = self.files.analysis
                for receipt in (analysis.completion_receipt, analysis.receipt):
                    with self.assertRaisesRegex(ValueError, "source_unavailable"):
                        receipt(key)
                self.assertFalse(analysis.snapshots or analysis.requests or analysis.pending)
            finally:
                await self.call("release", key)

    async def test_late_uac_response_after_panel_loss_is_rejected(self):
        with patch.object(admin.Session, "_host", lambda session: session.stop.wait(10)):
            key = (await self.call("analyze"))["request_id"]
            session = self.files.analysis.local_admin
            self.window.is_alive = lambda: False
            with self.assertRaises(ValueError):
                await self.call("read", key)
            with self.assertRaisesRegex(ValueError, "snapshot_expired"):
                session.check()
            await self.files.analysis.stop()
            self.assertTrue(session.task.done())

    @unittest.skipUnless(os.name == "nt" and os.getenv("MARVIN_QA_SPLIT_NTFS") == "1"
                         and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted", "isolated split Windows account")
    async def test_windows_ntfs(self):
        import psutil
        import win32process
        from marvin.pr_testing.session import _launch_identity

        folder = self.root / "tree"
        folder.mkdir()
        for n in range(125):
            (folder / f"entry-{n:03}.txt").write_bytes(b"x" * (n + 1))
        children = []
        runas = admin.uac._runas
        def observe(*args):
            process = runas(*args)
            child = psutil.Process(win32process.GetProcessId(process))
            children.append(child)
            token = _launch_identity(child.pid)
            print("NTFS worker", child.pid, token[2:], flush=True)
            self.assertEqual(token[:2], _launch_identity(os.getpid())[:2])
            self.assertEqual(token[2:], (2, True, 12288))
            return process

        async def open_tree():
            key = (await self.call("analyze"))["request_id"]
            for _ in range(120):
                page = await self.call("read", key, view="children")
                if page["state"] == "completed":
                    print("NTFS root", page["state"], page["progress"]["files"], flush=True)
                    self.assertEqual(page["progress"]["files"], 125)
                    self.assertEqual(page["items"][0]["path"], "tree")
                    return key
                self.assertIn(page["state"], ("running", "queued"))
                await asyncio.sleep(.2)
            self.fail("Snapshot did not complete")

        with patch.object(admin.uac, "_runas", observe):
            print("NTFS runtime", os.getpid(), _launch_identity(os.getpid())[2:], flush=True)
            # Observe the real scanner during traversal, without pausing or mocking it.
            with tempfile.TemporaryDirectory(dir=self.root) as directory:
                for i in range(120):
                    part = Path(directory, str(i))
                    part.mkdir()
                    for n in range(100):
                        (part / str(n)).touch()
                key = (await self.call("analyze"))["request_id"]
                session = self.files.analysis.local_admin
                async with asyncio.timeout(25):
                    while not session.ready.is_set() and not session.task.done():
                        await asyncio.sleep(.001)
                page = await self.call("read", key, view="files")
                self.assertEqual(page["state"], "running")
                self.assertFalse(page["items"])
                self.assertIsNotNone(page["progress"])
                await self.call("cancel", key)
                self.assertFalse(children[-1].is_running())
                print("NTFS active cancel exited", page["progress"], flush=True)
            for reason in ("release", "cancel", "panel", "stop"):
                key = await open_tree()
                first = await self.call("read", key, directory="tree", view="files")
                self.assertEqual((len(first["items"]), first["next_offset"]), (50, 50))
                second = await self.call("read", key, directory="tree", view="files", offset=50, revision=first["revision"])
                self.assertFalse({x["path"] for x in first["items"]}.intersection(x["path"] for x in second["items"]))
                found = await self.call("read", key, view="files", query="entry-003")
                self.assertEqual([x["path"] for x in found["items"]], ["tree\\entry-003.txt"])
                analysis = self.files.analysis
                self.assertFalse(analysis.snapshots or analysis.requests or analysis.pending)
                if reason == "panel":
                    self.window.is_alive = lambda: False
                    await asyncio.wait_for(asyncio.shield(analysis.local_admin.task), 8)
                    self.window.is_alive = lambda: True
                elif reason == "stop":
                    await analysis.stop()
                else:
                    await self.call(reason, key)
                self.assertFalse(children[-1].is_running())
                print("NTFS navigation search pagination isolated worker exited", reason, flush=True)
            self.assertEqual(len(children), 5)


if __name__ == "__main__":
    unittest.main(argv=[__file__], verbosity=2)

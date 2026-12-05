"""The local report and the public MCP result must describe the same observation."""

import asyncio
from contextlib import nullcontext
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from jsonschema import validate

from marvin.mcp.access import LocalAccess
from marvin.mcp.gateway import Gateway
from marvin.system.file_index import FileIndex
from marvin.system.file_scope import FileScope
from marvin.system.monitor_tools import register


class IndexStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scope = FileScope(profile)
        self.token = self.scope.select(self.root)
        access = LocalAccess()
        access.module("system", True)
        access.configure({"system_file_metadata"})
        probe = SimpleNamespace(access=access, window=SimpleNamespace(), check=access.require)
        module = SimpleNamespace(files=SimpleNamespace(scope=self.scope), probe=probe,
                                 jobs=SimpleNamespace(profile=profile), state="running")
        module.index = self.index = FileIndex(module)
        self.gateway = Gateway("Index contract", probe=probe, stateless_http=True, json_response=True)
        register(self.gateway, module)
        self.addAsyncCleanup(self.index.stop)

    async def until(self, state):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            data = await asyncio.to_thread(self.index.report, self.token, 24)
            if data["state"] == state:
                return data
            await asyncio.sleep(.04)
        self.fail(f"Missing {state}, last state {data['state']}")

    async def read_tool(self):
        return await self.gateway.call_tool("system_get_file_index", {"scope_id": self.token})

    async def test_elevated_index_refusal_keeps_the_public_reason_and_hides_analytics(self):
        # The primary Windows runner exercises the real rejecting guard. Ordinary
        # and POSIX jobs inject only the refusal to verify its public mapping.
        elevated = os.name == "nt" and ctypes.windll.shell32.IsUserAnAdmin()
        guard = nullcontext() if elevated else patch("marvin.system.file_index.require_ordinary_token",
                                                    side_effect=PermissionError("ordinary_token_required"))
        with guard:
            with self.assertRaisesRegex(ValueError, "^ordinary_token_required$"):
                self.index.report(self.token, 24)
            for tool in ("system_get_file_index", "system_request_file_index_analysis"):
                response = await self.gateway.call_tool(tool, {"scope_id": self.token})
                self.assertTrue(response.isError)
                self.assertEqual(response.structuredContent["code"], "ordinary_token_required")
                self.assertNotIn("data", response.structuredContent)
            self.assertFalse(self.index.commands)
            module = self.index.module
            module.probe.access.set_grant("system_inventory", True)
            module.check = lambda category, epoch=None: module.probe.access.require("system_inventory", epoch)
            module.monitor = SimpleNamespace(hardware={"ramUsed": 1024})
            load = await self.gateway.call_tool("system_get_current_load", {})
            self.assertEqual(load[1]["data"]["ramUsed"], 1024)

    async def test_analysis_is_explicit_and_preserves_manual_pause(self):
        self.index.module.monitor = SimpleNamespace(hardware={}, settings={})
        self.index.start()
        await self.until("ready")
        receipt = await self.gateway.call_tool("system_request_file_index_analysis", {"scope_id": self.token})
        self.assertEqual(receipt[1]["data"], {"scope_id": self.token, "status": "requested"})
        self.index.command(self.token, "pause")
        await self.until("paused")
        refused = await self.gateway.call_tool("system_request_file_index_analysis", {"scope_id": self.token})
        self.assertTrue(refused.isError)
        self.assertEqual(refused.structuredContent["code"], "index_paused")
        self.assertTrue((await self.read_tool())[1]["data"]["paused"])
        self.scope.revoke(self.token)
        denied = await self.gateway.call_tool("system_request_file_index_analysis", {"scope_id": self.token})
        self.assertTrue(denied.isError)
        self.assertEqual(denied.structuredContent["code"], "permission_denied")

    async def test_request_on_ready_reuses_committed_index_without_claiming_a_new_traversal(self):
        self.index.module.monitor = SimpleNamespace(hardware={}, settings={})
        for name in ("keep-a", "keep-b"):
            (self.root / name).write_bytes(b"retained")
        self.index.start()
        before = await self.until("ready")
        self.index.command(self.token, "analyze")
        # The getter may still see the old committed ready row immediately after the request.
        for _ in range(300):
            after = self.index.report(self.token, 24)
            if after["ordinary"]["origin"] == "cached":
                break
            await asyncio.sleep(.02)
        self.assertEqual(after["file_count"], before["file_count"])
        self.assertEqual(after["logical_bytes"], before["logical_bytes"])
        self.assertEqual(after["ordinary"]["origin"], "cached")
        self.assertEqual(after["ordinary"]["enumerated"], 0)
        self.assertEqual(after["ordinary"]["committed"], 0)
        self.assertEqual(after["processed"], before["processed"])
        self.assertIsNone(after["ordinary"]["traversal_seconds"])
        self.assertIsNone(after["ordinary"]["durable_seconds"])
        self.assertIsNone(after["ordinary"]["first_ranking_seconds"])

    async def test_committed_timing_partitions_actual_writer_turns(self):
        self.index.module.monitor = SimpleNamespace(hardware={}, settings={})
        for dirname in ("games", "photos"):
            folder = self.root / dirname
            folder.mkdir()
            for n in range(8):
                (folder / str(n)).write_bytes(b"some metadata")
        self.index.command(self.token, "analyze")
        self.index.start()
        report = await self.until("ready")
        ordinary = report["ordinary"]
        wall = ordinary["wall_seconds"]
        self.assertLessEqual(ordinary["traversal_seconds"], ordinary["durable_seconds"])
        self.assertEqual(ordinary["origin"], "requested")
        self.assertEqual(ordinary["durable_seconds"], ordinary["elapsed_seconds"])
        self.assertAlmostEqual(sum(wall.values()), ordinary["elapsed_seconds"], places=6)
        self.assertLessEqual(wall["unattributed"], max(.05, .05 * ordinary["elapsed_seconds"]))
        for phase in ("schedule", "sql_apply", "sql_commit", "dispatch", "sql_state", "prune_check",
                      "ticket_check", "grant", "publication_lock"):
            self.assertGreater(wall[phase], 0, phase)
        # Read-only polls cannot renew a completed user-priority run.
        self.assertFalse(self.index.activity.requested(self.token))
        self.assertEqual(ordinary["elapsed_seconds"], (await self.read_tool())[1]["data"]["ordinary"]["elapsed_seconds"])

    async def test_last_authorization_denial_does_not_mark_a_returned_report(self):
        from unittest.mock import patch
        from marvin.system import file_index

        self.index.activity.start(self.token)
        original = file_index.snapshot
        def revoke_before_publication(data):
            validated = original(data)
            self.scope.revoke(self.token)
            return validated

        with patch.object(file_index, "snapshot", side_effect=revoke_before_publication):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.index.report(self.token, 24)
        telemetry = self.index.activity.snapshot(self.token)
        self.assertNotIn("last_report_seconds", telemetry)
        self.assertNotIn("first_ranking_seconds", telemetry)

    async def test_live_rate_during_reconciliation_of_a_populated_index(self):
        from contextlib import closing
        from unittest.mock import patch
        from marvin.system import file_index, index_store

        self.index.module.monitor = SimpleNamespace(hardware={})
        for i in range(515):
            (self.root / str(i)).touch()
        self.index.start()
        await self.until("ready")
        await self.index.stop()
        (self.root / "0").unlink()

        # Drive actual worker transactions at known wall intervals while keeping
        # the previous index, counts and identity data. One wake per service turn
        # makes both enumeration and the stale-row sweep externally observable.
        with closing(index_store.open_index(self.index.path)) as db:
            with db:
                db.execute("UPDATE roots SET processed=?,entries_per_second=28 WHERE scope=?",
                           (4_898_684, self.token))
            self.index.stopping.clear()
            self.index.database_ready.set()
            self.index.command(self.token, "reconcile")
            self.index.apply_commands(db)
            self.index.command(self.token, "analyze")
            with patch.object(file_index, "time", wraps=time) as clock:
                clock.monotonic.return_value = 100.0
                self.index.service(db, self.token)
                self.assertIsNone(self.index.report(self.token, 24)["entries_per_second"])

                # The native producer can take arbitrarily many empty polls before
                # emitting a page. Drive real transactions at a fixed rate sample
                # time, with a separate real deadline for asynchronous I/O.
                clock.monotonic.return_value = 102.0
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    sweep = db.execute(
                        """SELECT n.seen IS NOT s.generation FROM sweeps s JOIN nodes n
                           ON n.scope=s.scope AND n.parent=s.path
                           WHERE s.scope=? AND s.path='.' AND n.path='0'""", (self.token,),
                    ).fetchone()
                    if sweep:
                        self.assertTrue(sweep[0], "deleted name must be stale in the real sweep")
                        break
                    self.index.service(db, self.token)
                    await asyncio.sleep(.002)
                else:
                    self.fail("reader did not enqueue the stale-row sweep")
                self.index.service(db, self.token)
                report = self.index.report(self.token, 24)
                self.assertEqual(report["stage"], "prune")
                self.assertIsNone(db.execute("SELECT 1 FROM nodes WHERE scope=? AND path='0'",
                                             (self.token,)).fetchone())
                self.assertEqual(report["processed"], 4_898_684 + 514)
                self.assertIsNotNone(report["entries_per_second"])
                self.assertAlmostEqual(report["entries_per_second"], 514 / 2)
                self.assertEqual((await self.read_tool())[1]["data"]["entries_per_second"],
                                 report["entries_per_second"])
                # No visit has committed since the sweep began. A stalled worker
                # must not keep advertising the last enumeration's speed.
                clock.monotonic.return_value += 20
                self.assertEqual(self.index.report(self.token, 24)["entries_per_second"], 0)
                self.index.command(self.token, "pause")
                self.index.apply_commands(db)
                self.assertIsNone(self.index.report(self.token, 24)["entries_per_second"])

    async def test_same_snapshot_survives_pause_and_revocation(self):
        (self.root / "work").mkdir()
        (self.root / "work" / "report.txt").write_bytes(b"12345")
        self.index.start()
        local = await self.until("ready")
        wire = (await self.read_tool())[1]
        self.assertEqual(wire["data"], local)
        self.assertEqual(wire["meta"]["completeness"], "complete")
        self.assertEqual(local["schema_version"], 2)
        self.assertEqual(local["file_count"], 1)
        measured = local["work"]
        self.assertEqual(measured["new_names"], 2)
        self.assertEqual((measured["pending_deep"], measured["pending_shallow"]), (0, 0))
        self.assertGreater(measured["enumerate_seconds"], 0)
        self.assertGreater(measured["apply_seconds"], 0)
        self.assertIsNone(measured["journal_advances"])  # This grant covers a directory, not a full volume.
        self.assertEqual(local["directory_count"], 1)
        self.assertEqual(local["categories"], [{"bytes": 5, "category": "Документы", "count": 1}])
        self.assertEqual(local["folders"], [{"path": "work", "bytes": 5}])
        self.index.command(self.token, "pause")
        paused = await self.until("paused")
        response = (await self.read_tool())[1]
        self.assertEqual(response["data"], paused)
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["updated"], local["updated"])
        self.assertEqual(response["meta"]["completeness"], "partial")
        self.scope.revoke(self.token)
        denied = await self.read_tool()
        self.assertTrue(denied.isError)
        self.assertEqual(denied.structuredContent["code"], "permission_denied")
        self.assertNotIn("report.txt", str(denied))

    async def test_http_catalogue_and_empty_index_shape(self):
        app = self.gateway.streamable_http_app()
        tool = "system_get_file_index"
        # Installed acceptance stages the published catalogue alongside this test.
        catalogue_path = Path(__file__).with_name("system-tools.json")
        if not catalogue_path.is_file():
            catalogue_path = Path(__file__).resolve().parents[1] / "docs/integration/system-tools.json"
        published = json.loads(catalogue_path.read_text(encoding="utf-8"))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
            headers={"accept": "application/json, text/event-stream"}
        ) as client:
            async def rpc(method, params):
                response = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                response.raise_for_status()
                return response.json()["result"]

            catalogue = (await rpc("tools/list", {}))["tools"]
            schema = next(item for item in catalogue if item["name"] == tool)
            self.assertEqual(schema, published["tools"][tool])
            request_tool = "system_request_file_index_analysis"
            request_schema = next(item for item in catalogue if item["name"] == request_tool)
            self.assertEqual(request_schema, published["tools"][request_tool])
            validate(published["examples"][request_tool], request_schema["inputSchema"])
            self.assertFalse(request_schema["annotations"]["readOnlyHint"])
            validate(published["examples"][tool], schema["inputSchema"])
            reply = (await rpc("tools/call", {"name": tool, "arguments": {"scope_id": self.token}}))["structuredContent"]
            validate(reply, schema["outputSchema"])
            self.assertEqual(reply["data"], self.index.report(self.token, 24))
            self.assertIsNone(reply["data"]["work"])
            self.assertIsNone(reply["data"]["file_count"])
            self.assertIsNone(reply["data"]["logical_bytes"])
            self.assertEqual(reply["meta"]["completeness"], "partial")
            (self.root / "only-local-file").write_bytes(b"known")
            self.index.start()
            await self.until("ready")
            measured = (await rpc("tools/call", {"name": tool, "arguments": {"scope_id": self.token}}))["structuredContent"]
            validate(measured, schema["outputSchema"])
            work = measured["data"]["work"]
            self.assertEqual(work, self.index.report(self.token, 24)["work"])
            self.assertEqual((work["pending_deep"], work["new_names"], work["unchanged_names"]), (0, 1, 0))
            self.assertNotIn("only-local-file", str(work))

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                     "requires standard POSIX permission semantics")
    async def test_cached_name_below_newly_unlistable_ancestor(self):
        # Traversal of a known path still succeeds; the denied ancestor's names
        # must disappear from the ranking before the next filesystem pass.
        hidden = self.root / "team"
        nested = hidden / "reports"
        nested.mkdir(parents=True)
        (nested / "quarterly.txt").write_bytes(b"12345")
        (self.root / "public.txt").write_bytes(b"1")
        self.index.start()
        await self.until("ready")
        hidden.chmod(0o111)
        self.addCleanup(hidden.chmod, 0o700)
        exposed = (await self.read_tool())[1]["data"]
        self.assertEqual(exposed["state"], "partial")
        self.assertGreater(exposed["withheld_paths"], 0)
        self.assertEqual([row["path"] for row in exposed["files"]], ["public.txt"])
        self.assertFalse(exposed["folders"])
        self.assertFalse(exposed["categories"])
        self.assertFalse(exposed["history"])
        self.assertFalse(exposed["growth"])
        for field in ("physical", "logical_bytes", "directory_count", "file_count", "latest", "processed", "work"):
            self.assertIsNone(exposed[field], field)
        self.assertNotIn("quarterly", json.dumps(exposed))

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                     "requires standard POSIX permission semantics")
    async def test_paused_unlistable_root_withholds_cached_sizes(self):
        (self.root / "old.txt").write_bytes(b"private")
        self.index.start()
        await self.until("ready")
        self.index.command(self.token, "pause")
        await self.until("paused")
        self.root.chmod(0o111)
        try:
            view = (await self.read_tool())[1]["data"]
            self.assertTrue(view["paused"])
            self.assertIsNone(view["logical_bytes"])
            self.assertIsNone(view["work"])
            self.assertIsNone(view["file_count"])
            self.assertFalse(view["files"])
        finally:
            self.root.chmod(0o700)

    async def test_vanished_historical_directory_withholds_aggregate_history(self):
        from marvin.system.index_visibility import redact_unreadable_paths

        (self.root / "public.txt").write_bytes(b"ok")
        self.index.start()
        from marvin.system import index_store
        await self.until("ready")
        current = index_store.report(self.index.path, self.token, 24)
        current.update(growth=[{"path": "removed", "bytes": 98765}],
                       history=[{"hour": 100, "used": 98765, "free": 12345}])
        filtered = redact_unreadable_paths(self.scope, self.token, current)
        self.assertEqual(filtered["state"], "ready")
        from marvin.system.index_status import snapshot
        self.assertEqual(snapshot(filtered)["logical_bytes"], 2)
        self.assertIsNone(filtered["latest"])
        self.assertFalse(filtered["history"])
        self.assertFalse(filtered["growth"])
        self.assertNotIn("98765", json.dumps(filtered))


    async def test_replacement_after_sql_read_withholds_old_file_and_folder_sizes(self):
        from marvin.system import index_store
        from marvin.system.index_visibility import redact_unreadable_paths

        candidate = self.root / "candidate.bin"
        folder = self.root / "reports"
        candidate.write_bytes(b"old")
        folder.mkdir()
        (folder / "record.txt").write_bytes(b"archived")
        self.index.start()
        await self.until("ready")
        previous = index_store.report(self.index.path, self.token, 24)
        # Preserve the old objects to prevent inode reuse, and put new objects
        # at exactly the authorized names between the SQL read and disclosure.
        candidate.rename(self.root / "previous.bin")
        candidate.write_bytes(b"x")
        folder.rename(self.root / "previous")
        folder.mkdir()
        filtered = redact_unreadable_paths(self.scope, self.token, previous)
        self.assertGreaterEqual(filtered["withheld_paths"], 3)
        self.assertFalse(filtered["files"])
        self.assertFalse(filtered["folders"])
        self.assertIsNone(filtered["logical_bytes"])
        self.assertEqual(filtered["state"], "partial")
        self.assertNotIn("_fid", json.dumps(filtered))

    @unittest.skipUnless(os.name == "nt", "requires Windows DACLs")
    async def test_ranking_reads_recheck_native_directory_access(self):
        import win32security as security
        from marvin.system.index_visibility import redact_unreadable_paths

        nested = self.root / "restricted"
        nested.mkdir()
        (nested / "report.txt").write_bytes(b"private metadata")
        (self.root / "public.txt").write_bytes(b"ok")
        self.index.start()
        from marvin.system import index_store
        await self.until("ready")
        previous = index_store.report(self.index.path, self.token, 24)
        flags = security.DACL_SECURITY_INFORMATION
        original = security.GetFileSecurity(str(nested), flags)
        try:
            security.SetNamedSecurityInfo(str(nested), security.SE_FILE_OBJECT,
                                          flags | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                          None, None, security.ACL(), None)
            redacted = redact_unreadable_paths(self.scope, self.token, previous)
            self.assertEqual(redacted["state"], "partial")
            self.assertGreater(redacted["withheld_paths"], 0)
            self.assertEqual([row["path"] for row in redacted["files"]], ["public.txt"])
            self.assertFalse(redacted["folders"])
            self.assertFalse(redacted["categories"])
            self.assertIsNone(redacted["logical_bytes"])
            self.assertIsNone(redacted["physical"])
        finally:
            security.SetNamedSecurityInfo(str(nested), security.SE_FILE_OBJECT, flags,
                                          None, None, original.GetSecurityDescriptorDacl(), None)


class IndexPanelTests(unittest.TestCase):
    def test_visual_state_and_actions_in_both_profiles(self):
        folder = os.environ.get("MARVIN_95_CAPTURE_DIR")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
        else:
            folder = self.enterContext(tempfile.TemporaryDirectory())
        child = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("index_status_capture.py")), folder],
                               env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                                                 "PYTHONUTF8": "1"},
                               capture_output=True, encoding="utf-8", timeout=45)
        self.assertEqual(child.returncode, 0, child.stderr)
        for warning in ("TypeError:", "ReferenceError:", "Cannot assign", "Binding loop"):
            self.assertNotIn(warning, child.stderr)

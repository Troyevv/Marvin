"""Cross-module regressions using real stores, grants and metadata policy.

The notification sources and RAM tree are controlled doubles. These tests do
not claim Windows watch, ordinary-token native scanning or disk-speed evidence.
"""

import asyncio
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pysqlite3

from marvin.core.catalog import CATALOG
from marvin.core.jobs import Jobs
from marvin.core.modules import Registry
from marvin.core.storage import Outbox, Store
from marvin.dot.events import Requests, Subscription
from marvin.dot.proactive import Correlation
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe
from marvin.system.analysis_events import FileAnalysisEvents
from marvin.system.file_analytics import KIND
from marvin.system.file_scope import FileScope
from marvin.system.file_service import Files
from marvin.system.module import SystemDiagnostics
from marvin.system import snapshot_visibility as visibility, volume_history
from snapshot_fixture import FakeSnapshot
import test_snapshot_visibility as watch_fixture


class FileAnalysisIntegrationSecurity(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.profile, self.root = base / "profile", base / "scope"
        self.profile.mkdir()
        self.root.mkdir()
        self.stores = {name: Store(self.profile, name) for name in ("core", "system", "dot")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.core, self.dot = self.stores["core"], self.stores["dot"]
        self.access = LocalAccess()
        for module in ("system", "dot"):
            self.access.module(module, True)
        self.access.configure({"system_file_metadata", "system_file_analysis", "system_inventory",
                               "jobs", "dot_proactive", "dot_read", "dot_events"})
        self.jobs = Jobs(self.stores, self.profile)
        window = Mock(durable_messages=True)
        window.process.is_alive.return_value = True
        self.probe = Probe(None, window, self.access, Outbox(self.core))
        self.module = SimpleNamespace(store=self.stores["system"], jobs=self.jobs,
                                      state="running", probe=self.probe,
                                      loop=asyncio.get_running_loop(), monitor=SimpleNamespace(wake=asyncio.Event()))
        self.files = self.module.files = Files(self.module)
        self.selection = self.files.scope.select(self.root)
        self.module.authorize_observation = lambda kind, subject: SystemDiagnostics.authorize_observation(
            self.module, kind, subject)
        requests = Requests(Service(self.dot, self.core), self.probe.check,
                            authority=self.access.grant_identity, generation=self.access.generation)
        self.addAsyncCleanup(requests.close)
        self.addAsyncCleanup(self.files.analysis.stop)
        self.addAsyncCleanup(self.jobs.stop)
        self.requests = requests
        self.engine = requests.proactive
        registry = SimpleNamespace(kinds=dict(CATALOG.events.kinds), modules={"system": self.module})
        self.engine.registry = registry
        self.engine.source_access = lambda owner, kind, subject: Registry.authorize_observation(
            registry, owner, kind, subject)
        self.engine.file_analysis = FileAnalysisEvents(self.engine, lambda: self.files.analysis)
        self.engine.sub = Subscription(
            id=self.engine.receiver_id("https://fixture.invalid/events"), url="https://fixture.invalid/events",
            key=b"k" * 32, epoch=self.access.generation("dot_proactive"), expires=time.time() + 3600,
            correlation_key=b"c" * 32, grant_id=self.access.grant_identity("dot_proactive"))
        self.engine.approved_url, self.engine.phase = self.engine.sub.url, "registered"
        self.engine.configure(dict(level="active", categories=["system"], quiet_start=0, quiet_end=0))
        # These are Core/Dot coordination tests with no real scanner. The
        # actual ordinary-token requirement has its separate Windows gate.
        self.enterContext(patch("marvin.system.file_analytics.require_ordinary_token"))

    async def test_dot_investigation_reads_reused_ordinary_snapshot_without_a_tree_in_events(self):
        from marvin.mcp.probe import create_server
        from marvin.system import file_tools
        from snapshot_fixture import FakeGuard

        class Ordinary(FakeSnapshot):
            historical = True

            def verify(self, node_id):
                self._check()

        (self.root / "example.bin").write_bytes(b"fixture")
        analysis = self.files.analysis
        analysis.guard_factory = FakeGuard
        analysis.native_factory = Mock(side_effect=Ordinary)
        gateway = create_server(self.probe, dot=self.engine.service, requests=self.requests)
        file_tools.register(gateway, self.files)
        manual = await analysis.submit(".", "manual", self.selection, local=True)
        claimed = self.core.run(self.jobs.claim)
        await self.jobs.run_provider(claimed[0], claimed[1], claimed[3])
        original = analysis.receipt(manual)["snapshot_id"]
        response = await gateway.call_tool("dot_request_file_analysis",
            dict(idempotency_key="investigation", scope_id=self.selection))
        self.assertIsInstance(response, tuple, str(response))
        identifier = response[1]["request_id"]
        self.assertEqual(response[1]["snapshot_id"], original)
        await self.engine.file_analysis.reconcile(identifier)
        envelope = self.dot.run(self.engine.claim, self.engine.sub)
        self.assertNotIn("example.bin", str(envelope))
        correlation = {key: envelope["data"][key] for key in Correlation.model_fields}
        evidence = await gateway.call_tool("dot_investigate_event", dict(correlation=correlation))
        self.assertIsInstance(evidence, tuple, str(evidence))
        facts = {fact["name"]: fact["value"] for fact in evidence[1]["facts"]}
        self.assertEqual((facts["request_id"], facts["state"]), (identifier, "completed"))
        reply = await gateway.call_tool("system_get_file_analysis",
            dict(request_id=facts["request_id"], view="files", name_contains="example"))
        self.assertIsInstance(reply, tuple, str(reply))
        self.assertEqual(reply[1]["data"]["items"][0]["logical_bytes"], 7)
        self.assertEqual(analysis.native_factory.call_count, 1)

    async def cancelled_request(self):
        value = await self.engine.file_analysis.request(".", "fixture", self.selection)
        self.assertEqual(value.state, "deferred")
        await asyncio.to_thread(self.jobs.cancel, value.request_id)
        receipt = self.files.analysis.completion_receipt(value.request_id)
        self.assertEqual(receipt["state"], "cancelled")
        return value, receipt

    def under_core_writer_lock(self, action):
        """Detect the Core -> Dot / Dot -> Core inversion without hanging CI.

        A concurrent Core message writer may already own this lock and next
        request Dot's notification budget. All scoped authorization paths must
        finish without it. Release the lock even on regression, then join.
        """
        done, result, errors = threading.Event(), [], []

        def run():
            try:
                result.append(action())
            except BaseException as exc:
                errors.append(exc)
            finally:
                done.set()

        with self.core.lock:
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            independent = done.wait(2)
        worker.join(3)
        self.assertFalse(worker.is_alive(), "scoped source authorization failed to finish")
        if errors:
            raise errors[0]
        self.assertTrue(independent, "Dot's scoped authorization waited for the Core writer lock")
        return result[0]

    async def test_completion_delivery_and_correlation_do_not_reverse_core_dot_lock_order(self):
        accepted, receipt = await self.cancelled_request()
        with self.subTest(path="terminal receipt commit"):
            await asyncio.to_thread(self.under_core_writer_lock,
                                    lambda: self.engine.file_analysis._complete(accepted.request_id, receipt))
        row = self.dot.run(lambda db: db.execute(
            "SELECT * FROM significant_events WHERE id=?", (accepted.completion_event_id,)).fetchone())
        self.assertEqual(row["state"], "waiting")
        with self.subTest(path="sender authorization"):
            await asyncio.to_thread(self.under_core_writer_lock, lambda: self.dot.run(
                lambda db: self.engine.authorize_row(row, self.engine.sub, time.time())))
        envelope = self.dot.run(self.engine.claim, self.engine.sub)
        correlation = Correlation(**{key: envelope["data"][key] for key in Correlation.model_fields})
        with self.subTest(path="correlated response"):
            await asyncio.to_thread(self.under_core_writer_lock,
                                    lambda: self.dot.run(self.engine.correlated, correlation))
        with self.subTest(path="investigation"):
            evidence = await asyncio.to_thread(self.under_core_writer_lock,
                                               lambda: self.engine.investigate(correlation))
            self.assertEqual({fact["name"]: fact["value"] for fact in evidence["facts"]}["state"], "cancelled")

    async def test_provider_projection_closes_nested_readers_and_preserves_source_ownership(self):
        accepted, _ = await self.cancelled_request()
        opened, real_reader = [], self.core.reader

        @contextmanager
        def tracked_reader():
            with real_reader() as db:
                opened.append(db)
                yield db

        with patch.object(self.core, "reader", tracked_reader):
            with self.core.reader() as outer:
                receipt = self.files.analysis.completion_receipt(accepted.request_id)
                self.assertEqual(receipt["state"], "cancelled")
                self.assertEqual(outer.execute("SELECT 1").fetchone()[0], 1)
                self.assertGreaterEqual(len(opened), 3)  # outer + two materialized owner projections
                with self.assertRaisesRegex(pysqlite3.OperationalError, "readonly"):
                    outer.execute("DELETE FROM jobs")
            projection = self.jobs.provider_request(KIND, accepted.request_id)
            self.assertEqual(projection["plan"][0]["selection"], self.selection)
            with self.assertRaisesRegex(ValueError, "source_unavailable"):
                self.jobs.provider_request("unrelated-provider", accepted.request_id)
        for db in opened:
            with self.assertRaises(pysqlite3.ProgrammingError):
                db.execute("SELECT 1")

    async def test_windows_guid_history_uses_the_same_key_from_os_sample_to_panel(self):
        canonical = "\\\\?\\Volume{abc12345-6789-abcd-ef01-23456789abcd}\\"
        self.files.scope.volumes[self.selection] = canonical.upper()
        # Case variation is produced by the Windows storage collector and the
        # file facade; neither is a different disk or an arbitrary child path.
        usage = SimpleNamespace(total=100, used=60, free=40)
        with patch("shutil.disk_usage", return_value=usage) as disk_usage:
            sample = self.files.volume_space(self.selection)
        disk_usage.assert_called_once_with(self.root)
        self.assertIsNotNone(sample)
        self.stores["system"].run(lambda db: volume_history.add(db, **sample))
        history = self.files.volume_history(self.selection)
        self.assertEqual(sample["volume_id"], canonical)
        self.assertEqual(history["items"], [sample])
        at = sample["observed_at"]
        self.stores["system"].run(lambda db: volume_history.add(
            db, canonical.lower(), observed_at=at, capacity=100, used=60, free=40))
        rows = self.stores["system"].run(lambda db: volume_history.samples(db, canonical.upper(), until=at))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["volume_id"], rows[0]["free"]), (canonical, 40))
        with self.assertRaisesRegex(ValueError, "invalid_volume_id"):
            self.stores["system"].run(lambda db: volume_history.add(
                db, canonical + "private", observed_at=at, capacity=100, used=61, free=39))


class SnapshotProfileBoundarySecurity(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "scope"
        self.root.mkdir()
        self.folder = self.root / "folder"
        self.folder.mkdir()
        (self.folder / "private.bin").write_bytes(b"x" * 101)
        (self.root / "visible.bin").write_bytes(b"y" * 7)
        self.scope = FileScope(base / "profile")
        self.token = self.scope.select(self.root)
        self.snapshot = FakeSnapshot(self.scope, self.token)
        self.addCleanup(self.snapshot.close)
        self.hidden = []

        def hide(relative):
            try:
                node, _ = self.snapshot.resolve(relative)
            except FileNotFoundError:
                return False
            self.hidden.append(relative)
            self.snapshot.hide(node)
            return True

        binding = visibility._Binding(self.root, self.root, "volume", (7, 100), (7, 100), (7, 10),
                                      (1, 2, 3), 1, frozenset(), b"scope SD", b"volume SD")
        self.enterContext(patch.object(visibility, "_capture_binding", return_value=binding))
        self.names = watch_fixture.Names()
        self.enterContext(patch.object(visibility, "_Signal", side_effect=[watch_fixture.Signal() for _ in range(3)]))
        self.enterContext(patch.object(visibility, "_Names", return_value=self.names))
        self.guard = visibility.SnapshotVisibility(self.scope, self.token, invalidate=hide)
        self.addCleanup(self.guard.close)

    def make_profile(self, folder):
        (folder / "core.sqlite").write_bytes(b"fixture, not a live SQLite database")
        (folder / "system.sqlite").write_bytes(b"fixture")

    def assert_parent_removed(self, notice):
        self.assertEqual(self.snapshot.summary()["logical_bytes"], 108)
        ticket = self.guard.begin()
        self.make_profile(self.folder)
        # The newly created marker is absent from the completed snapshot. A
        # name-only invalidation leaves 101 hidden bytes in the root aggregate.
        self.names.notices = [notice]
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["visibility"], "partial")
        self.assertEqual(self.hidden, ["folder"])
        self.assertEqual(self.snapshot.summary()["logical_bytes"], 7)
        self.assertEqual(self.snapshot.summary()["file_count"], 1)
        self.assertEqual([row["path"] for row in self.snapshot.query("files")["items"]], ["visible.bin"])
        self.assertTrue(self.guard.end(self.guard.begin()))

    def test_added_profile_marker_hides_all_previously_counted_children(self):
        self.assert_parent_removed((1, "folder\\system.sqlite"))

    def test_renamed_short_marker_name_still_invalidates_the_parent_policy(self):
        self.assert_parent_removed((5, "folder\\SYSTEM~1.SQL"))

    def test_modified_short_marker_name_still_invalidates_the_parent_policy(self):
        self.assert_parent_removed((3, "folder\\CORE~1.SQL"))

    def test_scope_itself_becoming_a_profile_revokes_all_publication(self):
        self.make_profile(self.root)
        self.names.notices = [(1, "system.sqlite")]
        self.assertEqual(self.guard.check()["visibility"], "unverified")
        self.assertIsNone(self.guard.begin())
        self.assertEqual(self.hidden, ["."])

    def test_ordinary_additions_and_unknown_denied_parents_preserve_accessible_totals(self):
        self.names.notices = [(1, "folder\\new.bin"), (5, "unknown\\CORE~1.SQL")]
        state = self.guard.check()
        self.assertEqual(state["visibility"], "verified")
        self.assertFalse(state["fresh"])
        self.assertEqual(self.hidden, [])
        self.assertEqual(self.snapshot.summary()["logical_bytes"], 108)

    def test_unresolved_parent_policy_failure_cannot_leave_old_aggregate_contributions(self):
        self.names.notices = [(1, "FOLDER~1\\SYSTEM~1.SQL")]
        # FileScope's normalized-handle boundary raises ValueError for aliases
        # and changed policy. The callback has only the saved long spelling.
        with patch.object(visibility, "_pin", side_effect=ValueError("permission_denied")):
            self.assertEqual(self.guard.check()["visibility"], "unverified")
        self.assertEqual(self.hidden, ["."])
        self.assertIsNone(self.guard.begin())

    def test_unknown_parent_access_denial_does_not_revoke_accessible_siblings(self):
        self.names.notices = [(1, "initially-denied\\unknown.bin")]
        with patch.object(visibility, "_pin", side_effect=PermissionError("fixture OS denial")):
            self.assertEqual(self.guard.check()["visibility"], "verified")
        self.assertEqual(self.hidden, [])
        self.assertEqual(self.snapshot.summary()["logical_bytes"], 108)


if __name__ == "__main__":
    unittest.main()

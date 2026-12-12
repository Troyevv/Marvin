"""Real Core queue, grants and snapshot ownership with a controlled native seam.

The shared double is deliberately not scanner correctness/performance evidence.
Windows ordinary-token tests cover the actual C++ traversal and visibility watch.
"""

import asyncio
from contextlib import ExitStack
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from marvin.core.jobs import Jobs
from marvin.core.storage import Store
from marvin.mcp.access import LocalAccess
from marvin.system.file_analytics import KIND
from marvin.system.file_service import Files
from marvin.system.native_file_snapshot import SnapshotChanged
from snapshot_fixture import FakeGuard, FakeSnapshot
from test_probe import WireHarness


class RunningSnapshot(FakeSnapshot):
    auto_complete = False


class SlowPauseSnapshot(RunningSnapshot):
    """PAUSE is requested immediately; active workers leave only at the gate."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pause_requested, self.pause_allowed = threading.Event(), threading.Event()

    def pause(self):
        self.pause_requested.set()

    def status(self):
        if self.state == "running" and self.pause_requested.is_set() and self.pause_allowed.is_set():
            self.state = "paused"
        return super().status()


class FileAnalyticsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = self.enterContext(ExitStack())
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.profile = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        (self.root / "alpha").mkdir()
        (self.root / "alpha" / "large-private.bin").write_bytes(b"a" * 101)
        (self.root / "alpha" / "small.bin").write_bytes(b"b" * 11)
        (self.root / "beta").mkdir()
        (self.root / "beta" / "other.bin").write_bytes(b"c" * 31)
        self.stores = {name: Store(self.profile, name) for name in ("core", "system")}
        for store in self.stores.values():
            self.addCleanup(store.close)
        self.access = LocalAccess()
        self.access.module("dot", True)
        self.access.configure({"system_file_metadata", "system_file_analysis", "jobs", "dot_proactive"})
        self.jobs = Jobs(self.stores, self.profile)
        self.window = Mock()
        self.module = SimpleNamespace(store=self.stores["system"], jobs=self.jobs, state="running",
                                      probe=SimpleNamespace(check=self.access.require, access=self.access, window=self.window),
                                      loop=asyncio.get_running_loop(), monitor=SimpleNamespace(wake=asyncio.Event()))
        self.files = self.module.files = Files(self.module)
        self.selection = self.files.scope.select(self.root)
        self.analysis = self.files.analysis
        self.native, self.next_types, self.active_at_open = [], [], []

        def native(*args, **kwargs):
            self.active_at_open.append(sum(item.status()["active_workers"] > 0 for item in self.native if not item.closed))
            item = (self.next_types.pop(0) if self.next_types else FakeSnapshot)(*args, **kwargs)
            self.native.append(item)
            return item

        self.analysis.native_factory, self.analysis.guard_factory = native, FakeGuard
        self.idle()
        self.enterContext(patch("marvin.system.scan_admission.psutil.virtual_memory",
                                return_value=SimpleNamespace(available=8 * 1024**3, total=16 * 1024**3)))
        self.addAsyncCleanup(self.shutdown)

    async def shutdown(self):
        await self.jobs.stop()
        await self.analysis.stop()

    def idle(self, reason=None, available=8 * 1024**3):
        self.analysis.activity.reason = reason
        self.analysis.activity.sampled = time.monotonic()
        self.analysis.activity.available = available
        self.analysis.changed.set()
        self.jobs.wake.set()

    async def wait(self, predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(.01)

    def job(self, identifier):
        return self.jobs.provider_request(KIND, identifier)

    async def run_one(self):
        claimed = await asyncio.to_thread(self.jobs.core.run, self.jobs.claim)
        self.assertIsNotNone(claimed)
        await self.jobs.run_provider(claimed[0], claimed[1], claimed[3])
        return claimed[0]

    async def complete(self, key="first", directory=".", **kwargs):
        identifier = await self.analysis.submit(directory, key, self.selection, **kwargs)
        self.assertEqual(await self.run_one(), identifier)
        self.assertEqual(self.job(identifier)["state"], "succeeded")
        return identifier

    def snapshot(self, identifier):
        return self.analysis.snapshots[self.analysis.requests[identifier]]

    async def test_manual_admission_bypasses_activity_and_mcp_requires_the_separate_grant(self):
        self.idle("fullscreen")
        self.access.set_grant("system_file_analysis", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await self.analysis.submit(".", "remote-denied", self.selection)
        local = await self.complete("local", local=True)
        self.assertEqual(self.native[-1].mode, "requested")
        self.assertEqual(self.analysis.report(local)["state"], "completed")
        self.access.set_grant("system_file_analysis", True)
        remote = await self.complete("remote", force=True)
        self.assertEqual(self.job(remote)["plan"][0]["admission"], "immediate")
        self.window.call.assert_not_called()

    async def test_dot_origin_is_forced_idle_and_revocation_stops_before_native_open(self):
        self.idle("user_active")
        identifier = await self.analysis.submit(".", "dot", self.selection, admission="immediate", origin="dot")
        plan = self.job(identifier)["plan"][0]
        self.assertEqual((plan["origin"], plan["admission"], plan["local"]), ("dot", "when_idle", False))
        self.assertIsNone(self.jobs.core.run(self.jobs.claim))
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            await self.analysis.submit(".", "forged-local", self.selection, origin="dot", local=True)
        self.access.set_grant("dot_proactive", False)
        self.idle()
        await self.run_one()
        self.assertEqual((self.job(identifier)["state"], self.job(identifier)["error"]), ("failed", "permission_denied"))
        self.assertEqual(self.native, [])

    async def test_deferred_and_running_scans_do_not_hold_the_diagnostic_lane(self):
        self.idle("system_load")
        self.next_types.append(RunningSnapshot)
        identifier = await self.analysis.submit(".", "background", self.selection, admission="when_idle")
        self.jobs.register_handler("fixture_diagnostic", AsyncMock(return_value={"measured": True}))
        first = self.jobs.submit_provider("fixture_diagnostic", "diagnostic-one", ["fixture"], lambda: None)
        await self.jobs.start()
        await self.wait(lambda: self.jobs.provider_request("fixture_diagnostic", first)["state"] == "succeeded")
        self.assertEqual(self.job(identifier)["state"], "queued")
        self.assertEqual(self.native, [])
        self.idle()
        await self.wait(lambda: bool(self.native))
        second = self.jobs.submit_provider("fixture_diagnostic", "diagnostic-two", ["fixture"], lambda: None)
        self.jobs.wake.set()
        await self.wait(lambda: self.jobs.provider_request("fixture_diagnostic", second)["state"] == "succeeded")
        self.assertEqual(self.job(identifier)["state"], "running")
        self.native[0].state = "completed"
        self.analysis.changed.set()
        await self.wait(lambda: self.job(identifier)["state"] == "succeeded")

    async def test_activity_return_releases_lane_only_after_native_workers_quiesce(self):
        self.next_types.append(SlowPauseSnapshot)
        background = await self.analysis.submit("alpha", "background", self.selection, admission="when_idle")
        await self.jobs.start()
        await self.wait(lambda: bool(self.native))
        old = self.native[0]
        self.idle("user_active")
        await self.wait(old.pause_requested.is_set)
        requested = await self.analysis.submit("beta", "manual", self.selection, local=True)
        await asyncio.sleep(.04)
        self.assertEqual(len(self.native), 1)
        self.assertEqual(self.job(background)["state"], "running")
        self.assertEqual(self.job(requested)["state"], "queued")
        self.assertGreater(old.status()["active_workers"], 0)
        old.pause_allowed.set()
        await self.wait(lambda: self.job(requested)["state"] == "succeeded")
        self.assertEqual(self.job(background)["state"], "queued")
        self.assertEqual(self.active_at_open, [0, 0])
        self.assertEqual(old.state, "paused")

    async def test_paused_parent_promotion_and_child_queries_reuse_one_native_session(self):
        self.next_types.append(RunningSnapshot)
        background = await self.analysis.submit(".", "background", self.selection, admission="when_idle")
        claimed = self.jobs.core.run(self.jobs.claim)
        running = asyncio.create_task(self.jobs.run_provider(claimed[0], claimed[1], claimed[3]))
        try:
            await self.wait(lambda: bool(self.native))
            self.idle("user_active")
            await asyncio.wait_for(running, 3)
        finally:
            if not running.done():
                running.cancel()
                await running
        self.assertEqual(self.native[0].state, "paused")
        child = await self.analysis.submit("alpha", "child", self.selection, local=True, force=True)
        self.assertEqual(self.analysis.requests[child], self.analysis.requests[background])
        self.assertEqual(self.native[0].state, "paused", "submit must not resume outside Core's single file lane")
        self.assertEqual(self.native[0].mode, "requested")
        self.native[0].state = "completed"
        await self.run_one()
        await self.run_one()
        self.assertEqual(len(self.native), 1)
        page = self.analysis.report(child)
        self.assertEqual(page["summary"]["logical_bytes"], 112)
        self.assertTrue(all(row["path"].startswith("alpha\\") for row in page["items"]))
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.analysis.report(child, directory="beta")

    async def test_related_request_reuses_historical_data_until_explicit_refresh(self):
        first = await self.complete()
        snapshot = self.snapshot(first)
        snapshot.guard.fresh = False
        related = await self.complete("related", directory="alpha")
        page = self.analysis.report(related)
        self.assertEqual(page["snapshot_id"], snapshot.identifier)
        self.assertFalse(page["fresh"])
        self.assertEqual(page["created_at"], snapshot.created)
        self.assertEqual(page["summary"]["logical_bytes"], 112)
        refreshed = await self.complete("rescan", directory="alpha", force=True)
        self.assertNotEqual(self.snapshot(refreshed).identifier, snapshot.identifier)
        self.assertEqual(len(self.native), 2)

    async def test_filtered_empty_page_still_checks_the_named_directory(self):
        first = await self.complete()
        snapshot = self.snapshot(first)
        def deny_directory(page):
            if any(row["path"] == "alpha" for row in page["items"]):
                page["items"] = []

        snapshot.guard.on_rows = deny_directory
        report = self.analysis.report(first, directory="alpha", name_contains="absent")
        self.assertIsNone(report["summary"])
        self.assertIsNone(report["total_matches"])
        self.assertEqual(report["state"], "unverified")

    async def test_idempotency_and_panel_reconnect_choose_new_pending_refresh(self):
        original = await self.complete()
        pending = await self.analysis.submit(".", "refresh", self.selection, force=True)
        same = await self.analysis.submit(".", "refresh", self.selection, force=True)
        self.assertEqual(pending, same)
        self.assertEqual(self.analysis.latest(self.selection), pending)
        self.assertIsNone(self.analysis.report(pending)["summary"])
        with self.assertRaisesRegex(ValueError, "conflict"):
            await self.analysis.submit("alpha", "refresh", self.selection, force=True)
        (self.root / "new.bin").write_bytes(b"new")
        await self.run_one()
        self.assertEqual(self.analysis.latest(self.selection), pending)
        self.assertEqual(self.analysis.report(pending)["summary"]["logical_bytes"], 146)
        self.assertEqual(self.analysis.report(original)["summary"]["logical_bytes"], 143)

    async def test_completion_failure_is_isolated_and_restart_never_reopens_saved_snapshot(self):
        self.analysis.completed_callback = AsyncMock(side_effect=OSError("synthetic receiver failure"))
        with self.assertLogs("marvin.system.file_analytics", level="WARNING"):
            identifier = await self.complete()
        self.assertEqual(self.analysis.completion_receipt(identifier)["state"], "completed")
        await self.analysis.stop()
        self.assertTrue(self.native[0].closed)
        self.analysis.start()
        self.access.session_id = uuid4().hex
        self.assertEqual(self.analysis.completion_receipt(identifier), dict(request_id=identifier, snapshot_id=None,
                                                                          state="expired", completed_at=None))
        with self.assertRaisesRegex(ValueError, "snapshot_expired"):
            self.analysis.report(identifier)
        self.files.scope.revoke(self.selection)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.analysis.completion_receipt(identifier)

    async def test_native_completion_time_is_published_before_core_callback_and_never_retimed(self):
        class FrozenElapsedSnapshot(RunningSnapshot):
            def status(self):
                value = super().status()
                if self.state == "completed":
                    value.update(elapsed_ns=2_000_000_000, traversal_ns=2_000_000_000)
                return value

        for first_reader in ("report", "completion_receipt"):
            with self.subTest(first_reader=first_reader):
                self.next_types.append(FrozenElapsedSnapshot)
                identifier = await self.analysis.submit(".", first_reader, self.selection, force=True)
                waiting, resume, callback_entered, callback_release = (asyncio.Event() for _ in range(4))
                callbacks = []

                async def hold_provider():
                    waiting.set()
                    await resume.wait()

                async def hold_callback(request, receipt):
                    callbacks.append((request, receipt))
                    callback_entered.set()
                    await callback_release.wait()

                self.analysis.completed_callback = hold_callback
                clock = [time.time() + 500]  # Native open is later than the queued request.
                with patch("marvin.system.file_analytics.time", SimpleNamespace(
                    time=lambda: clock[0], monotonic=time.monotonic
                )), patch.object(self.analysis.changed, "wait", hold_provider):
                    running = asyncio.create_task(self.run_one())
                    try:
                        await asyncio.wait_for(waiting.wait(), 3)
                        snapshot = self.snapshot(identifier)
                        self.assertEqual(snapshot.created, clock[0])
                        self.assertIsNone(self.analysis.report(identifier)["completed_at"])
                        self.assertIsNone(self.analysis.completion_receipt(identifier))
                        snapshot.native.state = "completed"
                        expected = snapshot.created + 2
                        clock[0] += 3600  # A late first read is not the source completion time.
                        first = getattr(self.analysis, first_reader)(identifier)
                        self.assertEqual((first["state"], first["completed_at"]), ("completed", expected))
                        self.assertEqual(self.job(identifier)["state"], "running")
                        for advance in (60, 3600):
                            clock[0] += advance
                            self.assertEqual(self.files.find(identifier)["completed_at"], expected)
                            self.assertEqual(self.analysis.completion_receipt(identifier)["completed_at"], expected)
                        resume.set()
                        await asyncio.wait_for(callback_entered.wait(), 3)
                        self.assertEqual(self.job(identifier)["state"], "running")
                        self.assertEqual(callbacks[0][0], identifier)
                        self.assertEqual(callbacks[0][1]["completed_at"], expected)
                        clock[0] += 3600
                        self.assertEqual(self.analysis.report(identifier)["completed_at"], expected)
                        callback_release.set()
                        await asyncio.wait_for(running, 3)
                        self.assertEqual(self.job(identifier)["state"], "succeeded")
                        self.assertEqual(self.analysis.completion_receipt(identifier)["completed_at"], expected)
                    finally:
                        resume.set()
                        callback_release.set()
                        await asyncio.wait_for(running, 3)

    async def test_cancel_during_native_open_joins_and_closes_the_unpublished_session(self):
        entered, release = threading.Event(), threading.Event()
        original = self.analysis.native_factory

        def blocked_open(*args, **kwargs):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("native-open fixture timed out")
            return original(*args, **kwargs)

        self.analysis.native_factory = blocked_open
        identifier = await self.analysis.submit(".", "opening", self.selection)
        task = asyncio.create_task(self.analysis.execute(identifier, self.job(identifier)["plan"], AsyncMock()))
        try:
            await self.wait(entered.is_set)
            task.cancel()
            await asyncio.sleep(0)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 3)
            self.assertEqual(len(self.native), 1)
            self.assertEqual(self.native[0].close_count, 1)
            self.assertEqual(self.analysis.snapshots, {})
            self.assertNotIn(identifier, self.analysis.pending)
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_public_cancel_records_intent_while_native_open_is_blocked(self):
        entered, release = threading.Event(), threading.Event()
        original = self.analysis.native_factory
        original_open, opening = self.analysis._open, {}

        def capture_open(identifier, request, abandoned=None):
            opening["abandoned"] = abandoned
            return original_open(identifier, request, abandoned)

        def blocked_open(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("native-open fixture timed out")
            return original(*args, **kwargs)

        self.analysis.native_factory = blocked_open
        self.analysis._open = capture_open
        identifier = await self.analysis.submit(".", "public-cancel-opening", self.selection)
        await self.jobs.start()
        cancel = None
        try:
            await self.wait(entered.is_set)
            cancel = asyncio.create_task(self.analysis.cancel(identifier))
            await self.wait(lambda: self.jobs.core.run(lambda db: db.execute(
                "SELECT cancel_requested FROM jobs WHERE id=?", (identifier,)).fetchone()[0]))
            # The public coroutine yielded and Core recorded cancellation even
            # though the native factory still holds the snapshot lock.
            self.assertFalse(release.is_set())
            await self.wait(lambda: opening["abandoned"].is_set())
            release.set()
            await asyncio.wait_for(cancel, 3)
            await self.wait(lambda: self.job(identifier)["state"] == "cancelled")
            self.assertEqual(self.native[0].close_count, 1)
            self.assertEqual(self.analysis.snapshots, {})
        finally:
            release.set()
            if cancel is not None:
                await asyncio.gather(cancel, return_exceptions=True)

    async def test_volume_security_signal_during_scan_keeps_one_store_and_separates_readers(self):
        from marvin.system import snapshot_visibility as visibility
        from marvin.system.panel import analysis_view

        signal = Mock()
        signal.poll.return_value = False
        quiet = Mock()
        quiet.poll.return_value = False
        names = Mock()
        names.poll.return_value, names.pending.return_value = [], False
        binding = SimpleNamespace(root=self.root, grant_root=self.root, volume="volume",
                                  root_identity=(7, 42), policy=frozenset())
        def metadata(path, directory):
            info = path.stat()
            return (7, info.st_ino), info.st_size, path.is_dir()
        self.enterContext(patch.object(visibility, "_capture_binding", return_value=binding))
        self.enterContext(patch.object(visibility, "_Signal", side_effect=[signal, quiet, quiet]))
        self.enterContext(patch.object(visibility, "_Names", return_value=names))
        self.enterContext(patch.object(visibility, "_current_metadata", side_effect=metadata))
        self.analysis.guard_factory = visibility.SnapshotVisibility
        self.next_types.append(RunningSnapshot)
        identifier = await self.analysis.submit(".", "panel", self.selection, local=True)
        await self.jobs.start()
        await self.wait(lambda: identifier in self.analysis.requests)
        snapshot = self.snapshot(identifier)
        cmd = SimpleNamespace(scope_id=self.selection, request_id=identifier, action="read",
                              directory=".", view="directories", revision=0, offset=0,
                              query="", candidates=False)
        before = self.analysis.report(identifier)
        self.assertEqual(before["summary"]["logical_bytes"], 143)
        signal.poll.return_value = True
        snapshot.native.state = "completed"
        self.analysis.changed.set()
        await self.wait(lambda: self.job(identifier)["state"] in ("failed", "succeeded"))
        self.assertEqual(self.job(identifier)["state"], "succeeded")
        panel = await analysis_view(self.module, cmd)
        self.assertEqual((panel["state"], panel["visibility"], panel["reason"]),
                         ("completed", "partial", "security_changed"))
        self.assertFalse(panel["fresh"])
        self.assertEqual(panel["summary"]["logical_bytes"], 143)
        self.assertEqual([r["logical_bytes"] for r in panel["items"]], [112, 31])
        for kind in ("directories", "children", "files"):
            public = self.analysis.report(identifier, kind=kind, limit=1)
            self.assertEqual(public["snapshot_id"], panel["snapshot_id"])
            self.assertEqual(public["reason"], "security_changed")
            for key in ("summary", "coverage", "progress", "total_matches"):
                self.assertIsNone(public[key])
            if kind != "files":
                self.assertEqual(public["items"], [])
                self.assertIsNone(public["next_offset"])
        self.assertEqual(public["items"][0]["logical_bytes"], 101)
        self.assertEqual(public["next_offset"], 1)
        second = self.files.find(identifier, offset=1, revision=public["revision"], limit=2)
        self.assertEqual([row["logical_bytes"] for row in second["items"]], [31, 11])
        self.assertIsNone(second["next_offset"])
        self.assertIsNone(second["total_matches"])
        # A denied lookahead must not disclose a second match or retain its bytes.
        def deny_small(path, directory):
            if path.name == "small.bin":
                raise PermissionError("test denial")
            return metadata(path, directory)
        with patch.object(visibility, "_current_metadata", side_effect=deny_small):
            safe = self.analysis.report(identifier, directory="alpha", kind="files", limit=1)
        self.assertEqual([r["logical_bytes"] for r in safe["items"]], [101])
        self.assertIsNone(safe["next_offset"])
        self.assertIsNone(safe["total_matches"])
        self.assertEqual((await analysis_view(self.module, cmd))["summary"]["logical_bytes"], 132)
        self.assertEqual(len(self.native), 1)
        self.assertFalse(snapshot.native.closed)
        self.access.set_grant("system_file_metadata", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.analysis.report(identifier, kind="files")

    async def test_security_signal_during_publication_cannot_leak_directory_totals(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        def change(_):
            snapshot.guard.on_rows = None
            snapshot.guard.visibility, snapshot.guard.reason = "partial", "security_changed"
            snapshot.guard.fresh = False
            snapshot.guard.generation += 1
        snapshot.guard.on_rows = change
        page = self.analysis.report(identifier, kind="directories", name_contains="alpha")
        self.assertFalse(page["items"])
        self.assertIsNone(page["total_matches"])
        self.assertIsNone(page["summary"])
        self.assertFalse(snapshot.native.closed)

    async def test_guard_failure_is_logged_before_cancel_and_never_replaced_by_cleanup(self):
        class LostGuard(FakeGuard):
            def check(self):
                if self.generation:
                    self.visibility, self.reason = "unverified", "evidence_unavailable"
                    self.failure = dict(cause="watch_gap", winerror=1022)
                self.generation += 1
                return super().check()

        self.analysis.guard_factory = LostGuard
        identifier = await self.analysis.submit("alpha", "secret-key", self.selection, local=True)
        with self.assertLogs("marvin.system", level="INFO") as captured:
            class FailingCancel(FakeSnapshot):
                def cancel(inner):
                    inner.before = list(captured.output)
                    raise OSError("secret-cleanup")
            self.next_types.append(FailingCancel)
            await self.run_one()
        log = str(self.native[0].before)
        for marker in (identifier, "snapshot_id", "watch_gap", "1022", "evidence_unavailable", "revision", "panel"):
            self.assertIn(marker, log)
        self.assertEqual(str(captured.output).count("watch_gap"), 1)
        for secret in ("alpha", "secret", self.selection, str(self.root)):
            self.assertNotIn(secret, str(captured.output))
        self.assertTrue(self.native[0].closed)
        self.assertIsNone(self.analysis.latest(self.selection, "alpha"))
        for result in (self.analysis.report(identifier), self.analysis.receipt(identifier)):
            self.assertEqual((result["state"], result["reason"]), ("failed", "snapshot_visibility_unavailable"))
            self.assertFalse(result.get("items") or result.get("summary"))

    async def test_failed_native_never_publishes_even_before_core_commit(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        snapshot.native.state = "failed"
        with patch.object(snapshot.native, "view", side_effect=AssertionError("failed page")):
            report = self.analysis.report(identifier)
        self.assertEqual((report["state"], report["reason"]), ("failed", "source_unavailable"))
        self.assertFalse(report["summary"] or report["items"])

    async def test_worker_error_is_local_and_precedes_cancel(self):
        class BrokenRoot(FakeSnapshot):
            def status(self):
                return super().status() | dict(state="failed", error=5, active_workers=0)

            def summary(self):
                return {"error": 5}

        self.next_types.append(BrokenRoot)
        identifier = await self.analysis.submit(".", "broken-root", self.selection)
        with self.assertLogs("marvin.system", level="INFO") as captured:
            await self.run_one()
        log = captured.output[0]
        for marker in ('"error":5', '"target":"root"', '"phase":"enumerate"', identifier):
            self.assertIn(marker, log)
        result = self.analysis.report(identifier)
        self.assertEqual((result["state"], result["reason"]), ("failed", "source_unavailable"))
        self.assertNotIn("error", result)
        self.assertIsNone(result["summary"])

    async def test_pending_names_delay_completion_without_failing_or_reopening(self):
        self.next_types.append(RunningSnapshot)
        identifier = await self.analysis.submit(".", "backlog", self.selection)
        await self.jobs.start()
        await self.wait(lambda: identifier in self.analysis.requests)
        snapshot = self.snapshot(identifier)
        snapshot.guard.visibility, snapshot.guard.reason = "unverified", "namespace_pending"
        snapshot.native.state = "completed"
        self.analysis.changed.set()
        await self.wait(lambda: snapshot.completed is not None)
        self.assertEqual(self.job(identifier)["state"], "running")
        self.assertIsNone(self.analysis.report(identifier)["summary"])
        snapshot.guard.visibility, snapshot.guard.reason = "verified", None
        self.analysis.changed.set()
        await self.wait(lambda: self.job(identifier)["state"] == "succeeded")
        self.assertTrue(self.analysis.report(identifier)["items"])
        self.assertEqual(len(self.native), 1)

    async def test_failed_key_never_attaches_to_a_new_snapshot(self):
        with patch.object(self.analysis, "native_factory", side_effect=OSError("private")):
            failed = await self.analysis.submit(".", "failed", self.selection)
            await self.run_one()
        await self.complete("fresh")
        self.assertEqual(await self.analysis.submit(".", "failed", self.selection), failed)
        self.assertEqual(self.analysis.report(failed)["state"], "failed")
        self.assertIsNone(self.analysis.report(failed)["summary"])
        self.assertNotIn(failed, self.analysis.pending)

    async def test_post_completion_loss_drops_data_but_temporary_backlog_recovers(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        snapshot.guard.visibility, snapshot.guard.reason = "unverified", "namespace_pending"
        pending = self.analysis.report(identifier)
        self.assertEqual((pending["state"], pending["reason"]), ("unverified", "namespace_pending"))
        self.assertIsNone(pending["summary"])
        snapshot.guard.visibility, snapshot.guard.reason = "verified", None
        self.assertTrue(self.analysis.report(identifier)["items"])
        snapshot.guard.visibility, snapshot.guard.reason = "unverified", "binding_changed"
        with self.assertLogs("marvin.system", level="INFO") as captured:
            blocked = self.analysis.report(identifier)
        self.assertIn("binding_changed", str(captured.output))
        self.assertEqual(blocked["state"], "unverified")
        self.assertFalse(blocked["items"] or blocked["summary"] or blocked["progress"])
        self.assertTrue(snapshot.native.closed)
        self.assertEqual(self.analysis.receipt(identifier)["state"], "expired")

    async def test_cancel_or_resource_stop_does_not_publish_a_moving_store(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        snapshot.stop_reason, snapshot.native.state = "memory_pressure", "running"
        result = self.analysis.report(identifier)
        self.assertEqual(result["state"], "running")
        self.assertFalse(result["items"] or result["summary"])
        snapshot.native.cancel()
        report = self.analysis.report(identifier)
        self.assertEqual(report["state"], "resource_limit")
        self.assertTrue(report["summary"]["partial"])
        self.assertEqual(report["reason"], "memory_pressure")

    async def test_revoked_immediate_before_and_during_work_does_not_revoke_metadata(self):
        original = await self.complete()
        queued = await self.analysis.submit(".", "queued", self.selection, force=True)
        self.access.set_grant("system_file_analysis", False)
        await self.run_one()
        self.assertEqual(self.job(queued)["error"], "permission_denied")
        self.assertEqual(len(self.native), 1)
        self.assertTrue(self.analysis.report(original)["items"])
        self.access.set_grant("system_file_analysis", True)
        self.next_types.append(RunningSnapshot)
        running = await self.analysis.submit(".", "during", self.selection, force=True)
        await self.jobs.start()
        await self.wait(lambda: running in self.analysis.requests)
        self.access.set_grant("system_file_analysis", False)
        self.analysis.changed.set()
        await self.wait(lambda: self.job(running)["state"] == "failed")
        self.assertTrue(self.native[-1].closed)
        self.assertEqual(self.analysis.report(running)["reason"], "permission_denied")
        self.assertTrue(self.analysis.report(original)["items"])

    async def test_guard_loss_during_a_pinned_read_rejects_late_page_before_close(self):
        self.next_types.append(RunningSnapshot)
        identifier = await self.analysis.submit(".", "pinned", self.selection)
        await self.jobs.start()
        await self.wait(lambda: identifier in self.analysis.requests)
        snapshot = self.snapshot(identifier)
        entered, resume = threading.Event(), threading.Event()

        def hold(_):
            entered.set()
            self.assertTrue(resume.wait(4))

        snapshot.guard.on_rows = hold
        read = asyncio.create_task(asyncio.to_thread(self.analysis.report, identifier))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            snapshot.guard.visibility, snapshot.guard.reason = "unverified", "binding_changed"
            self.analysis.changed.set()
            await self.wait(lambda: self.job(identifier)["state"] == "failed")
            self.assertFalse(snapshot.native.closed)
        finally:
            resume.set()
        with self.assertRaisesRegex(ValueError, "snapshot_expired"):
            await read
        self.assertEqual(snapshot.native.close_count, 1)
        self.assertEqual(self.analysis.report(identifier)["reason"], "snapshot_visibility_unavailable")

    async def test_failed_native_promotion_never_publishes_a_closed_snapshot(self):
        class RevokedOnPromotion(FakeSnapshot):
            def set_requested(self, requested):
                raise ValueError("permission_denied")

        self.next_types.append(RevokedOnPromotion)
        identifier = await self.analysis.submit(".", "promotion-revoked", self.selection)
        await self.run_one()
        self.assertEqual(self.job(identifier)["error"], "permission_denied")
        self.assertEqual(self.analysis.snapshots, {})
        self.assertNotIn(identifier, self.analysis.requests)
        self.assertEqual(self.native[0].close_count, 1)

    async def test_acl_change_during_publication_retries_all_aggregates_and_hides_the_branch(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        node, _ = snapshot.native.resolve("alpha")

        def hide(_):
            snapshot.guard.on_rows = None
            snapshot.native.hide(node)
            snapshot.guard.generation += 1
            snapshot.guard.visibility, snapshot.guard.reason = "partial", "access_changed"

        snapshot.guard.on_rows = hide
        result = self.analysis.report(identifier, kind="files")
        self.assertEqual(result["visibility"], "partial")
        self.assertEqual(result["summary"]["logical_bytes"], 31)
        self.assertEqual(result["progress"]["files"], 1)
        self.assertEqual([row["path"] for row in result["items"]], ["beta\\other.bin"])
        self.assertEqual(result["total_matches"], 1)

    async def test_unverified_or_missing_directory_never_publishes_counts_as_zero_or_stale_data(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        missing = self.analysis.report(identifier, directory="missing")
        self.assertEqual(missing["items"], [])
        for field in ("summary", "progress", "coverage", "total_matches"):
            self.assertIsNone(missing[field], field)

        def invalidate(_):
            snapshot.guard.generation += 1
            snapshot.guard.visibility, snapshot.guard.reason = "unverified", "security_watch_failed"

        snapshot.guard.on_rows = invalidate
        blocked = self.analysis.report(identifier)
        self.assertEqual(blocked["items"], [])
        self.assertEqual(blocked["visibility"], "unverified")
        for field in ("summary", "progress", "coverage", "total_matches"):
            self.assertIsNone(blocked[field], field)

    async def test_resolve_uses_errno_only_when_winerror_is_unset(self):
        callbacks = []

        def guard(*args, **kwargs):
            callbacks.append(kwargs["invalidate"])
            return FakeGuard(*args, **kwargs)

        self.analysis.guard_factory = guard
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        for code, native_code, missing in ((2, None, True), (2, 2, True),
                                           (13, None, False), (2, 5, False), (2, 3, False)):
            with self.subTest(errno=code, winerror=native_code):
                error = OSError(code, "resolve_fixture")
                # Also reproduces the Windows OSError shape on Linux.
                error.winerror = native_code
                with patch.object(snapshot.native, "resolve", side_effect=error):
                    if missing:
                        result = self.analysis.report(identifier, directory="missing")
                        self.assertEqual(result["reason"], "directory_not_observed")
                        self.assertEqual(result["items"], [])
                        for field in ("summary", "progress", "coverage", "total_matches"):
                            self.assertIsNone(result[field], field)
                        self.assertFalse(callbacks[0]("missing"))
                    else:
                        with self.assertRaises(OSError) as raised:
                            self.analysis.report(identifier, directory="missing")
                        self.assertIs(raised.exception, error)
                        with self.assertRaises(OSError) as raised:
                            callbacks[0]("missing")
                        self.assertIs(raised.exception, error)

    async def test_revocation_at_final_row_check_never_returns_a_snapshot(self):
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        snapshot.guard.on_rows = lambda _: self.access.set_grant("system_file_metadata", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.analysis.report(identifier)
        self.assertEqual(snapshot.pins, 0)
        self.analysis.expire()
        self.assertTrue(snapshot.native.closed)
        self.access.set_grant("system_file_metadata", True)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.analysis.report(identifier)

    async def test_drilldown_uses_bounded_revision_pages_without_rescanning(self):
        for index in range(40):
            (self.root / "beta" / f"item-{index:03}.bin").write_bytes(b"d" * (index + 1))
        identifier = await self.complete()
        first = self.analysis.report(identifier, directory="beta", kind="files", limit=7)
        second = self.analysis.report(identifier, directory="beta", kind="files", limit=7,
                                      revision=first["revision"], offset=first["next_offset"])
        self.assertEqual((len(first["items"]), len(second["items"]), first["total_matches"]), (7, 7, 41))
        self.assertFalse({item["node_id"] for item in first["items"]} & {item["node_id"] for item in second["items"]})
        self.assertEqual(len(self.native), 1)
        self.assertEqual([(call[0], call[4]) for call in self.native[0].query_calls],
                         [("files", 7), ("node", 1), ("files", 7), ("node", 1)])
        with self.assertRaisesRegex(ValueError, "snapshot_revision_required"):
            self.analysis.report(identifier, directory="beta", offset=7, limit=7)
        self.native[0].revision += 1
        with self.assertRaises(SnapshotChanged):
            self.analysis.report(identifier, directory="beta", revision=first["revision"], offset=7, limit=7)

    async def test_pinned_snapshots_survive_eviction_and_release_frees_native_once(self):
        first = await self.complete("first")
        second = await self.complete("second", force=True)
        old, recent = self.snapshot(first), self.snapshot(second)
        with self.analysis.pin(first):
            with self.assertRaisesRegex(ValueError, "analysis_busy"):
                self.analysis.release(first)
            third = await self.complete("third", force=True)
            self.assertFalse(old.native.closed)
            self.assertTrue(recent.native.closed)
            self.assertLessEqual(len(self.analysis.snapshots), self.analysis.RETAINED)
            self.assertEqual(self.snapshot(third).native.limit, self.analysis.TARGET_BYTES - old.native.status()["memory_bytes"])
            with self.analysis.pin(third):
                blocked = await self.analysis.submit(".", "all-pinned", self.selection, force=True)
                await self.run_one()
                self.assertEqual((self.job(blocked)["state"], self.job(blocked)["error"]), ("failed", "resource_limit"))
                self.assertFalse(old.native.closed)
                self.assertFalse(self.snapshot(third).native.closed)
        self.analysis.release(first)
        self.analysis.release(first)
        self.assertEqual(old.native.close_count, 1)
        self.assertEqual(self.analysis.report(first)["state"], "expired")
        self.assertEqual(self.analysis.completion_receipt(first)["state"], "expired")

    async def test_low_memory_terminates_with_resource_limit_instead_of_a_closed_handle_failure(self):
        self.next_types.append(RunningSnapshot)
        identifier = await self.analysis.submit(".", "pressure", self.selection)
        await self.jobs.start()
        await self.wait(lambda: bool(self.native))
        self.idle(available=64 * 1024**2)
        with patch.object(self.analysis.activity, "sample", return_value="memory_pressure"):
            await asyncio.to_thread(self.analysis.observe_load, {})
        await self.wait(lambda: self.job(identifier)["state"] not in {"queued", "running"})
        row = self.job(identifier)
        self.assertEqual(row["state"], "succeeded", row)
        self.assertEqual(row["result"]["state"], "resource_limit")
        self.assertNotEqual(row["error"], "source_unavailable")
        self.assertEqual(self.analysis.completion_receipt(identifier)["state"], "resource_limit")

    async def test_scan_and_query_write_no_persistent_tree_or_native_records(self):
        statements = []
        self.stores["system"].db.set_trace_callback(statements.append)
        identifier = await self.complete()
        self.analysis.report(identifier, kind="files", limit=2)
        self.assertFalse(any(statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for statement in statements))
        tables = self.stores["system"].run(lambda db: {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")})
        self.assertFalse(tables & {"file_entries", "file_scans", "file_scan_progress", "nodes", "folders", "pending"})
        self.assertFalse((self.profile / "file-index.sqlite").exists())
        serialized = self.jobs.core.run(lambda db: db.execute("SELECT params||coalesce(result,'') FROM jobs WHERE id=?", (identifier,)).fetchone()[0])
        self.assertNotIn("large-private.bin", serialized)
        self.assertNotIn("file_id", serialized)


class AnalysisWireTest(WireHarness):
    file_provider = True
    runtime_jobs = True

    async def test_immediate_and_legacy_grants_over_http(self):
        files = self.registry.modules["system"].files
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / "private.GGUF").write_bytes(b"data")
        scope = files.scope.select(root)
        analysis = files.analysis
        analysis.guard_factory = FakeGuard
        analysis.native_factory = Mock(side_effect=FakeSnapshot)
        grants = {"system_file_metadata", "system_file_analysis", "jobs"}
        args = dict(scope_id=scope, idempotency_key="wire-analysis")
        request = "system_request_file_analysis"
        async with self.connect() as session:
            for missing in sorted(grants):
                self.access.configure(grants - {missing})
                for name in (request, "system_scan_disk", "system_request_file_index_analysis"):
                    reply = await session.call_tool(name, {"scope_id": scope} if "index" in name else args)
                    failure = reply.structuredContent
                    self.assertEqual(failure["code"], "permission_denied", reply)
                    self.assertIn(missing, failure["message"])
                    self.assertIn("Настройки", failure["message"])
                    self.assertNotIn(scope, str(failure))
            self.assertFalse(self.jobs.core.run(lambda db: db.execute(
                "SELECT 1 FROM jobs WHERE kind='system_file_analysis'").fetchone()))
            analysis.native_factory.assert_not_called()
            self.access.configure(grants)
            created = (await session.call_tool(request, args)).structuredContent["data"]
            identifier = created["request_id"]
            repeated = (await session.call_tool(request, args)).structuredContent["data"]
            self.assertEqual(identifier, repeated["request_id"])
            await self.wait_terminal(identifier)
            self.access.set_grant("system_file_analysis", False)
            page = (await session.call_tool("system_get_file_analysis", dict(
                request_id=identifier, scope_id=scope, view="files", name_contains=".gguf"))).structuredContent["data"]
            self.assertEqual(page["state"], "completed")
            self.assertEqual([row["path"] for row in page["items"]], ["private.GGUF"])
            self.assertEqual(analysis.native_factory.call_count, 1)
            self.assertFalse(self.access.live["system_file_read"].value)
            self.assertFalse(self.access.live["system_file_changes"].value)

            guard = analysis.snapshots[page["snapshot_id"]].guard
            guard.visibility, guard.reason, guard.fresh = "partial", "security_changed", False
            guard.generation += 1
            for tool, params in (
                ("system_get_file_analysis", dict(request_id=identifier, scope_id=scope, view="directories")),
                ("system_get_file_index", dict(scope_id=scope)),
                ("system_get_file_analysis", dict(request_id=identifier, scope_id=scope, view="files", name_contains=".gguf")),
                ("system_find_files", dict(scan_id=identifier, scope_id=scope, name_contains=".gguf")),
            ):
                answer = (await session.call_tool(tool, params)).structuredContent
                self.assertEqual(answer["meta"]["completeness"], "partial")
                data = answer["data"]
                self.assertEqual(data["schema_version"], 3)
                self.assertEqual(data["reason"], "security_changed")
                self.assertEqual([r["path"] for r in data["items"]], ["private.GGUF"] if "name_contains" in params else [])
                for field in ("summary", "total_matches", "coverage", "progress"):
                    self.assertIsNone(data.get(field))
            analysis.native_factory.assert_called_once()

            # A later revocation must block Gateway's reply and the queued work.
            self.access.set_grant("system_file_analysis", True)
            original = analysis.receipt
            submitted = []

            def revoke_after_admission(job, selection):
                result = original(job, selection)
                submitted.append(job)
                self.access.set_grant("system_file_analysis", False)
                return result

            with patch.dict(self.jobs.admission_checks, {KIND: lambda *_: False}), \
                    patch.object(analysis, "receipt", revoke_after_admission):
                denied = await session.call_tool(request, dict(args, refresh=True, idempotency_key="race"))
            self.assertEqual(denied.structuredContent["code"], "permission_denied")
            self.assertIn("отозвано", denied.structuredContent["message"])
            self.assertNotIn(submitted[0], str(denied.structuredContent))
            self.jobs.wake.set()
            await self.wait_terminal(submitted[0])
            self.assertEqual(self.jobs.get(submitted[0])["error"], "permission_denied")
            analysis.native_factory.assert_called_once()

    async def wait_terminal(self, identifier):
        async with asyncio.timeout(5):
            while self.jobs.get(identifier)["state"] in ("queued", "running"):
                await asyncio.sleep(.02)


if __name__ == "__main__":
    unittest.main()

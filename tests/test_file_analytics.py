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


class OrdinaryNTFS(FakeSnapshot):
    historical = True
    denied = ()

    def verify(self, node_id):
        self._check()
        if self.nodes[node_id]["path"] in self.denied:
            raise PermissionError("test ACL")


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

    async def test_local_failure_preserves_safe_diagnostic_after_discard(self):
        class Failure(FakeSnapshot):
            def status(self):
                return dict(super().status(), state="failed", error=1260)

        self.next_types.append(Failure)
        identifier = await self.analysis.submit(".", "failure", self.selection, local=True)
        await self.run_one()
        value = self.analysis.report(identifier)
        self.assertEqual(value["state"], "failed")
        self.assertEqual(self.job(identifier)["error"], "source_unavailable")
        self.assertEqual(value.get("diagnostic"), "native/1260")
        self.assertIsNone(value["summary"])
        self.assertFalse(value["items"])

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

    async def test_historical_paging_counts_only_accessible_matches(self):
        class Historical(FakeSnapshot):
            historical = True

            def verify(self, node_id):
                self._check()

        self.next_types.append(Historical)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)

        def hide_denied(page):
            if any(row["path"].endswith("private.bin") for row in page["items"]):
                page.update(items=[row for row in page["items"] if not row["path"].endswith("private.bin")],
                            total=None, next_offset=None)
                snapshot.guard.visibility = "partial"

        snapshot.guard.on_rows = hide_denied
        page = self.analysis.report(identifier, kind="files", name_contains=".bin", limit=1)
        self.assertEqual([row["path"] for row in page["items"]], ["beta\\other.bin"])
        self.assertIsNone(page["total_matches"])
        self.assertEqual(page["next_offset"], 1)
        second = self.analysis.report(identifier, kind="files", name_contains=".bin",
                                      revision=page["revision"], offset=1, limit=1)
        self.assertEqual([row["path"] for row in second["items"]], ["alpha\\small.bin"])
        self.assertIsNone(second["next_offset"])
        self.assertIsNone(second["total_matches"])
        self.assertEqual(second["summary"]["logical_bytes"], 143)
        self.assertFalse(snapshot.guard.invalidations)

    def gateway(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools
        self.window.tunnel = self.window.journal = None
        gateway = Gateway("analysis", probe=self.module.probe, stateless_http=True, json_response=True)
        file_tools.register(gateway, self.files)
        return gateway

    async def read_mcp(self, gateway, method="system_get_file_analysis", **args):
        reply = await gateway.call_tool(method, dict(scope_id=self.selection, **args))
        self.assertIsInstance(reply, tuple, str(reply))
        return reply[1]["data"]

    async def test_mcp_analysis_scope_paths_direct_and_via_server_link(self):
        from marvin.core.link import revision
        from marvin.desktop.link import Link

        gateway = self.gateway()
        invite = SimpleNamespace(client=SimpleNamespace(device_id=str(uuid4())),
                                 device_id=str(uuid4()), link_token="test")
        link = Link(None, invite, None, str(uuid4()), gateway)
        link.session = str(uuid4())
        catalogue = await link.catalogue()
        rev = revision(catalogue, link.session)
        request = "system_request_file_analysis"

        async def call(forwarded, name, **args):
            if not args.pop("use_default", False):
                args["scope_id"] = self.selection
            if forwarded:
                # The Desktop end checks the advertised JSON schema before dispatch.
                frame = await link.execute(dict(name=name, arguments=args, device_id=link.device,
                                                request_id=uuid4().hex, revision=rev), lambda: True)
                return frame["reply"]["structuredContent"]
            result = await gateway.call_tool(name, args)
            return result[1] if isinstance(result, tuple) else result.structuredContent

        for forwarded in (False, True):
            with patch.object(self.jobs, "submit_provider", wraps=self.jobs.submit_provider) as submit:
                # With no scope_id the root is selected locally, never by directory.
                error = await call(forwarded, request, use_default=True, directory="D:\\",
                                   admission="immediate", refresh=False, idempotency_key=uuid4().hex)
                self.assertEqual(error["code"], "invalid_argument")
                self.assertIn('directory="."', error["message"])
                for path in ("D:", "D:\\", "D:/private", "D:private", "\\private", r"\\host\private",
                             "..", r"alpha\..\private", "alpha/../private"):
                    with self.subTest(path=path, forwarded=forwarded):
                        error = await call(forwarded, request, directory=path, idempotency_key=uuid4().hex)
                        self.assertEqual(error["code"], "invalid_argument")
                        for hint in ('directory="."', "scope_id", "system_list_file_scopes"):
                            self.assertIn(hint, error["message"])
                        self.assertNotIn(path, error["message"])
                submit.assert_not_called()
            for args in ({}, {"use_default": True}, {"directory": "."}, {"directory": "alpha"}):
                reply = await call(forwarded, request, idempotency_key=uuid4().hex, **args)
                self.assertEqual(reply["data"]["directory"], args.get("directory", "."))
            for name, args in (("system_scan_disk", dict(idempotency_key=uuid4().hex)),
                               ("system_get_file_analysis", dict(request_id=reply["data"]["request_id"]))):
                error = await call(forwarded, name, directory="D:\\", **args)
                self.assertEqual(error["code"], "invalid_argument")
                self.assertIn('directory="."', error["message"])
        for tool in catalogue:
            if tool["name"] in (request, "system_get_file_analysis", "system_scan_disk"):
                field = tool["schema"]["properties"]["directory"]
                self.assertIn("scope_id", field["description"])
                self.assertIn(".", field["examples"])

    async def test_mcp_new_scan_after_changes_and_idempotent_refresh(self):
        gateway = self.gateway()
        request = "system_request_file_analysis"
        first = await self.complete(local=True)
        original = self.snapshot(first)
        alias = await self.complete("reuse")
        shared = await self.read_mcp(gateway, request_id=alias, view="files")
        self.assertEqual(shared["snapshot_id"], original.identifier)
        self.assertTrue(shared["snapshot_reused"])
        original.guard.fresh = False
        (self.root / "new.bin").write_bytes(b"x" * 256)
        pending = await self.read_mcp(gateway, request, idempotency_key="after-write", refresh=False)
        self.assertEqual(pending["state"], "queued")
        identifier = await self.run_one()
        page = await self.read_mcp(gateway, request_id=identifier, view="files", limit=1)
        self.assertFalse(page["snapshot_reused"])
        self.assertNotEqual(page["snapshot_id"], original.identifier)
        self.assertEqual((page["items"][0]["path"], page["items"][0]["logical_bytes"]), ("new.bin", 256))
        forced = await self.read_mcp(gateway, request, idempotency_key="manual", refresh=True)
        self.assertEqual(await self.run_one(), forced["request_id"])
        retry = await self.read_mcp(gateway, request, idempotency_key="manual", refresh=True)
        self.assertEqual(forced["request_id"], retry["request_id"])
        self.assertNotEqual(page["snapshot_id"], retry["snapshot_id"])
        self.assertEqual(len(self.native), 3)

    async def test_two_ntfs_volumes_keep_all_visible_files_and_sizes(self):
        class Volume(OrdinaryNTFS):
            volume_snapshot = True

            def status(self):
                return dict(super().status(), inaccessible_directories=1, visibility_excluded=1)

        self.next_types.extend([Volume, Volume, Volume])
        gateway = self.gateway()
        other = self.files.scope.select(self.root / "beta")
        first = await self.complete(local=True)
        original = self.snapshot(first)
        original.native.nodes[0].update(complete=False, partial=True)
        second = await self.analysis.submit(".", "other", other, force=True)
        self.assertEqual(await self.run_one(), second)
        self.assertFalse(original.native.closed)
        self.assertEqual(self.snapshot(second).native.limit,
                         self.analysis.TARGET_BYTES - original.native.status()["memory_bytes"])
        self.assertEqual(self.analysis.report(second, other)["summary"]["file_count"], 1)
        local = self.analysis.report(first, self.selection, kind="files")
        params = dict(request_id=first, scope_id=self.selection, view="files", limit=1)
        files = []
        while True:
            result = (await gateway.call_tool("system_get_file_analysis", params))[1]
            self.assertIn("inaccessible_directories", result["meta"]["limitations"])
            self.assertNotIn("completed", result["meta"]["limitations"])
            page = result["data"]
            self.assertEqual(page["summary"]["logical_bytes"], local["summary"]["logical_bytes"])
            files.extend(page["items"])
            if page.get("next_offset") is None:
                break
            params.update(offset=page["next_offset"], revision=page["revision"])
        self.assertEqual([(r["path"], r["logical_bytes"]) for r in files],
                         [(r["path"], r["logical_bytes"]) for r in local["items"]])
        self.assertEqual(len(files), 3)
        await self.complete("replace", force=True)
        self.assertTrue(original.native.closed)
        self.assertFalse(self.snapshot(second).native.closed)

    async def test_mcp_ordinary_ntfs_request_discovery_reuse_and_dot(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        receipt = await self.read_mcp(gateway, "system_request_file_analysis", idempotency_key="remote")
        identifier = receipt["request_id"]
        waiting = await self.read_mcp(gateway, request_id=identifier)
        self.assertEqual(waiting["state"], "queued")
        self.assertIsNone(waiting.get("summary"))
        await self.run_one()
        page = await self.read_mcp(gateway, request_id=identifier, view="children", limit=1)
        self.assertEqual((page["state"], page["summary"]["logical_bytes"]), ("completed", 143))
        self.assertEqual((page["items"][0]["path"], page["items"][0]["logical_bytes"]), ("alpha", 112))
        second = await self.read_mcp(gateway, request_id=identifier, view="children", limit=1,
                                     offset=page["next_offset"], revision=page["revision"])
        self.assertEqual([row["path"] for row in second["items"]], ["beta"])
        files = await self.read_mcp(gateway, request_id=identifier, directory="alpha", view="files",
                                    name_contains="small", min_bytes=10)
        self.assertEqual([row["logical_bytes"] for row in files["items"]], [11])
        self.assertTrue(files["items"][0]["file_id"])
        self.assertEqual(files["summary"]["file_count"], 2)
        child = await self.complete("continuation", directory="beta", origin="dot")
        found = await self.read_mcp(gateway, "system_find_files", scan_id=child, name_contains=".bin")
        self.assertEqual([row["path"] for row in found["items"]], ["beta\\other.bin"])
        self.assertEqual(found["snapshot_id"], page["snapshot_id"])
        self.assertEqual(found["summary"]["logical_bytes"], 31)
        self.assertIsNone(found.get("progress"))
        out = await gateway.call_tool("system_get_file_analysis", dict(request_id=child, directory="alpha"))
        self.assertEqual(out.structuredContent["code"], "permission_denied")
        root = await self.read_mcp(gateway, "system_get_file_index")
        self.assertEqual((root["request_id"], root["summary"]["file_count"]), (identifier, 3))
        self.assertEqual(len(self.native), 1)
        self.access.set_grant("dot_proactive", False)
        revoked = await gateway.call_tool("system_get_file_analysis", dict(request_id=child))
        self.assertEqual(revoked.structuredContent["code"], "permission_denied")

    async def test_mcp_manual_ntfs_reuse_and_expiry_without_resurrection(self):
        gateway = self.gateway()
        self.next_types.extend([OrdinaryNTFS, OrdinaryNTFS])
        manual = await self.complete(local=True)
        discovered = await self.read_mcp(gateway, "system_get_file_index")
        self.assertEqual(discovered["request_id"], manual)
        remote = await self.complete("remote")
        page = await self.read_mcp(gateway, request_id=remote, view="files")
        self.assertEqual(page["snapshot_id"], discovered["snapshot_id"])
        self.assertEqual(len(self.native), 1)
        self.snapshot(manual).accessed -= self.analysis.IDLE_SECONDS + 1
        expired = await self.read_mcp(gateway, request_id=remote)
        self.assertEqual(expired["state"], "expired")
        self.assertFalse(expired["items"])
        self.assertEqual((await self.read_mcp(gateway, "system_get_file_index"))["state"], "empty")
        await self.complete("replacement", local=True)
        await self.analysis.submit(".", "remote", self.selection)
        self.assertEqual((await self.read_mcp(gateway, request_id=remote))["state"], "expired")
        self.assertEqual(len(self.native), 2)

    async def test_mcp_ntfs_denied_contributors_and_unverified_binding(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        snapshot.native.denied = {"alpha\\large-private.bin"}
        # Exercise the actual NTFS row filter, substituting only the native ACL open.
        from marvin.system.snapshot_visibility import SnapshotVisibility
        guard = snapshot.guard
        guard.lock = threading.RLock()
        guard.historical = True
        guard.verify_node = snapshot.native.verify
        guard._stale = lambda: setattr(guard, "fresh", False)
        guard.revalidate_rows = SnapshotVisibility.revalidate_rows.__get__(guard)
        page = await self.read_mcp(gateway, request_id=identifier, view="children")
        self.assertEqual(page["summary"]["logical_bytes"], 42)
        self.assertEqual(page["summary"]["file_count"], 2)
        self.assertIsNone(page["summary"].get("allocated_unique_bytes"))
        self.assertEqual(sum(page["summary"]["category_bytes"].values()), 42)
        self.assertEqual(next(row for row in page["items"] if row["path"] == "alpha")["logical_bytes"], 11)
        self.assertTrue(page["summary"]["partial"])
        self.assertIsNone(page.get("progress"))
        for offset, expected in enumerate(("beta\\other.bin", "alpha\\small.bin")):
            visible = await self.read_mcp(gateway, request_id=identifier, view="files",
                                          limit=1, revision=page["revision"], offset=offset)
            self.assertEqual([row["path"] for row in visible["items"]], [expected])
            self.assertNotIn("private.bin", str(visible))
        snapshot.guard.visibility = "unverified"
        reply = await gateway.call_tool("system_get_file_analysis", dict(request_id=identifier))
        self.assertEqual(reply.structuredContent["code"], "snapshot_visibility_unavailable")
        self.assertNotIn("logical_bytes", reply.model_dump_json())

    async def test_connected_discards_page_when_visibility_changes_after_serialization(self):
        from marvin.core.link import revision
        from marvin.desktop.link import Link

        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        invite = SimpleNamespace(device_id=str(uuid4()), client=SimpleNamespace(device_id=str(uuid4())),
                                 link_token="fixture")
        link = Link(None, invite, None, str(uuid4()), gateway)
        link.session = str(uuid4())
        link.exchange = AsyncMock()
        call = dict(name="system_get_file_analysis", arguments=dict(request_id=identifier, view="files"),
                    device_id=link.device, request_id=uuid4().hex,
                    revision=revision(await link.catalogue(), link.session))
        execute = link.execute

        async def change(*args):
            result = await execute(*args)
            self.assertIn("large-private.bin", str(result))
            self.snapshot(identifier).guard.generation += 1
            return result

        link.execute = change
        await link.respond(call, lambda: True)
        link.exchange.assert_awaited_once_with("reply", result=dict(
            request_id=call["request_id"], error="permission_denied"))

    async def test_mcp_volume_summary_and_cleanup_browsing_share_sealed_totals(self):
        class Volume(OrdinaryNTFS):
            volume_snapshot = True

        gateway = self.gateway()
        self.next_types.append(Volume)
        receipt = await self.read_mcp(gateway, "system_request_file_analysis", idempotency_key="volume")
        identifier = receipt["request_id"]
        with patch("marvin.system.file_analytics.summary_page", side_effect=AssertionError), (
             patch("marvin.system.file_analytics.page_totals", side_effect=AssertionError)):
            waiting = asyncio.create_task(self.read_mcp(gateway, request_id=identifier, view="summary",
                                                         wait_seconds=3, limit=1))
            self.assertEqual(await self.run_one(), identifier)
            total = await waiting
            self.assertEqual(total["state"], "completed")
            self.assertEqual(total["summary"]["logical_bytes"], 143)
            self.assertEqual([(r["path"], r["logical_bytes"]) for r in total["items"]], [("alpha", 112)])
            self.assertIsNone(total.get("next_offset"))
            native = self.snapshot(identifier).native
            self.assertTrue(all(call[0] == "children" for call in native.query_calls))
            children = await self.read_mcp(gateway, request_id=identifier, view="children", directory="beta")
            self.assertEqual(children["summary"]["logical_bytes"], 31)
            self.assertIsNone(children.get("progress"))
            self.assertEqual(children["items"][0]["logical_bytes"], 31)
            self.assertFalse(children["items"][0]["directory"])
            files = await self.read_mcp(gateway, request_id=identifier, view="files", min_bytes=100)
            self.assertEqual(files["summary"], total["summary"])
            self.assertEqual([r["logical_bytes"] for r in files["items"]], [101])
            self.assertEqual(files["snapshot_id"], children["snapshot_id"])
            self.assertEqual(len(self.native), 1)

    async def test_mcp_bounded_totals_and_narrower_request_use_same_store(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        with patch("marvin.system.snapshot_publication._INLINE", 2):
            limited = await self.read_mcp(gateway, request_id=identifier, view="files", limit=1)
            self.assertEqual(limited["reason"], "page_only")
            self.assertTrue(limited["summary"]["partial"])
            self.assertEqual(limited["summary"]["logical_bytes"], 101)
            self.assertIsNone(limited.get("total_matches"))
            self.assertIsNone(limited.get("progress"))
            narrowed = await self.read_mcp(gateway, request_id=identifier, directory="beta", view="files")
            self.assertEqual(narrowed["summary"]["logical_bytes"], 31)
            self.assertFalse(narrowed["summary"]["partial"])
            self.assertEqual(narrowed["snapshot_id"], limited["snapshot_id"])
        self.assertEqual(len(self.native), 1)

    async def test_mcp_summary_and_continuation_do_not_replay_large_prefix(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        native = snapshot.native
        # Expand only the synthetic RAM store, with a large nested directory.
        source = next(row for row in native.nodes.values() if row["path"].endswith("small.bin"))
        for index in range(4100):
            node = len(native.nodes)
            native.nodes[node] = dict(source, node_id=node, path=rf"alpha\{index}.txt",
                                      file_id=str(node), logical_bytes=5, allocated_bytes=4)
        native._aggregate()
        visited = []
        snapshot.guard.on_rows = lambda page: visited.extend(row["node_id"] for row in page["items"])
        args = dict(request_id=identifier, view="files", name_contains=".txt", limit=20)
        page = await self.read_mcp(gateway, **args)
        self.assertEqual(page["reason"], "page_only")
        self.assertEqual(page["summary"]["logical_bytes"], 100)
        self.assertEqual(len(visited), 21)
        for _ in range(3):
            previous = page["items"][-1]
            visited.clear()
            page = await self.read_mcp(gateway, **args, offset=page["next_offset"], revision=page["revision"])
            self.assertEqual(len(visited), 21)
            self.assertEqual(previous["node_id"] + 1, page["items"][0]["node_id"])
        self.assertFalse(any(c[0] == "directories" for c in native.query_calls))
        visited.clear()
        total = await self.read_mcp(gateway, request_id=identifier, view="summary")
        self.assertEqual(total["summary"]["file_count"], 4103)
        self.assertEqual(total["summary"]["logical_bytes"], 20643)
        self.assertEqual(total["summary"]["allocated_bytes"], 16543)
        self.assertEqual([(r["path"], r["logical_bytes"]) for r in total["items"]],
                         [("alpha", 20612), ("beta", 31)])
        self.assertTrue(total["summary"]["complete"])
        self.assertEqual(len(set(visited)), 4105)
        self.assertEqual(len(visited), 4105)
        self.assertIsNone(total.get("next_offset"))
        scoped = await self.read_mcp(gateway, request_id=identifier, view="summary", directory="alpha")
        self.assertEqual(scoped["summary"]["file_count"], 4102)
        self.assertEqual(scoped["summary"]["logical_bytes"], 20612)
        self.assertIsNone(scoped.get("progress"))
        self.assertEqual(scoped["snapshot_id"], total["snapshot_id"])
        self.assertEqual(len(self.native), 1)

    async def test_summary_continuation_bound_to_operation_and_consumed_once(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        release = threading.Event()
        self.addCleanup(release.set)
        checked = []
        def block(page):
            checked.extend(row["node_id"] for row in page["items"])
            release.wait(5)
        snapshot.guard.on_rows = block
        args = dict(view="summary", request_id=identifier)
        with patch("marvin.system.snapshot_publication._WAIT", .01):
            started = await self.read_mcp(gateway, **args)
        self.assertEqual(started["reason"], "summary_in_progress")
        self.assertIsNone(started.get("progress"))
        self.assertIsNone(started.get("summary"))
        self.assertEqual(started["revision"], 1)
        follow = dict(args, offset=started["next_offset"], revision=started["revision"])
        release.set()
        invalid = await gateway.call_tool("system_get_file_analysis", dict(follow, directory="beta"))
        self.assertEqual(invalid.structuredContent["code"], "summary_expired")
        result = await self.read_mcp(gateway, **follow)
        self.assertEqual(result["summary"]["logical_bytes"], 143)
        self.assertTrue(result["summary"]["complete"])
        self.assertIsNone(snapshot.summary_job)
        replay = await gateway.call_tool("system_get_file_analysis", follow)
        self.assertEqual(replay.structuredContent["code"], "summary_expired")
        self.assertNotIn("logical_bytes", str(replay))
        self.assertEqual(len(self.native), 1)

    async def test_summary_never_reuses_previous_acl_and_drops_changed_ticket(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        args = dict(view="summary", request_id=identifier)
        def verify(parent, nodes):
            self.assertTrue(all(snapshot.native.nodes[n]["parent_id"] == parent for n in nodes))
            return [5 if snapshot.native.nodes[n]["path"] in snapshot.native.denied else 0 for n in nodes]
        snapshot.native.verify_siblings = verify
        first = await self.read_mcp(gateway, **args)
        self.assertEqual(first["summary"]["logical_bytes"], 143)
        snapshot.native.denied = {r"alpha\large-private.bin"}
        denied = await self.read_mcp(gateway, **args)
        self.assertEqual(denied["summary"]["logical_bytes"], 42)
        self.assertEqual(denied["summary"]["file_count"], 2)
        self.assertEqual([(r["path"], r["logical_bytes"]) for r in denied["items"]],
                         [("beta", 31), ("alpha", 11)])
        self.assertTrue(denied["summary"]["partial"])
        self.assertIsNone(denied["summary"].get("allocated_unique_bytes"))
        self.assertIsNone(denied.get("progress"))
        self.assertEqual(denied["reason"], "row_access_changed")
        release = threading.Event()
        self.addCleanup(release.set)
        def blocked(parent, nodes):
            release.wait(5)
            return verify(parent, nodes)
        snapshot.native.verify_siblings = blocked
        with patch("marvin.system.snapshot_publication._WAIT", .01):
            started = await self.read_mcp(gateway, **args)
        snapshot.guard.generation += 1
        release.set()
        invalid = await gateway.call_tool("system_get_file_analysis", dict(
            args, offset=started["next_offset"], revision=started["revision"]))
        self.assertEqual(invalid.structuredContent["code"], "snapshot_visibility_unavailable")
        self.assertNotIn("logical_bytes", str(invalid))

    async def test_summary_is_discarded_on_revoke_and_permission_restore(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        release = threading.Event()
        self.addCleanup(release.set)
        snapshot.guard.on_rows = lambda page: release.wait(5)
        with patch("marvin.system.snapshot_publication._WAIT", .01):
            started = await self.read_mcp(gateway, request_id=identifier, view="summary")
        job = snapshot.summary_job
        self.assertIsNotNone(job)
        self.access.set_grant("system_file_metadata", False)
        self.access.set_grant("system_file_metadata", True)
        release.set()
        await self.wait(job.result.done)
        self.assertIsNotNone(job.result.exception())
        denied = await gateway.call_tool("system_get_file_analysis", dict(request_id=identifier,
            view="summary", revision=started["revision"], offset=started["next_offset"]))
        self.assertEqual(denied.structuredContent["code"], "permission_denied")
        self.assertNotIn("logical_bytes", str(denied))
        self.analysis.expire()
        self.assertIsNone(snapshot.summary_job)
        self.assertTrue(snapshot.native.closed)

    async def test_idle_summary_expires_without_extending_tree_or_leaking_totals(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        release = threading.Event()
        self.addCleanup(release.set)
        snapshot.guard.on_rows = lambda page: release.wait(5)
        with patch("marvin.system.snapshot_publication._WAIT", .01):
            started = await self.read_mcp(gateway, request_id=identifier, view="summary")
        job = snapshot.summary_job
        release.set()
        await self.wait(job.result.done)
        job.accessed -= 61
        self.analysis.expire()
        self.assertIsNone(snapshot.summary_job)
        self.assertFalse(snapshot.native.closed)
        error = await gateway.call_tool("system_get_file_analysis", dict(request_id=identifier,
            view="summary", revision=started["revision"], offset=started["next_offset"]))
        self.assertEqual(error.structuredContent["code"], "summary_expired")
        self.assertNotIn("logical_bytes", str(error))
        fresh = await self.read_mcp(gateway, request_id=identifier, view="summary")
        self.assertEqual(fresh["summary"]["logical_bytes"], 143)
        self.assertEqual(len(self.native), 1)

    async def test_mcp_http_rechecks_grant_after_serialization(self):
        import httpx
        from marvin.mcp import dependencies

        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        app = gateway.streamable_http_app()
        payload = dict(jsonrpc="2.0", id=1, method="tools/call",
                       params=dict(name="system_get_file_analysis", arguments=dict(request_id=identifier, view="files")))
        original = dependencies.verify_delivery
        async def revoke(checks):
            self.assertEqual(len(checks), 1)
            self.access.set_grant("system_file_metadata", False)
            self.access.set_grant("system_file_metadata", True)
            await original(checks)

        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000",
                headers={"accept": "application/json, text/event-stream"}) as client:
            response = await client.post("/mcp", json=payload)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("large-private.bin", response.text)
            with patch.object(dependencies, "verify_delivery", revoke):
                revoked = await client.post("/mcp", json=payload)
            self.assertEqual(revoked.status_code, 403, revoked.text)
            self.assertFalse(revoked.content)
            denied = await client.post("/mcp", json=payload)
            self.assertNotIn("large-private.bin", denied.text)
            self.assertIn("permission_denied", denied.text)

    async def test_mcp_ntfs_provenance_revision_release_and_scope(self):
        gateway = self.gateway()
        self.next_types.append(OrdinaryNTFS)
        identifier = await self.complete()
        snapshot = self.snapshot(identifier)
        snapshot.ordinary = False
        for method, params in (("system_get_file_analysis", dict(request_id=identifier, view="summary")),
                               ("system_get_file_analysis", dict(request_id=identifier)),
                               ("system_get_file_index", {}), ("system_find_files", dict(scan_id=identifier))):
            denied = await gateway.call_tool(method, dict(scope_id=self.selection, **params))
            self.assertEqual(denied.structuredContent["code"], "snapshot_visibility_unavailable")
            self.assertNotIn("logical_bytes", str(denied))
        self.assertFalse(snapshot.native.query_calls)
        snapshot.ordinary = True
        other = self.files.scope.select(self.root / "beta")
        for args, code in ((dict(scope_id=other), "permission_denied"),
                           (dict(offset=1), "snapshot_revision_required"),
                           (dict(offset=1, revision=17), "snapshot_revision_changed")):
            reply = await gateway.call_tool("system_get_file_analysis", dict(request_id=identifier, **args))
            self.assertEqual(reply.structuredContent["code"], code)
        await self.read_mcp(gateway, "system_release_file_analysis", request_id=identifier)
        self.assertEqual((await self.read_mcp(gateway, request_id=identifier))["state"], "expired")
        self.assertTrue(snapshot.native.closed)
        self.assertEqual(len(self.native), 1)

    async def test_block_open_pressure_exposes_state_without_publishing_data(self):
        from marvin.mcp.gateway import Gateway
        from marvin.system import file_tools

        class Historical(RunningSnapshot):
            historical = True

        self.window.tunnel = self.window.journal = None
        gateway = Gateway("analysis", probe=self.module.probe)
        file_tools.register(gateway, self.files)
        self.next_types.append(Historical)
        identifier = await self.analysis.submit(".", "block-pressure", self.selection)
        await self.jobs.start()
        await self.wait(lambda: identifier in self.analysis.requests)
        snapshot = self.snapshot(identifier)
        for method, arguments in (("system_get_file_analysis", dict(request_id=identifier)),
                                  ("system_find_files", dict(scan_id=identifier)),
                                  ("system_get_file_index", {})):
            reply = await gateway.call_tool(method, dict(scope_id=self.selection, **arguments))
            data = reply[1]["data"]
            self.assertEqual(data["state"], "running")
            self.assertFalse(data["items"])
            self.assertIsNone(data.get("summary"))
            self.assertIsNone(data.get("progress"))
            self.assertNotIn("logical_bytes", str(reply))
        page = self.analysis.report(identifier)
        self.assertFalse(page["items"])
        self.assertIsNone(page["summary"])
        self.assertIsNone(page["progress"])
        self.assertFalse(snapshot.native.query_calls)
        self.idle(available=64 * 1024**2)
        with patch.object(self.analysis.activity, "sample", return_value="memory_pressure"):
            await asyncio.to_thread(self.analysis.observe_load, {})
        await self.wait(lambda: self.job(identifier)["state"] not in {"queued", "running"})
        self.assertFalse(self.analysis.snapshots)
        self.assertTrue(snapshot.native.closed and snapshot.guard.closed)
        self.assertEqual(self.analysis.report(identifier)["state"], "resource_limit")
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


if __name__ == "__main__":
    unittest.main()

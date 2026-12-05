"""Regression paths for independently granted volumes, durable intent and coverage."""

import asyncio
import errno
import os
import struct
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pysqlite3 as sql

from marvin.mcp.access import LocalAccess
from marvin.system import file_index
from marvin.system import ntfs_journal as usn
from marvin.system.file_scope import FileScope


class WorkerRecovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "scope"
        self.root.mkdir()
        self.profile = base / "profile"
        self.profile.mkdir()
        self.scope = FileScope(self.profile, persist=True)
        self.token = self.scope.select(self.root)
        self.access = LocalAccess()
        self.access.module("system", True)
        self.access.configure({"system_file_metadata"})
        self.module = SimpleNamespace(
            files=SimpleNamespace(scope=self.scope),
            jobs=SimpleNamespace(profile=self.profile),
            probe=SimpleNamespace(access=self.access),
            state="running",
            monitor=SimpleNamespace(hardware={}),
        )
        self.index = file_index.FileIndex(self.module)
        self.addAsyncCleanup(self.index.stop)

    async def wait(self, check, token=None):
        token = token or self.token
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            view = await asyncio.to_thread(self.index.report, token, 24)
            if check(view):
                return view
            await asyncio.sleep(0.02)
        self.fail(f"Timed out: {view.get('state')}, {view.get('reason')}")

    async def test_unreadable_grant_file_does_not_purge_paused_index(self):
        (self.root / "existing.txt").write_text("old")
        self.index.start()
        await self.wait(lambda view: view["state"] == "ready")
        self.index.command(self.token, "pause")
        await self.wait(lambda view: view["paused"])
        await self.index.stop()
        settings = self.profile / "file-scopes.json"
        original = settings.read_bytes()
        settings.write_bytes(b"invalid fixture")
        self.module.files.scope = FileScope(self.profile, persist=True)
        broken = file_index.FileIndex(self.module)
        self.assertTrue(broken.scope.load_error)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            broken.report(self.token, 24)
        # Drive one worker cycle, including the cleanup of genuinely revoked scopes.
        with patch.object(broken.wake, "wait", side_effect=lambda delay: broken.stopping.set()):
            broken.run()
        settings.write_bytes(original)
        self.module.files.scope = FileScope(self.profile, persist=True)
        self.index = file_index.FileIndex(self.module)
        self.addAsyncCleanup(self.index.stop)
        self.index.start()
        restored = await self.wait(lambda view: view["state"] == "paused")
        self.assertIsNone(restored["file_count"])
        self.assertIsNone(restored["logical_bytes"])
        with closing(sql.connect(self.index.path)) as db:
            self.assertEqual(db.execute("SELECT count(*),sum(bytes) FROM nodes WHERE directory=0").fetchone(), (1, 3))

    def fake_journal(self):
        cursor = usn.Cursor(1234, 100)
        self.enterContext(
            patch.object(self.index, "change_source", return_value=(cursor, None))
        )
        return self.enterContext(
            patch.object(usn, "read", return_value=(cursor, set(), True))
        )

    async def test_cursor_progress_is_atomic_and_visible_only_for_a_whole_volume(self):
        with closing(file_index.store.open_index(self.index.path)) as db:
            with db:
                db.execute("""INSERT INTO roots(scope,mechanism,state,journal,position)
                    VALUES(?,'usn','indexing','1234',100)""", (self.token,))

            def root_row():
                return db.execute("SELECT * FROM roots WHERE scope=?", (self.token,)).fetchone()

            def full_volume_work():
                return file_index.store.report(self.index.path, self.token, 1, volume_root=True)["work"]

            def read_page(position, caught):
                with patch.object(usn, "read", return_value=(usn.Cursor(1234, position), set(), caught)):
                    self.index.hints(db, self.token, self.root, root_row())

            self.assertIsNone(full_volume_work()["journal_at_tail"])
            with self.assertRaises(RuntimeError), db:
                read_page(200, False)
                raise RuntimeError("interrupted application")
            self.assertEqual(root_row()["position"], 100)
            self.assertEqual(full_volume_work()["journal_advances"], 0)
            with db:
                read_page(200, False)
            lagging = full_volume_work()
            self.assertEqual((lagging["journal_advances"], lagging["journal_at_tail"]), (1, False))
            with db:
                read_page(240, True)
            caught = full_volume_work()
            self.assertEqual((caught["journal_advances"], caught["journal_at_tail"]), (2, True))
            before = db.total_changes
            with db:
                read_page(240, True)
            self.assertEqual(db.total_changes, before)  # An idle poll must not generate a new WAL change.
            self.assertEqual(full_volume_work(), caught)
            nested = file_index.store.report(self.index.path, self.token, 1)["work"]
            for field in ("journal_at_tail", "journal_sample_at", "journal_advances"):
                self.assertIsNone(nested.get(field))
            self.assertTrue(nested["checkpoint_present"])
            with db:
                self.index.reconcile(db, self.token, "usn", usn.Cursor(17, 50), "journal_gap")
            self.assertIsNone(full_volume_work()["journal_at_tail"])

    async def test_resume_saved_queue_under_continuous_file_changes(self):
        # A migrated v1 index can already contain both deep and shallow pending rows.
        # The hot directory spans two worker batches, so a notification can genuinely
        # arrive after an enumerator opened and before all its rows have been seen.
        journal = self.fake_journal()
        hot = self.root / "a-hot"
        leaf_dir = hot / "descendant"
        leaf_dir.mkdir(parents=True)
        cold = self.root / "z-unfinished"
        cold.mkdir()
        for i in range(260):
            (hot / f"file-{i}.bin").touch()
        # Populate the legacy schema from real directory metadata. This fixture has
        # committed rows, a retained cursor, a skip and an interrupted deep queue.
        folders = [".", hot.name, str(leaf_dir.relative_to(self.root)), cold.name]
        count_before = 260
        with closing(sql.connect(self.index.path)) as db, db:
            db.executescript(file_index.store.SCHEMA)
            db.execute(f"PRAGMA application_id={file_index.store.INDEX_DATABASE[1]}")
            db.execute("PRAGMA user_version=1")
            db.execute("""INSERT INTO roots(scope,mechanism,state,journal,position,updated,
                processed,skipped) VALUES(?,'usn','checking','1234',100,10,12000,1)""",
                       (self.token,))
            for folder in folders:
                for name, *facts in file_index.records(self.scope, self.token, folder, lambda: None):
                    path = name if folder == "." else os.path.join(folder, name)
                    db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                               (self.token, path, folder, *facts, 100))
            db.executemany("INSERT INTO pending(scope,path,deep) VALUES(?,?,1)",
                           ((self.token, hot.name), (self.token, cold.name)))
        (cold / "arrived-during-downtime").write_bytes(b"found")

        visits = []
        signal = hot / "file-0.bin"
        original_records = file_index.records
        delivered = 0
        change_pending = False

        def listing(scope, token, folder, authorize, expected_fid):
            nonlocal change_pending
            visits.append(folder)
            if folder == hot.name and delivered < 4:
                signal.write_bytes(bytes(delivered + 1))
                change_pending = True
                self.index.checked.pop(token, None)  # Next turn polls the journal.
            yield from original_records(scope, token, folder, authorize, expected_fid)

        def read(root, cursor):
            nonlocal change_pending, delivered
            if not change_pending:
                return cursor, set(), True
            change_pending = False
            delivered += 1
            # Real USN v2 record layout. No journal names are needed by the index.
            tail = cursor.position + 64
            row = bytearray(64)
            struct.pack_into("<IHHQQq", row, 0, len(row), 2, 0, signal.stat().st_ino,
                             hot.stat().st_ino, cursor.position)
            struct.pack_into("<I", row, 40, 0x80000001)  # CLOSE | DATA_OVERWRITE
            _, ids = usn.parse(struct.pack("<q", tail) + row)
            return usn.Cursor(cursor.journal, tail), ids, True

        journal.side_effect = read
        self.enterContext(patch("marvin.system.directory_pipeline.open_native", return_value=None))
        with patch.object(file_index, "records", listing):
            self.index.start()
            result = await self.wait(
                lambda r: r["state"] == "ready" and delivered == 4
            )
        with closing(sql.connect(self.index.path)) as check_db:
            self.assertEqual(check_db.execute("SELECT count(*),sum(bytes) FROM nodes WHERE scope=? AND directory=0",
                                              (self.token,)).fetchone(), (count_before + 1, 9))
        self.assertEqual(delivered, 4)
        # Committed cold work runs after at most one pass of the early hot folder.
        self.assertEqual(visits[:visits.index(cold.name)].count(hot.name), 1, visits)
        # File changes inside a-hot never requeue its parent as if it had changed.
        self.assertEqual(visits.count("."), 1, visits)
        self.assertLessEqual(visits.count(os.path.join(hot.name, leaf_dir.name)), 2, visits)
        with closing(sql.connect(self.index.path)) as db:
            journal_id, position = db.execute("SELECT journal,position FROM roots WHERE scope=?",
                                              (self.token,)).fetchone()
            self.assertEqual((journal_id, position), ("1234", 100 + 64 * delivered))
            self.assertEqual(db.execute("SELECT count(*) FROM pending WHERE scope=?",
                                        (self.token,)).fetchone()[0], 0)
        self.assertFalse(result["rebuilt_after_damage"])

    def test_inflight_deep_upgrade_survives_queue_rotation_and_reopen(self):
        # A later shallow event must not undo an explicit deep request. Conversely
        # a shallow event during a deep pass must not propagate another deep pass.
        with closing(file_index.store.open_index(self.index.path)) as db, db:
            file_index.store.queue(db, self.token, "active", True)
            file_index.store.queue(db, self.token, "waiting", False)
            file_index.store.queue(db, self.token, "active", False)
            file_index.store.finish_directory(db, self.token, "active", 1)
            order = db.execute("SELECT path,deep FROM pending ORDER BY rowid").fetchall()
            self.assertEqual([tuple(row) for row in order], [("waiting", 0), ("active", 0)])
            file_index.store.queue(db, self.token, "active", True)
            file_index.store.queue(db, self.token, "active", False)
            file_index.store.finish_directory(db, self.token, "active", 1)
        with closing(file_index.store.open_index(self.index.path)) as db:
            self.assertEqual(tuple(db.execute(
                "SELECT path,deep FROM pending WHERE scope=? AND path='active'", (self.token,)
            ).fetchone()), ("active", 1))

    async def test_first_command_for_disconnected_scope_preserves_second_worker_and_reconnects(
        self,
    ):
        second = self.root.with_name("second")
        second.mkdir()
        token2 = self.scope.select(second)
        offline = self.root.rename(self.root.with_name("offline"))
        self.index.command(self.token, "reconcile")
        self.index.start()
        await self.wait(lambda v: v["state"] == "ready", token2)
        failed = await self.wait(
            lambda v: v.get("retry_at") and v["state"] == "unavailable"
        )
        self.assertEqual(failed["reason"], "volume_offline")
        self.assertFalse(failed["files"])
        thread = self.index.thread
        self.index.start()
        self.assertIs(self.index.thread, thread)
        (second / "new.txt").write_bytes(b"new")
        self.index.command(token2, "reconcile")
        await self.wait(
            lambda v: v["state"] == "ready" and v["file_count"] == 1, token2
        )
        offline.rename(self.root)
        (self.root / "back.txt").write_bytes(b"reconnected")
        await self.wait(lambda v: v["state"] == "ready" and v["file_count"] == 1)
        self.assertIs(self.index.thread, thread)

    async def test_coverage_reflects_current_acl_at_same_journal_and_rechecks(self):
        self.fake_journal()
        child = self.root / "restricted"
        child.mkdir()
        (child / "private.txt").write_bytes(b"private")
        (self.root / "visible.txt").write_bytes(b"public")
        deny = False
        original = file_index.records

        def listing(scope, token, folder, authorize, expected_fid):
            if deny and folder == "restricted":
                raise PermissionError(errno.EACCES, "deliberately denied")
            yield from original(scope, token, folder, authorize, expected_fid)

        self.enterContext(patch("marvin.system.directory_pipeline.open_native", return_value=None))
        self.enterContext(patch.object(file_index, "records", listing))
        self.index.start()
        ready = await self.wait(lambda v: v["state"] == "ready")
        deny = True
        self.index.command(self.token, "reconcile")
        partial = await self.wait(lambda v: v["state"] == "partial")
        self.assertEqual(partial["skipped"], 1)
        self.assertIsNone(partial["file_count"])
        with closing(sql.connect(self.index.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM nodes WHERE scope=? AND directory=0",
                                        (self.token,)).fetchone()[0], 1)
        self.assertEqual(partial["updated"], ready["updated"])
        self.assertEqual([r["path"] for r in partial["files"]], ["visible.txt"])
        deny = False
        self.index.command(self.token, "reconcile")
        recovered = await self.wait(lambda v: v["state"] == "ready")
        self.assertEqual(recovered["skipped"], 0)
        self.assertEqual(recovered["file_count"], 2)
        self.assertGreater(
            recovered["processed"],
            recovered["file_count"] + recovered["directory_count"],
        )

    async def test_pause_survives_restart_permission_churn_and_valid_cursor(self):
        read = self.fake_journal()
        (self.root / "a.txt").write_bytes(b"a")
        self.index.start()
        ready = await self.wait(lambda v: v["state"] == "ready")
        self.index.command(self.token, "pause")
        await self.wait(lambda v: v["state"] == "paused")
        self.access.set_grant("system_file_metadata", False)
        self.index.wake.set()
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.index.report(self.token, 24)
        await self.index.stop()
        self.access.set_grant("system_file_metadata", True)
        self.index.start()
        paused = await self.wait(lambda v: v["state"] == "paused")
        self.assertIsNone(paused["error"])
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["reason"], "manual_pause")
        self.assertEqual(paused["updated"], ready["updated"])
        reads = read.call_count
        with patch.object(
            file_index,
            "records",
            side_effect=AssertionError("valid USN cut must resume"),
        ):
            self.index.command(self.token, "resume")
            resumed = await self.wait(lambda v: v["state"] == "ready")
        self.assertEqual(resumed["processed"], ready["processed"])
        self.assertGreater(read.call_count, reads)

    async def test_replaced_root_hides_cached_names_and_reports_stale_volume(self):
        (self.root / "original.txt").write_bytes(b"original")
        self.index.start()
        await self.wait(lambda v: v["state"] == "ready" and v["file_count"] == 1)
        self.root.rename(self.root.with_name("old-volume"))
        self.root.mkdir()
        view = self.index.report(self.token, 24)
        self.assertEqual(
            (view["state"], view["reason"]), ("unavailable", "stale_volume")
        )
        self.assertFalse(view["files"])
        self.assertFalse(view["categories"])
        self.scope.revoke(self.token)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.index.report(self.token, 24)

    async def test_transient_unreadable_directory_recovers_without_usn_change(self):
        self.fake_journal()
        child = self.root / "unstable"
        child.mkdir()
        (child / "item.txt").write_text("recovered")
        original = file_index.records
        failed = False

        def listing(scope, token, folder, authorize, expected_fid):
            nonlocal failed
            if folder == "unstable" and not failed:
                failed = True
                raise OSError(errno.EIO, "test read failure")
            yield from original(scope, token, folder, authorize, expected_fid)

        self.enterContext(patch("marvin.system.directory_pipeline.open_native", return_value=None))
        self.enterContext(patch.object(file_index, "records", listing))
        self.enterContext(patch.object(file_index, "COVERAGE_RETRY_SECONDS", 0))
        self.index.start()
        await self.wait(lambda v: v["state"] == "partial")
        for _ in range(3):
            self.index.wake.set()
            await asyncio.sleep(0.05)
        good = await self.wait(lambda v: v["state"] == "ready")
        self.assertEqual((good["file_count"], good["skipped"]), (1, 0))

    async def test_pause_retries_after_busy_sqlite_and_does_not_rebuild(self):
        journal = self.fake_journal()
        self.index.start()
        await self.wait(lambda v: v["state"] == "ready")
        with closing(sql.connect(self.index.path)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            self.index.command(self.token, "pause")
            busy = await self.wait(lambda v: v["error"] == "sqlite_busy")
            self.assertEqual(busy["stage"], "command")
            blocker.rollback()
        self.index.wake.set()
        paused = await self.wait(lambda v: v["state"] == "paused")
        self.assertEqual(paused["reason"], "manual_pause")
        before = journal.call_count
        await self.index.stop()
        self.index.start()
        await self.wait(lambda v: v["state"] == "paused")
        self.assertEqual(journal.call_count, before)

    async def test_reconnect_is_attempted_when_drive_type_policy_rejects_old_letter(
        self,
    ):
        # GetDriveTypeW on an absent DOS root can surface as permission_denied
        # before a path operation returns FILE_NOT_FOUND. The reconnect adapter
        # owns the identity checks; only invoke it with a live metadata grant.
        attached = self.index.attach
        offline = True

        def attach(db, token, root):
            if offline:
                raise ValueError("permission_denied")
            return attached(db, token, root)

        def reconnect(token):
            nonlocal offline
            self.assertEqual(token, self.token)
            offline = False
            return True

        with (
            patch.object(self.index, "attach", attach),
            patch.object(self.scope, "reconnect", reconnect),
        ):
            self.index.start()
            await self.wait(lambda v: v["state"] == "ready")
        self.assertFalse(offline)

    async def test_frozen_wall_clock_does_not_preserve_removed_name(self):
        self.fake_journal()
        leaf = self.root / "gone.txt"
        leaf.write_bytes(b"old")
        (self.root / "kept.txt").write_bytes(b"keep")
        self.enterContext(patch.object(file_index.time, "time_ns", return_value=123456))
        self.index.start()
        await self.wait(lambda v: v["state"] == "ready" and v["file_count"] == 2)
        leaf.unlink()
        self.index.command(self.token, "reconcile")
        remaining = await self.wait(
            lambda v: v["state"] == "ready" and v["file_count"] == 1
        )
        self.assertEqual([row["path"] for row in remaining["files"]], ["kept.txt"])

    async def test_journal_gap_schedules_deep_work_and_rebases_cursor_atomically(self):
        journal = self.fake_journal()
        self.index.start()
        await self.wait(lambda v: v["state"] == "ready")
        await self.index.stop()
        (self.root / "offline.bin").write_bytes(b"offline")
        tail = usn.Cursor(1234, 201)

        def read(root, cursor):
            if cursor.position == 100:
                raise usn.Discontinuity("journal_gap")
            return tail, set(), True

        journal.side_effect = read
        with patch.object(usn, "tail", return_value=tail):
            self.index.start()
            recovered = await self.wait(
                lambda v: v["state"] == "ready" and v["file_count"] == 1
            )
            self.assertEqual(recovered["files"][0]["bytes"], 7)
        with closing(sql.connect(self.index.path)) as db:
            self.assertEqual(
                db.execute(
                    "SELECT journal,position FROM roots WHERE scope=?", (self.token,)
                ).fetchone(),
                ("1234", 201),
            )

    async def test_supervisor_reopens_after_internal_failure(self):
        listing = self.scope.list
        attempts = []

        def fail_once():
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                raise RuntimeError("private details")
            return listing()

        with patch.object(self.scope, "list", fail_once):
            self.index.start()
            view = await self.wait(lambda v: v["state"] == "ready")
        self.assertFalse(view["error"])
        self.assertGreaterEqual(attempts[1] - attempts[0], 0.35)

    def test_storage_errors_are_numeric_and_do_not_include_paths(self):
        db_path = self.profile / "busy-test"
        with (
            closing(sql.connect(db_path)) as first,
            closing(sql.connect(db_path, timeout=0)) as second,
        ):
            first.execute("CREATE TABLE data(payload BLOB)")
            first.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sql.OperationalError) as busy:
                second.execute("INSERT INTO data VALUES(1)")
            self.assertEqual(
                file_index.failure(busy.exception), ("error", "sqlite_busy", 5)
            )
            first.rollback()
            first.execute("PRAGMA max_page_count=4")
            with self.assertRaises(sql.OperationalError) as full:
                first.execute("INSERT INTO data VALUES(zeroblob(1048576))")
            self.assertEqual(
                file_index.failure(full.exception), ("error", "sqlite_full", 13)
            )
        self.assertEqual(
            file_index.failure(PermissionError(errno.EACCES, "private path")),
            ("unavailable", "access_denied", errno.EACCES),
        )

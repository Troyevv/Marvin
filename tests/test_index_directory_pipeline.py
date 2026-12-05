"""Exercise the original-user scheduler, bounded page handoff and durable SQLite tickets."""

from contextlib import closing
from pathlib import Path, PureWindowsPath
from queue import Empty, Queue
import os
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marvin.mcp.access import LocalAccess
from marvin.system import directory_pipeline as pipeline
from marvin.system import file_index, index_store
from marvin.system.file_scope import FileScope


class ControlledReader:
    """Deliver real directory rows in a chosen order, including a delayed old EOF."""
    def __init__(self):
        self.jobs = {}
        self.pages = Queue()
        self.stopped = threading.Event()
        self.polled = 0

    def submit(self, job, relative, expected_fid):
        self.jobs[job] = relative
        return True

    def poll(self, timeout_ms=0):
        try:
            item = self.pages.get(timeout=timeout_ms / 1000)
        except Empty:
            return None
        self.polled += 1
        return item

    def cancel(self):
        self.stopped.set()

    def close(self):
        self.stopped.set()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = base / "source"
        self.root.mkdir()
        profile = base / "profile"
        profile.mkdir()
        self.scope = FileScope(profile)
        self.token = self.scope.select(self.root)
        access = LocalAccess()
        access.module("system", True)
        access.configure({"system_file_metadata"})
        self.index = file_index.FileIndex(SimpleNamespace(
            files=SimpleNamespace(scope=self.scope), probe=SimpleNamespace(access=access),
            jobs=SimpleNamespace(profile=profile), monitor=SimpleNamespace(hardware={}), state="running",
        ))
        self.db = self.enterContext(closing(index_store.open_index(self.index.path)))
        self.index.database_ready.set()
        self.addCleanup(self.index.detach, self.token)
        self.reader = ControlledReader()
        self.enterContext(patch.object(pipeline, "open_native", return_value=self.reader))
        self.enterContext(patch.object(self.index, "change_source", return_value=(None, None)))
        self.index.command(self.token, "analyze")
        self.index.wake.clear()

    def drive(self, predicate):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            self.index.service(self.db, self.token)
            self.assertFalse(self.index.failures, self.index.failures)
            if predicate():
                return
            time.sleep(.002)
        self.fail("writer did not reach expected checkpoint")

    def jobs(self, folder):
        return [job for job, path in self.reader.jobs.items() if path == folder]

    def rows(self, folder):
        return list(file_index.records(self.scope, self.token, folder, lambda: None))

    def send(self, job, rows, *, skipped=0):
        self.reader.pages.put(pipeline.Page(job, rows, True, 0, 10, skipped))

    def test_analysis_handles_legacy_pause_before_schema_migration(self):
        self.index.path = self.index.path.with_name("legacy.sqlite")
        self.index.database_ready.clear()
        self.index.activity.discard(self.token)
        with closing(file_index.sql.connect(self.index.path)) as legacy:
            legacy.executescript(index_store.SCHEMA)
            with legacy:
                legacy.execute("INSERT INTO roots(scope,mechanism,state,paused) VALUES(?,'usn','ready',1)",
                               (self.token,))
            with self.assertRaisesRegex(ValueError, "index_paused"):
                self.index.command(self.token, "analyze")
            self.assertFalse(self.index.activity.requested(self.token))
            with legacy:
                legacy.execute("UPDATE roots SET paused=0")
            self.index.command(self.token, "analyze")
            self.assertTrue(self.index.activity.requested(self.token))
            self.assertEqual(legacy.execute("SELECT paused,state FROM roots").fetchone(), (0, "ready"))
            self.assertNotIn("directory_count", [row[1] for row in legacy.execute("PRAGMA table_info(roots)")])

    def test_six_scopes_share_two_pools_four_workers_and_respect_manual_pause(self):
        roots = [self.root] + [self.root.parent / f"extra-{i}" for i in range(5)]
        tokens = []
        for root in roots:
            root.mkdir(exist_ok=True)
            for i in range(15):
                child = root / f"d{i}"
                child.mkdir()
                (child / "item").write_text("x")
            tokens.append(self.token if root == self.root else self.scope.select(root))
        self.index.command(tokens[-1], "pause")
        self.index.apply_commands(self.db)
        self.index.wake.clear()
        active = {}
        opens = []
        observed = []
        scope = self.scope

        def create(_scope, token, workers):
            class Reader(ControlledReader):
                def submit(self, job, relative, expected_fid):
                    rows = list(file_index.records(scope, token, relative, lambda: None, expected_fid))
                    self.pages.put(pipeline.Page(job, rows, True, 0, 1))
                    observed.append(token)
                    return True

                def close(self):
                    active.pop(token)
                    super().close()

            active[token] = workers
            self.assertLessEqual(len(active), 2)
            self.assertLessEqual(sum(active.values()), 4)
            opens.append(token)
            return Reader()

        with patch.object(pipeline, "open_native", create):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                for token in tokens:
                    self.index.service(self.db, token)
                if self.db.execute("SELECT count(*) FROM roots WHERE state='ready'").fetchone()[0] == 5:
                    break
                time.sleep(.003)
            for token in tokens:
                self.index.detach(token)
        self.assertEqual(set(observed), set(tokens[:-1]))
        self.assertNotIn(tokens[-1], opens)
        self.assertEqual(len(set(opens[:5])), 5)  # no owner re-admitted ahead of waiting peers
        self.assertEqual(self.db.execute("SELECT count(*) FROM roots WHERE state='ready'").fetchone()[0], 5)
        self.assertFalse(active)

    def test_reader_eof_precedes_deliberately_blocked_final_sqlite_write(self):
        from marvin.system.index_activity import IndexActivity

        ns = [0]
        self.index.activity = IndexActivity(self.index.module, clock=lambda: ns[0], fullscreen=lambda: False)
        self.index.activity.start(self.token)
        (self.root / "report").write_bytes(b"bytes")
        self.drive(lambda: self.jobs("."))
        entered, release = threading.Event(), threading.Event()
        snapshots = []
        update = index_store.update

        def blocked_update(*args):
            entered.set()
            if not release.wait(4):
                raise AssertionError("Final SQLite write was not released")
            return update(*args)

        def observer():
            if entered.wait(4):
                snapshots.append(self.index.activity.snapshot(self.token))
                ns[0] = 9_000_000_000
            release.set()

        ns[0] = 2_000_000_000
        self.send(self.jobs(".")[0], self.rows("."))
        observer_thread = threading.Thread(target=observer)
        observer_thread.start()
        try:
            with patch.object(index_store, "update", side_effect=blocked_update):
                self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        finally:
            release.set()
            observer_thread.join(4)
        self.assertEqual(len(snapshots), 1)
        self.assertNotIn("traversal_seconds", snapshots[0])  # the queue is still unconfirmed
        data = self.index.activity.snapshot(self.token)
        self.assertEqual(data["traversal_seconds"], 2)
        self.assertEqual(data["durable_seconds"], 9)

    def test_final_journal_poll_replays_an_edit_made_after_enumeration(self):
        self.assert_edit_replayed(late_notice=False)

    def test_late_visibility_notice_reopens_the_frontier_after_journal_replay(self):
        self.assert_edit_replayed(late_notice=True)

    def assert_edit_replayed(self, *, late_notice):
        from marvin.system.index_activity import IndexActivity
        ns = [0]
        self.index.activity = IndexActivity(self.index.module, clock=lambda: ns[0], fullscreen=lambda: False)
        self.index.activity.start(self.token)
        cursor = file_index.usn.Cursor(58, 10)
        self.enterContext(patch.object(self.index, "change_source", return_value=(cursor, None)))
        # This case isolates the USN completion fence. Windows can independently
        # deliver one or more original-user notifications for the same write.
        self.enterContext(patch("marvin.system.index_snapshot_visibility.start_aggregate_watch", return_value=None))
        # No periodic 2-second poll can accidentally satisfy the final fence.
        scheduler = self.enterContext(patch.object(file_index, "time", wraps=time))
        scheduler.monotonic.return_value = 100
        leaf = self.root / "item"
        leaf.write_bytes(b"x")
        changed = False
        polls = []

        def read(_root, position):
            saved = self.db.execute("SELECT bytes FROM nodes WHERE scope=? AND path='item'", (self.token,)).fetchone()
            polls.append((position.position, saved[0] if saved else None))
            if changed and position.position == 10:
                return file_index.usn.Cursor(58, 11), {
                    (str(leaf.stat().st_ino), str(self.root.stat().st_ino))
                }, True
            return position, set(), True

        self.enterContext(patch.object(file_index.usn, "read", side_effect=read))
        self.drive(lambda: self.jobs("."))
        old = self.rows(".")
        leaf.write_bytes(b"updated")
        changed = True
        ns[0] = 2_000_000_000
        self.send(self.jobs(".")[0], old)
        self.drive(lambda: len(self.jobs(".")) == 2)
        self.assertIn((10, 1), polls)  # changed parent replay comes from the post-enumeration USN read
        self.assertNotIn("traversal_seconds", self.index.activity.snapshot(self.token))
        ns[0] = 6_000_000_000
        self.assertNotEqual(self.db.execute("SELECT state FROM roots").fetchone()[0], "ready")
        if late_notice:
            # ReadDirectoryChangesW may deliver a second notice for that write
            # after its USN record already caused the first replay.
            notices = iter([{"item"}])
            self.index.authority_watches[self.token] = SimpleNamespace(
                changes=lambda: next(notices, set()), certify=lambda _fence: None, close=lambda: None,
            )
        self.send(self.jobs(".")[-1], self.rows("."))
        if late_notice:
            self.drive(lambda: len(self.jobs(".")) == 3)
            self.assertEqual(self.db.execute("SELECT state FROM roots").fetchone()[0], "indexing")
            self.assertNotIn("traversal_seconds", self.index.activity.snapshot(self.token))
            ns[0] = 8_000_000_000
            self.send(self.jobs(".")[-1], self.rows("."))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual(polls[-1], (11, 7))  # drained again after the final EOF
        self.assertEqual(self.index.activity.snapshot(self.token)["traversal_seconds"], 8 if late_notice else 6)
        self.assertEqual(self.db.execute("SELECT position FROM roots").fetchone()[0], 11)
        self.assertEqual(self.db.execute("SELECT bytes FROM nodes").fetchone()[0], 7)

    def test_large_warm_restart_is_incremental_then_explicitly_verifies_one_deep_pass(self):
        # Existing durable data with a continuous original-user journal. The
        # ordinary startup performs zero directory jobs solely to prove visibility.
        for i in range(130):
            (self.root / str(i)).write_text("x")
        rows = self.rows(".")
        with self.db:
            self.db.execute("""INSERT INTO roots(scope,mechanism,journal,position,state,updated)
                               VALUES(?,'usn','58',10,'ready',123)""", (self.token,))
            index_store.update(self.db, self.token, ".", rows, -1, False, False)
        self.index.activity.discard(self.token)
        self.index.requested_check.clear()
        cursor = file_index.usn.Cursor(58, 10)
        self.enterContext(patch.object(self.index, "change_source", return_value=(cursor, None)))
        self.enterContext(patch.object(file_index.usn, "read", return_value=(cursor, set(), True)))
        windows = self.enterContext(patch.object(file_index, "os", wraps=os))
        windows.name = "nt"
        self.enterContext(patch("marvin.system.native_directory_scan.native_available", return_value=True))
        proof_fences = []
        watch = SimpleNamespace(changes=set, close=lambda: None,
                                certify=lambda fence: proof_fences.append(fence) or None)
        begin = self.enterContext(patch("marvin.system.index_snapshot_visibility.start_aggregate_watch",
                                        return_value=watch))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertFalse(self.reader.jobs)
        begin.assert_not_called()
        self.index.command(self.token, "analyze")
        self.drive(lambda: self.jobs("."))
        begin.assert_called_once()
        self.index.command(self.token, "analyze")
        self.assertEqual(self.db.execute("SELECT count(*),max(deep) FROM pending").fetchone()[:], (1, 1))
        self.send(self.jobs(".")[0], rows)
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertTrue(proof_fences)
        self.assertEqual((proof_fences[-1]["journal"], proof_fences[-1]["position"]), ("58", 10))
        self.assertEqual(self.db.execute("SELECT count(*),sum(bytes) FROM nodes").fetchone()[:], (130, 130))
        self.index.command(self.token, "analyze")
        self.drive(lambda: not self.index.activity.requested(self.token))
        self.assertEqual(len(self.jobs(".")), 1)  # failed certification cannot form a replay loop

        # The watcher subsequently loses its buffer. An actual edit at a new
        # scoped USN checkpoint permits one new user-requested verification.
        watch.changes = lambda: None
        changed = self.root / "0"
        changed.write_bytes(b"two")
        later = file_index.usn.Cursor(58, 12)
        def read(root, after):
            hints = {(str(changed.stat().st_ino), str(root.stat().st_ino))} if after != later else set()
            return later, hints, True
        self.enterContext(patch.object(file_index.usn, "read", side_effect=read))
        self.index.checked[self.token] = 0
        self.drive(lambda: len(self.jobs(".")) == 2)
        self.send(self.jobs(".")[-1], self.rows("."))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual(begin.call_count, 1)  # the edit itself causes only a shallow USN refresh
        watch.changes = set
        self.index.command(self.token, "analyze")
        self.index.wake.clear()
        self.index.service(self.db, self.token)
        self.assertEqual(begin.call_count, 1)
        with patch.object(file_index, "COVERAGE_RETRY_SECONDS", 0):
            self.drive(lambda: len(self.jobs(".")) == 3)
        self.assertEqual(begin.call_count, 2)
        self.index.command(self.token, "analyze")
        self.index.wake.clear()
        self.send(self.jobs(".")[-1], self.rows("."))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual(len(self.jobs(".")), 3)

    def test_large_cold_and_warm_public_totals_after_two_aliases_change(self):
        from marvin.system import index_snapshot_visibility as evidence

        for directory in ("left", "right"):
            (self.root / directory).mkdir()
            for i in range(66):
                (self.root / directory / str(i)).write_bytes(b"x")
        edit = self.root / "left" / "0"
        alias = self.root / "right" / "alias"
        os.link(edit, alias)
        cursor = file_index.usn.Cursor(58, 10)
        notices = set()
        windows = self.enterContext(patch.object(file_index, "os", wraps=os))
        windows.name = "nt"
        self.enterContext(patch("marvin.system.native_directory_scan.native_available", return_value=True))
        self.enterContext(patch.object(evidence, "_principal", return_value=(1, 2, 3)))
        guid = self.scope.volumes.setdefault(self.token, "fixture-volume")
        self.enterContext(patch.object(evidence, "volume_guid", return_value=guid))
        self.enterContext(patch.object(file_index.usn, "tail", side_effect=lambda root: cursor))
        self.enterContext(patch.object(file_index.FileIndex, "change_source", side_effect=lambda root: (cursor, None)))
        self.enterContext(patch.object(self.index, "change_source", side_effect=lambda root: (cursor, None)))
        self.enterContext(patch.object(file_index, "link_sizes", side_effect=lambda scope, token, path, fid:
                                      ((self.root / path).stat().st_size, None)))

        def read(root, after):
            changes = {(str(edit.stat().st_ino), str(edit.parent.stat().st_ino))} if after != cursor else set()
            return cursor, changes, True

        def collect(guard):
            guard.notices.update(dict.fromkeys(notices))
            guard.sequence += len(notices)
            notices.clear()

        def arm(scope, token, epoch, database):
            return evidence.AggregateWatch(scope, token, epoch, evidence._binding(scope, token),
                                           SimpleNamespace(close=lambda: None), database)

        self.enterContext(patch.object(file_index.usn, "read", side_effect=read))
        self.enterContext(patch.object(evidence.AggregateWatch, "_collect", collect))
        self.enterContext(patch.object(evidence, "start_aggregate_watch", side_effect=arm))
        def scan():
            nonlocal cursor
            sent = set()
            while True:
                self.drive(lambda: bool(set(self.reader.jobs) - sent)
                           or self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
                waiting = set(self.reader.jobs) - sent
                if not waiting:
                    break
                for job in sorted(waiting):
                    folder = self.reader.jobs[job]
                    self.send(job, self.rows(folder))
                    sent.add(job)
                    if folder == "left" and cursor.position == 10:
                        edit.write_bytes(b"updated")
                        # A live Windows subtree may deliver >128 distinct names
                        # together. Every one remains available in the original
                        # watcher, including names beyond the first writer slice.
                        notices.update(str(p.relative_to(self.root)) for parent in ("left", "right")
                                       for p in (self.root / parent).iterdir())
                        cursor = file_index.usn.Cursor(58, 11)
        scan()
        ready = self.index.report(self.token, 24)
        self.assertEqual((ready["state"], ready["file_count"], ready["directory_count"], ready["logical_bytes"]),
                         ("ready", 133, 2, 145))
        self.assertEqual({x["path"]: x["bytes"] for x in ready["folders"]}, {"left": 72, "right": 73})
        self.assertEqual(len(self.jobs(".")), 1)
        self.index.detach(self.token)
        self.index = file_index.FileIndex(self.index.module)
        self.addCleanup(self.index.detach, self.token)
        self.index.database_ready.set()
        self.reader.jobs.clear()
        scan()
        warm = self.index.report(self.token, 24)
        self.assertFalse(self.reader.jobs)
        self.assertIsNone(warm["logical_bytes"])
        self.index.command(self.token, "analyze")
        self.index.wake.clear()
        scan()
        restored = self.index.report(self.token, 24)
        self.assertEqual((restored["file_count"], restored["logical_bytes"], restored["folders"]),
                         (133, 145, ready["folders"]))
        self.index.command(self.token, "pause")
        self.index.apply_commands(self.db)
        self.assertIsNone(self.index.report(self.token, 24)["logical_bytes"])
        self.index.command(self.token, "resume")
        self.index.apply_commands(self.db)
        self.reader.jobs.clear()
        self.index.wake.clear()
        scan()
        self.assertFalse(self.reader.jobs)
        self.index.command(self.token, "analyze")
        self.index.wake.clear()
        scan()
        self.assertEqual(self.index.report(self.token, 24)["logical_bytes"], 145)

    def test_repeated_true_visibility_gaps_retry_one_full_pass_keep_checkpoint(self):
        (self.root / "ordinary").write_bytes(b"retained")
        cursor = file_index.usn.Cursor(58, 10)
        self.enterContext(patch.object(self.index, "change_source", return_value=(cursor, None)))
        self.enterContext(patch.object(file_index.usn, "read", return_value=(cursor, set(), True)))
        windows = self.enterContext(patch.object(file_index, "os", wraps=os))
        windows.name = "nt"
        def arm(*args):
            return SimpleNamespace(changes=lambda: None, close=lambda: None, certify=lambda _fence: None)
        guard = self.enterContext(patch("marvin.system.index_snapshot_visibility.start_aggregate_watch", side_effect=arm))
        self.drive(lambda: self.jobs("."))
        self.index.checked[self.token] = 0
        self.send(self.jobs(".")[0], self.rows("."))
        self.drive(lambda: len(self.jobs(".")) == 2)
        self.index.checked[self.token] = 0
        self.send(self.jobs(".")[-1], self.rows("."))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual(guard.call_count, 2)
        self.assertEqual(len(self.jobs(".")), 2)
        self.assertEqual(self.db.execute("SELECT journal,position,processed FROM roots").fetchone()[:], ("58", 10, 2))
        self.assertEqual(self.index.report(self.token, 24)["logical_bytes"], len(b"retained"))

    def test_burst_after_certified_empty_scope_rearms_without_revisiting_names(self):
        from marvin.system import index_snapshot_visibility as evidence
        cursor = file_index.usn.Cursor(58, 10)
        windows = self.enterContext(patch.object(file_index, "os", wraps=os))
        windows.name = "nt"
        self.enterContext(patch.object(self.index, "change_source", return_value=(cursor, None)))
        self.enterContext(patch.object(evidence, "_principal", return_value=(1, 2, 3)))
        guid = self.scope.volumes.setdefault(self.token, "fixture-volume")
        self.enterContext(patch.object(evidence, "volume_guid", return_value=guid))
        self.enterContext(patch.object(file_index.usn, "tail", side_effect=lambda root: cursor))
        self.enterContext(patch.object(evidence.AggregateWatch, "_collect", lambda watch: None))
        watches = []
        def arm(scope, token, epoch, database):
            watch = evidence.AggregateWatch(scope, token, epoch, evidence._binding(scope, token),
                                            SimpleNamespace(close=lambda: None), database)
            watches.append(watch)
            return watch
        self.enterContext(patch.object(evidence, "start_aggregate_watch", side_effect=arm))
        def read(root, after):
            ids = {(str(batch.stat().st_ino), str(root.stat().st_ino))} if after != cursor else set()
            return cursor, ids, True
        self.enterContext(patch.object(file_index.usn, "read", side_effect=read))
        def ready():
            return self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready"
        self.drive(lambda: self.jobs("."))
        self.send(self.jobs(".")[-1], [])
        self.drive(ready)
        self.assertIn(self.token, self.index.certifications)
        batch = self.root / "batch"
        batch.mkdir()
        for i in range(500):
            (batch / f"{i}.txt").write_bytes(b"payload")
        watches[0].gap = True   # zero-byte completion from the old kernel buffer
        cursor = file_index.usn.Cursor(58, 11)
        self.index.checked[self.token] = 0
        self.drive(lambda: len(self.jobs(".")) == 2)
        self.send(self.jobs(".")[-1], self.rows("."))
        self.drive(lambda: self.jobs("batch"))
        rows = self.rows("batch")
        job = self.jobs("batch")[0]
        self.reader.pages.put(pipeline.Page(job, rows[:256], False, None, 1))
        self.send(job, rows[256:])
        self.drive(ready)
        report = self.index.report(self.token, 24)
        self.assertEqual((report["file_count"], report["directory_count"], report["logical_bytes"]), (500, 1, 3500))
        self.assertEqual(report["categories"], [{"category": "Документы", "count": 500, "bytes": 3500}])
        self.assertEqual(report["processed"], 501)
        self.assertEqual(self.db.execute("SELECT journal,position FROM roots").fetchone()[:], ("58", 11))
        self.assertEqual(len(watches), 2)

    def test_nested_changes_merge_into_a_future_deep_ticket(self):
        branch = self.root / "branch"
        (branch / "nested").mkdir(parents=True)
        self.drive(lambda: self.jobs("."))
        self.send(self.jobs(".")[0], self.rows("."))
        self.drive(lambda: self.jobs("branch"))
        before = self.rows("branch")
        changed = str(Path("branch") / "nested" / "deeper")
        (self.root / changed).mkdir()
        (self.root / changed / "item").write_bytes(b"new")
        def pending():
            return [row[:] for row in self.db.execute("SELECT path,serial,deep FROM pending ORDER BY rowid")]
        with self.db:
            index_store.queue(self.db, self.token, "sibling")
            changes = {"branch": True, str(Path(changed).parent): True, changed: True, "sibling": False}
            self.index.queue_changes(self.db, self.token, changes)
            self.assertEqual(pending(), [("branch", 2, 1), ("sibling", 1, 0)])
            self.index.queue_changes(self.db, self.token, changes)
            self.assertEqual(pending(), [("branch", 2, 1), ("sibling", 1, 0)])
            with patch.object(file_index, "Path", PureWindowsPath):
                self.index.queue_changes(self.db, self.token, {"Peer": True, "peer": True})
            self.assertEqual(pending()[-2:], [("Peer", 1, 1), ("peer", 1, 1)])
            self.db.execute("DELETE FROM pending WHERE path IN ('Peer','peer')")
            self.db.execute("DELETE FROM pending WHERE path='sibling'")
        self.send(self.jobs("branch")[0], before)
        sent = {self.jobs(".")[0], self.jobs("branch")[0]}
        while True:
            self.drive(lambda: bool(set(self.reader.jobs) - sent) or
                       self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
            new = set(self.reader.jobs) - sent
            if not new:
                break
            for job in new:
                self.send(job, self.rows(self.reader.jobs[job]))
                sent.add(job)
        self.assertEqual(len(self.jobs("branch")), 2)
        self.assertEqual(self.index.report(self.token, 24)["file_count"], 1)

    def test_shallow_parent_refresh_marks_only_new_branch_deep(self):
        (self.root / "existing").mkdir()
        self.drive(lambda: self.jobs("."))
        self.send(self.jobs(".")[0], self.rows("."))
        self.drive(lambda: self.jobs("existing"))
        self.send(self.jobs("existing")[0], [])
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        (self.root / "new" / "child").mkdir(parents=True)
        (self.root / "new" / "child" / "item").write_bytes(b"new")
        with self.db:
            self.index.queue_changes(self.db, self.token, {".": False})
        self.drive(lambda: len(self.jobs(".")) == 2)
        self.send(self.jobs(".")[-1], self.rows("."))
        self.drive(lambda: self.jobs("new"))
        self.assertEqual(self.db.execute("SELECT path,deep FROM pending").fetchone()[:], ("new", 1))
        self.send(self.jobs("new")[0], self.rows("new"))
        child = str(Path("new") / "child")
        self.drive(lambda: self.jobs(child))
        self.send(self.jobs(child)[0], self.rows(child))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual(len(self.jobs("existing")), 1)
        self.assertEqual(self.index.report(self.token, 24)["logical_bytes"], 3)

    def test_denied_leaf_at_root_preserves_siblings_and_marks_partial(self):
        for name, data in (("one", b"first"), ("two", b"second"), ("denied", b"private")):
            (self.root / name).write_bytes(data)
        self.drive(lambda: self.jobs("."))
        allowed = [row for row in self.rows(".") if row[0] != "denied"]
        self.send(self.jobs(".")[0], allowed, skipped=1)
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "partial")
        self.assertEqual(dict(self.db.execute("SELECT path,bytes FROM nodes")), {"one": 5, "two": 6})
        self.assertEqual(self.db.execute("SELECT path FROM inaccessible").fetchone()[0], ".")
        view = self.index.report(self.token, 24)
        self.assertEqual((view["state"], view["skipped"], view["file_count"]), ("partial", 1, None))
        self.assertEqual({item["path"] for item in view["files"]}, {"one", "two"})
        self.assertIsNotNone(view["ordinary"]["durable_seconds"])

    def test_child_rejected_at_native_admission_does_not_offline_the_scope(self):
        for folder in ("denied", "allowed"):
            (self.root / folder).mkdir()
            (self.root / folder / "item").write_text(folder)
        normal_submit = self.reader.submit

        def admit(job, relative, fid):
            if relative == "denied":
                raise PermissionError("fixture child access denied")
            return normal_submit(job, relative, fid)

        self.enterContext(patch.object(self.reader, "submit", side_effect=admit))
        self.drive(lambda: self.jobs("."))
        self.send(self.jobs(".")[0], self.rows("."))
        self.drive(lambda: self.jobs("allowed"))
        self.send(self.jobs("allowed")[0], self.rows("allowed"))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "partial")
        self.assertEqual(self.db.execute("SELECT path FROM inaccessible").fetchone()[0], "denied")
        self.assertEqual(self.db.execute("SELECT path FROM nodes WHERE directory=0").fetchone()[0],
                         str(Path("allowed/item")))
        self.assertFalse(self.index.failures)

    def test_deleted_reused_ticket_rejects_old_page_and_preserves_sibling(self):
        for folder in ("alpha", "beta"):
            (self.root / folder).mkdir()
            (self.root / folder / "old.txt").write_text(folder)
        self.drive(lambda: self.jobs("."))
        self.send(self.jobs(".")[0], self.rows("."))
        self.drive(lambda: self.jobs("alpha") and self.jobs("beta"))
        old, other = self.jobs("alpha")[0], self.jobs("beta")[0]
        stale = self.rows("alpha")
        (self.root / "alpha" / "old.txt").rename(self.root / "alpha" / "new.txt")
        with self.db:
            rowid, serial, deep, deep_serial = self.db.execute(
                "SELECT rowid,serial,deep,deep_serial FROM pending WHERE path='alpha'"
            ).fetchone()
            self.db.execute("DELETE FROM pending WHERE path='alpha'")
            self.db.execute("INSERT INTO pending(rowid,scope,path,serial,deep,deep_serial) VALUES(?,?,?,?,?,?)",
                            (rowid, self.token, "alpha", serial, deep, deep_serial))
        self.send(other, self.rows("beta"))
        self.send(old, stale)
        self.drive(lambda: len(self.jobs("alpha")) == 2)
        self.assertFalse(self.db.execute("SELECT 1 FROM nodes WHERE path=?", (str(Path("alpha/old.txt")),)).fetchone())
        self.send(self.jobs("alpha")[-1], self.rows("alpha"))
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual({r[0] for r in self.db.execute("SELECT path FROM nodes WHERE directory=0")},
                         {str(Path("alpha/new.txt")), str(Path("beta/old.txt"))})
        self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0], 0)

    def test_public_branch_sizes_precede_writer_consumption_of_authorized_pages(self):
        for folder, size in (("books", 40), ("media", 70)):
            path = self.root / folder
            path.mkdir()
            for name in ("first", "second"):
                (path / name).write_bytes(b"x" * size)
        self.drive(lambda: self.jobs("."))
        self.send(self.jobs(".")[0], self.rows("."))
        self.drive(lambda: self.jobs("books") and self.jobs("media"))
        measured = set()
        arrived = threading.Event()
        observe = self.index.analytics.observe
        def observed(token, epoch, ticket, folder, *args, **kwargs):
            observe(token, epoch, ticket, folder, *args, **kwargs)
            measured.add(folder)
            if measured == {"books", "media"}:
                arrived.set()
        with patch.object(self.index.analytics, "observe", side_effect=observed):
            for folder in ("books", "media"):
                self.send(self.jobs(folder)[0], self.rows(folder))
            self.assertTrue(arrived.wait(3))
        # The real native-page consumer ran. The SQLite owner has taken no
        # additional turn since dispatch and still has no committed file row.
        view = self.index.report(self.token, 24)
        self.assertEqual(self.db.execute("SELECT count(*) FROM nodes WHERE directory=0").fetchone()[0], 0)
        self.assertEqual(view["live_folders"], [
            dict(path="media", logical_bytes=140, file_count=2, coverage="complete"),
            dict(path="books", logical_bytes=80, file_count=2, coverage="complete")])
        self.drive(lambda: self.db.execute("SELECT state FROM roots").fetchone()[0] == "ready")
        self.assertEqual(self.index.report(self.token,24)["logical_bytes"], 220)

    def test_backpressure_limits_native_pages_while_sql_writer_is_busy(self):
        seen = []
        reader = pipeline.DirectoryPipeline(self.scope, self.token, lambda: None, file_index.records,
                                            lambda *args: seen.append(args[2]), lambda: None, workers=2)
        self.addCleanup(reader.close)
        self.assertTrue(reader.submit(pipeline.Ticket(1, ".", 1, True, "1", -1, False)))
        for _ in range(100):
            self.reader.pages.put(pipeline.Page(1, [], False, 0, 1))
        deadline = time.monotonic() + 2
        while len(seen) < reader.pages.maxsize + 1 and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertEqual(seen, list(range(5)))  # 4 in mailbox, one blocked producer
        self.assertEqual(self.reader.polled, 5)
        self.assertIsNotNone(reader.poll())
        reader.close()
        self.assertFalse(reader.thread.is_alive())

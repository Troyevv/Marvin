"""Exercise the original-user scheduler, bounded page handoff and durable SQLite tickets."""

from contextlib import closing
from pathlib import Path
from queue import Empty, Queue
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
        self.assertEqual((view["state"], view["skipped"], view["file_count"]), ("partial", 1, 2))
        self.assertIsNotNone(view["ordinary"]["durable_seconds"])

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

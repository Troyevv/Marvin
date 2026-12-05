"""Replay committed prune pages and migrate a populated pre-95 profile."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

import pysqlite3 as sql

from marvin.system import index_store as store
from marvin.system.descriptor import INDEX_DATABASE


def metadata(name, fid, size=None, allocated=None):
    return (name, str(fid), size is None, size or 0, allocated, 11, 12, "docs", False)


class IndexStorage(unittest.TestCase):
    def setUp(self):
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.profile / "file-index.sqlite"

    def legacy(self):
        with closing(sql.connect(self.path)) as db, db:
            db.executescript(store.SCHEMA)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(f"PRAGMA application_id={INDEX_DATABASE[1]}")
            db.execute("PRAGMA user_version=1")
            db.execute("""INSERT INTO roots(scope,mechanism,state,journal,position,updated,
                skipped,processed,paused,error)
                VALUES('a','usn','unavailable','941',54321,1,2,7,1,'access_or_volume_unavailable')""")
            db.execute("INSERT INTO nodes VALUES('a','old','.','42',0,10,4096,11,12,'docs',0,99)")
            db.execute("INSERT INTO pending VALUES('a','.',5,0)")

    def test_migrate_previous_layout_preserves_cursor_aggregates_and_pause(self):
        self.legacy()
        with closing(store.open_index(self.path)) as db:
            current = db.execute("SELECT state,paused,reason,error,position,journal,processed FROM roots").fetchone()
            self.assertEqual(tuple(current), ("paused", 1, "manual_pause", None, 54321, "941", 7))
            self.assertEqual(db.execute("SELECT deep FROM pending").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        summary = store.status(self.path, "a")
        self.assertEqual((summary["file_count"], summary["logical_bytes"]), (1, 10))
        self.assertNotIn("files", summary)
        with closing(sql.connect(self.profile / "backups" / "before-v1" / self.path.name)) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(backup.execute("SELECT state,position FROM roots").fetchone(), ("unavailable", 54321))

    def test_trial_update_accepts_previous_layout_and_rejects_newer_source(self):
        from marvin.updates.transaction import duplicate_profile, migrate, UpdateError

        self.legacy()
        with tempfile.TemporaryDirectory() as work:
            stage = Path(work) / "stage"
            duplicate_profile(self.profile, stage)
            migrate(stage)
            self.assertEqual(store.status(stage / self.path.name, "a")["state"], "paused")
            with closing(sql.connect(self.path)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
                db.execute("PRAGMA user_version=3")
            with self.assertRaisesRegex(UpdateError, "Несовместимая"):
                duplicate_profile(self.profile, Path(work) / "future")
            with self.assertRaisesRegex(ValueError, "incompatible"):
                store.open_index(self.path)

    def test_sweep_is_bounded_replayable_and_keeps_other_links_and_scopes(self):
        with closing(store.open_index(self.path)) as db, db:
            for scope in ("a", "b"):
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES(?,'usn','ready')", (scope,))
                store.update(db, scope, ".", [metadata("old%_", 1), metadata("keep", 500, 7, 4096)], 1, True, False)
            folder = "old%_"
            store.update(db, "a", folder, [metadata("one", 8), metadata("other-link", 500, 7, 4096)], 1, True, False)
            nested = str(Path(folder) / "one")
            store.update(db, "a", nested, [metadata(f"{i:03}", i + 900, 1, None) for i in range(300)], 1, True, False)
            db.execute("INSERT INTO inaccessible VALUES('a',?)", (nested,))
            store.update(db, "a", ".", [metadata("keep", 500, 7, 4096)], 2, False, False)
            store.sweep(db, "a", ".", 2, True)
            self.assertEqual(db.execute("SELECT count(*) FROM nodes WHERE scope='a'").fetchone()[0], 304)

        with closing(store.open_index(self.path)) as db:
            # Walk the parent and first nested page, then interrupt mid-transaction.
            for _ in range(3):
                with db:
                    self.assertTrue(store.drain(db, "a", 4))
            count = db.execute("SELECT count(*) FROM nodes WHERE scope='a'").fetchone()[0]
            self.assertGreater(count, 280)
            with self.assertRaises(RuntimeError), db:
                self.assertTrue(store.drain(db, "a", 4))
                raise RuntimeError
            self.assertEqual(db.execute("SELECT count(*) FROM nodes WHERE scope='a'").fetchone()[0], count)

        with closing(store.open_index(self.path)) as db:
            while True:
                with db:
                    if not store.drain(db, "a", 4):
                        break
                    current = db.execute("SELECT count(*) FROM nodes WHERE scope='a'").fetchone()[0]
                    self.assertLessEqual(count - current, 4)
                    count = current
            self.assertFalse(db.execute("SELECT 1 FROM inaccessible WHERE scope='a'").fetchone())
            self.assertEqual([tuple(row) for row in db.execute("SELECT path,bytes FROM folders WHERE scope='a'")], [(".", 7)])
            self.assertEqual(db.execute("SELECT links FROM objects WHERE scope='a' AND fid='500'").fetchone()[0], 1)
        result = store.report(self.path, "a", 1)
        self.assertEqual(result["categories"], [dict(category="docs", bytes=7, count=1)])
        self.assertEqual(result["physical"], dict(bytes=4096, unknown=0))
        self.assertEqual(result["directory_count"], 0)
        self.assertEqual(store.status(self.path, "b")["directory_count"], 1)

    def test_replacement_at_same_name_keeps_new_file(self):
        with closing(store.open_index(self.path)) as db, db:
            db.execute("INSERT INTO roots(scope,mechanism,state) VALUES('a','usn','indexing')")
            store.update(db, "a", ".", [metadata("same", 2)], 1, True, False)
            store.update(db, "a", "same", [metadata("obsolete", 3, 9, 4096)], 1, True, False)
            store.update(db, "a", ".", [metadata("same", 9, 11, None)], 2, True, False)
            while store.drain(db, "a", 1):
                pass
            self.assertEqual(tuple(db.execute("SELECT path,bytes FROM nodes").fetchone()), ("same", 11))
        result = store.report(self.path, "a", 1)
        self.assertEqual(result["physical"], dict(bytes=0, unknown=1))
        self.assertEqual(result["folders"], [])
        self.assertEqual(result["categories"][0]["bytes"], 11)

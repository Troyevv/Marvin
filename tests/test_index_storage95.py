"""Replay committed prune pages and migrate a populated pre-95 profile."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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
            self.assertEqual(db.execute("SELECT deep FROM pending").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        summary = store.status(self.path, "a")
        self.assertEqual((summary["file_count"], summary["logical_bytes"]), (1, 10))
        self.assertNotIn("files", summary)
        with closing(sql.connect(self.profile / "backups" / "before-v1" / self.path.name)) as backup:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(backup.execute("SELECT state,position FROM roots").fetchone(), ("unavailable", 54321))

    def test_v1_skip_verification_preserves_frontier_and_only_reopens_leaf_candidates(self):
        self.legacy()
        with closing(sql.connect(self.path)) as db, db:
            db.execute("UPDATE roots SET processed=4900000,paused=0")
            db.executemany("INSERT INTO nodes VALUES('a',?,?,?,?,?,?,?,?,?,?,?)", [
                ("visited", ".", "91", 1, 0, None, 1, 1, "", 0, 11),
                ("empty", ".", "92", 1, 0, None, 1, 1, "", 0, 11),
                ("frontier", ".", "93", 1, 0, None, 1, 1, "", 0, 11),
                (str(Path("visited") / "kept"), "visited", "94", 0, 31, 4096, 1, 1, "docs", 0, 11),
            ])
            db.execute("INSERT INTO pending VALUES('a','frontier',9,1)")
        with closing(store.open_index(self.path)) as db:
            pending = {path: (serial, deep) for path, serial, deep in db.execute(
                "SELECT path,serial,deep FROM pending WHERE scope='a'"
            )}
            self.assertEqual(pending, {".": (5, 0), "empty": (1, 0), "frontier": (9, 1)})
            self.assertEqual(tuple(db.execute(
                "SELECT processed,journal,position,skipped FROM roots WHERE scope='a'"
            ).fetchone()), (4900000, "941", 54321, 2))
            self.assertEqual(store.status(self.path, "a")["logical_bytes"], 41)

    def test_v1_unusable_journal_requests_deep_root_and_keeps_pause(self):
        self.legacy()
        with closing(sql.connect(self.path)) as db, db:
            db.execute("UPDATE roots SET position=NULL,paused=1")
        with closing(store.open_index(self.path)) as db:
            self.assertEqual(tuple(db.execute("SELECT path,deep FROM pending").fetchone()), (".", 1))
            self.assertEqual(tuple(db.execute("SELECT paused,state FROM roots").fetchone()), (1, "paused"))

    def test_verified_replay_leaves_unchanged_nodes_and_tracks_missing_names(self):
        with closing(store.open_index(self.path)) as db, db:
            db.execute("INSERT INTO roots(scope,mechanism,state) VALUES('a','usn','indexing')")
            original = [metadata(f"file-{i}", i + 1, 3, 4096) for i in range(192)]
            store.update(db, "a", ".", original, -1, False, False)
            db.execute("UPDATE roots SET processed=4900000")
            start = db.total_changes
            self.assertTrue(store.update(db, "a", ".", original, -2, False, False, True))
            self.assertLess(db.total_changes - start, 10)
            self.assertEqual(list(map(tuple, db.execute("SELECT DISTINCT seen FROM nodes"))), [(-1,)])
            self.assertEqual(db.execute("SELECT processed FROM roots").fetchone()[0], 4900192)

            # Same cardinality alone cannot prove that all previous names were seen.
            replacement = [*original[:-1], metadata("new-name", 192, 12, 4096)]
            self.assertFalse(store.update(db, "a", ".", replacement, -3, False, False, True))
            store.sweep(db, "a", ".", -3, False)
            while store.drain(db, "a"):
                pass
            self.assertEqual(db.execute("SELECT count(*),sum(bytes) FROM nodes").fetchone()[:], (192, 585))
            self.assertIsNone(db.execute("SELECT 1 FROM nodes WHERE path='file-191'").fetchone())
            self.assertEqual(db.execute("SELECT bytes FROM space WHERE scope='a'").fetchone()[0], 192 * 4096)

    def test_multi_page_replay_has_no_seen_writes_across_the_eof_boundary(self):
        with closing(store.open_index(self.path)) as db, db:
            for size in (255, 256, 257, 1024):
                scope = str(size)
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES(?,'usn','indexing')", (scope,))
                rows = [metadata(f"f-{i:04}", i + 1, 2, 4096) for i in range(size)]
                store.update(db, scope, ".", rows, -1, False, False)
                comparison = store.DirectoryComparison() if size >= 256 else None
                before = db.total_changes
                for start in range(0, size + 1, 256):
                    page = rows[start:start+256]
                    covered = store.update(db, scope, ".", page, -2, False, False, len(page) < 256,
                                           comparison=comparison)
                self.assertTrue(covered, size)
                self.assertEqual(db.total_changes-before, size//256+1)
                self.assertEqual(db.execute("SELECT count(*) FROM nodes WHERE scope=? AND seen!=-1",
                                            (scope,)).fetchone()[0], 0)

    def test_multi_page_missing_duplicate_and_oversize_proofs_materialize_all_prior_pages(self):
        for kind in ("missing", "duplicate", "long", "budget"):
            with self.subTest(kind=kind), closing(store.open_index(self.path)) as db, db:
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES(?,'usn','indexing')", (kind,))
                base = [metadata(f"f-{i:03}", i+1, 1, 4096) for i in range(300)]
                store.update(db, kind, ".", base, -1, False, False)
                comp = store.DirectoryComparison()
                first, final = base[:256], base[256:]
                if kind == "missing":
                    final = [*final[:-1], metadata("replacement", 300, 8, 4096)]
                elif kind == "duplicate":
                    final = [first[0], *final, metadata(final[0][0],257,9,4096)]
                elif kind == "long":
                    comp.max_characters = sum(len(r[0]) for r in first) + 1
                else:
                    comp.max_names = 270
                self.assertFalse(store.update(db, kind, ".", first, -2, False, False, comparison=comp))
                self.assertFalse(store.update(db, kind, ".", final, -2, False, False, True, comparison=comp))
                store.sweep(db, kind, ".", -2, False)
                while store.drain(db, kind):
                    pass
                self.assertEqual(db.execute("SELECT count(*) FROM nodes WHERE scope=?", (kind,)).fetchone()[0],300)
                expected = 307 if kind == "missing" else 308 if kind == "duplicate" else 300
                self.assertEqual(db.execute("SELECT bytes FROM totals WHERE scope=?", (kind,)).fetchone()[0],expected)
                self.assertEqual(db.execute("SELECT count(*) FROM nodes WHERE scope=? AND seen IS NOT -2",
                                            (kind,)).fetchone()[0],0)

    def test_crash_after_deferred_page_retains_ticket_and_replays_current_names(self):
        base = [metadata(f"f-{i:03}", i+1, 3, 4096) for i in range(350)]
        with closing(store.open_index(self.path)) as db, db:
            db.execute("INSERT INTO roots(scope,mechanism,state,journal,position) VALUES('a','usn','indexing','4',90)")
            store.update(db, "a", ".", base, -1, False, False)
            store.queue(db, "a", ".")
            store.update(db, "a", ".", base[:256], -2, False, False,
                         comparison=store.DirectoryComparison())
        with closing(store.open_index(self.path)) as db, db:
            self.assertEqual(tuple(db.execute("SELECT path,serial FROM pending").fetchone()), (".",1))
            comp = store.DirectoryComparison()
            current = base[1:]
            self.assertFalse(store.update(db, "a", ".", current[:256], -3, False, False, comparison=comp))
            self.assertFalse(store.update(db, "a", ".", current[256:], -3, False, False, True, comparison=comp))
            store.sweep(db, "a", ".", -3, False)
            store.finish_directory(db, "a", ".", 1)
            while store.drain(db, "a"):
                pass
            self.assertEqual(tuple(db.execute("SELECT count,bytes FROM totals").fetchone()), (349,1047))
            self.assertEqual(tuple(db.execute("SELECT journal,position FROM roots").fetchone()),("4",90))
            self.assertFalse(db.execute("SELECT 1 FROM nodes WHERE path='f-000'").fetchone())

    def test_committed_work_gauges_and_visit_classes_survive_migration_and_rollback(self):
        self.legacy()
        with closing(store.open_index(self.path)) as db:
            original = store.status(self.path, "a")
            work = original["work"]
            self.assertEqual(original["processed"], 7)
            self.assertEqual(work["new_names"] + work["changed_names"] + work["unchanged_names"], 0)
            self.assertEqual(work["pending_deep"] + work["pending_shallow"], 1)
            self.assertTrue(work["checkpoint_present"])
            self.assertIsNotNone(work["since"])
            with db:
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES('b','reconcile','indexing')")
                store.queue(db, "b", "secret-peer", True)
                store.queue(db, "a", "extra")
                store.queue(db, "a", "extra", True)
                store.sweep(db, "a", "missing", None, False)
                db.execute("INSERT INTO inaccessible VALUES('a','missing')")
                store.update(db, "a", ".", [metadata("old", 42, 10, 4096), metadata("fresh", 88, 24, 96)],
                             -1, False, False)
                store.update(db, "a", ".", [metadata("fresh", 88, 35, 96)], -2, False, False)
            with self.assertRaises(RuntimeError), db:
                store.queue(db, "a", "aborted")
                store.update(db, "a", ".", [metadata("aborted", 18, 0, 0)], -3, False, False)
                raise RuntimeError("roll back the last batch")
            report = store.status(self.path, "a")
            self.assertEqual(report["processed"], 10)
            self.assertNotIn("secret-peer", str(report["work"]))
            self.assertEqual((report["work"]["new_names"], report["work"]["changed_names"],
                              report["work"]["unchanged_names"]), (1, 1, 1))
            self.assertEqual(report["work"]["pending_deep"], work["pending_deep"] + 1)
            self.assertEqual(report["work"]["pending_shallow"], work["pending_shallow"])
            self.assertEqual((report["work"]["sweeps_pending"], report["work"]["inaccessible_directories"]), (1, 1))
            with db:
                store.drain(db, "a")
                db.execute("DELETE FROM pending WHERE scope='a' AND path='extra'")
                db.execute("DELETE FROM inaccessible WHERE scope='a'")
        with closing(store.open_index(self.path)):
            final = store.status(self.path, "a")["work"]
            self.assertEqual(final["since"], work["since"])
            self.assertEqual((final["new_names"], final["changed_names"], final["unchanged_names"]), (1, 1, 1))
            self.assertEqual((final["pending_deep"], final["pending_shallow"]),
                             (work["pending_deep"], work["pending_shallow"]))
            self.assertEqual((final["sweeps_pending"], final["inaccessible_directories"]), (0, 0))
            self.assertEqual(store.status(self.path, "b")["work"]["pending_deep"], 1)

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

    def test_directory_generation_is_unique_across_restart_and_clock_rollback(self):
        with patch.object(store.time, "time_ns", return_value=111):
            with closing(store.open_index(self.path)) as db, db:
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES('a','usn','indexing')")
                first = store.next_generation(db, "a")
                store.update(db, "a", ".", [metadata("gone", 3, 7, 0)], first, True, False)
            with closing(store.open_index(self.path)) as db, db:
                second = store.next_generation(db, "a")
                self.assertLess(second, first)
                self.assertLess(first, 0)
                store.sweep(db, "a", ".", second, False)
                while store.drain(db, "a"):
                    pass
        self.assertEqual(store.status(self.path, "a")["file_count"], 0)

    def test_low_space_stops_growth_and_recovers_without_losing_index(self):
        with closing(store.open_index(self.path)) as db:
            with db:
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES('a','usn','ready')")
                store.update(db, "a", ".", [metadata("known", 1, 9, 4096)], 1, False, False)
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            page_size = db.execute("PRAGMA page_size").fetchone()[0]

            def budget(free):
                with patch.object(store.shutil, "disk_usage", return_value=SimpleNamespace(free=free)):
                    store.refresh_budget(db, self.path)
                return db.execute("PRAGMA max_page_count").fetchone()[0]

            self.assertEqual(budget(store.PROFILE_RESERVE_BYTES - 1), pages)
            more = [metadata(f"new-{i}", i + 5, 7, 4096) for i in range(500)]
            with self.assertRaises(sql.OperationalError) as failure, db:
                store.update(db, "a", ".", more, 2, False, False)
            self.assertEqual(failure.exception.sqlite_errorcode, sql.SQLITE_FULL)
            self.assertEqual(store.status(self.path, "a")["file_count"], 1)
            self.assertEqual(budget(store.PROFILE_RESERVE_BYTES + 512 * page_size), pages + 256)
            self.assertEqual(budget(100 * 1024**3), store.MAX_INDEX_BYTES // page_size)
            with db:
                store.update(db, "a", ".", more, 2, False, False)
            used = db.execute("PRAGMA page_count").fetchone()[0]
            with patch.object(store, "MAX_INDEX_BYTES", page_size):
                self.assertEqual(budget(100 * 1024**3), used)
            with patch.object(store.shutil, "disk_usage", side_effect=OSError()):
                store.refresh_budget(db, self.path)
            self.assertEqual(db.execute("PRAGMA max_page_count").fetchone()[0], used)
            self.assertEqual(store.status(self.path, "a")["file_count"], 501)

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
        # Before publication callers see progress only, even if a writer finishes
        # a reconciliation in the middle of a report request.
        self.assertNotIn("files", store.report(self.path, "a", 1))
        with closing(store.open_index(self.path)) as db, db:
            db.execute("UPDATE roots SET state='ready' WHERE scope='a'")
        result = store.report(self.path, "a", 1)
        self.assertEqual(result["physical"], dict(bytes=0, unknown=1))
        self.assertEqual(result["folders"], [])
        self.assertEqual(result["categories"][0]["bytes"], 11)

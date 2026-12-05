"""A helper suggestion only completes a real queue item with ordinary index semantics."""

from contextlib import closing, nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marvin.mcp.access import LocalAccess
from marvin.system import file_index, index_listing, index_store as store
from marvin.system.file_scope import FileScope


class ListingIntegration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        profile = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.scope = FileScope(profile)
        self.token = self.scope.select(self.root)
        self.access = LocalAccess()
        self.access.module("system", True)
        self.access.configure({"system_file_metadata"})
        self.epoch = self.access.generation("system_file_metadata")
        self.index = file_index.FileIndex(SimpleNamespace(
            jobs=SimpleNamespace(profile=profile), files=SimpleNamespace(scope=self.scope),
            state="running", probe=SimpleNamespace(access=self.access),
        ))
        self.db = self.enterContext(closing(store.open_index(self.index.path)))
        self.db.execute("INSERT INTO roots(scope,mechanism,state,journal,position,processed) VALUES(?,'usn','indexing','4',90,3)", (self.token,))
        self.folder = self.root / "docs"
        self.folder.mkdir()
        self.fid = str(self.folder.stat().st_ino)
        self.db.execute("INSERT INTO nodes(scope,path,parent,fid,directory,bytes) VALUES(?,'docs','.',?,1,0)",
                        (self.token, self.fid))
        store.queue(self.db, self.token, "docs", True)
        self.children = []
        self.rows = []
        for name, data in (("hello.txt", b"abc"), ("two.jpg", b"1234")):
            path = self.folder / name
            path.write_bytes(data)
            info = path.stat()
            self.children.append((name, str(info.st_ino), len(data), 4096, info.st_mtime_ns, info.st_mtime_ns))
            category = store.BY_EXT[path.suffix[1:]]
            self.rows.append((name, str(info.st_ino), False, len(data), 4096, info.st_mtime_ns, info.st_mtime_ns, category, False))
        self.baseline = (self.fid, *tuple(self.db.execute("SELECT rowid,serial,deep FROM pending").fetchone()))
        self.proof = ("4", self.baseline, self.fid, self.children, "4", 100, 120)
        self.scope.volumes[self.token] = "test volume"
        self.enterContext(patch.object(index_listing, "volume_guid", return_value="test volume"))
        self.enterContext(patch.object(index_listing.usn, "root_handle", return_value=nullcontext(object())))
        self.bounds = self.enterContext(patch.object(index_listing.usn, "bounds", return_value=(4, 40, 120)))
        self.db.commit()

    def apply(self, proof=None):
        return index_listing.apply_listing_hint(self.index, self.db, self.token, self.epoch, "docs", proof or self.proof)

    def test_initial_pending_leaf_is_filled_with_real_index_rows_and_forces_journal_check(self):
        # No original ticket for this first-pass directory. It was queued while
        # MFT streamed, after the launch snapshot and before the authoritative cut.
        self.proof = ("4", None, self.fid, self.children, "4", 100, None)
        class Suggestions:
            def take_listing(_, token, epoch, path):
                return self.proof if (token, epoch, path) == (self.token, self.epoch, "docs") else None
            def apply_empty(*_):
                pass
        self.index.accelerator = Suggestions()
        self.index.opened[self.token] = None
        self.index.checked[self.token] = 0
        with patch.object(self.index, "hints", return_value=True) as hints:
            with patch.object(file_index, "records", side_effect=AssertionError("fell back to enumeration")):
                self.assertTrue(self.index.advance(self.db, self.token, self.root, self.epoch))
            self.assertEqual(self.index.checked[self.token], 0)
            self.assertFalse(self.index.advance(self.db, self.token, self.root, self.epoch))
            self.assertEqual(hints.call_count, 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0], 0)
        self.assertEqual(tuple(self.db.execute("SELECT state,processed,work_new_names,journal,position FROM roots").fetchone()),
                         ("ready", 5, 2, "4", 90))
        self.assertEqual(dict(self.db.execute("SELECT category,bytes FROM totals")), {"Документы": 3, "Изображения": 4})
        self.assertEqual(self.db.execute("SELECT bytes FROM folders WHERE path='docs'").fetchone()[0], 7)
        self.assertEqual(tuple(self.db.execute("SELECT bytes,unknown FROM space").fetchone()), (8192, 0))

    def test_write_after_cut_is_replayed_before_ready(self):
        class Suggestions:
            def apply_empty(*_):
                pass
            def take_listing(_, *_args):
                proof, self.proof = self.proof, None
                return proof
        self.index.accelerator = Suggestions()
        self.index.opened[self.token] = None
        self.index.checked[self.token] = 0
        def read(_root, cursor):
            if cursor.position == 90 and self.proof:
                return cursor, set(), True
            if cursor.position == 90:
                return file_index.usn.Cursor(4, 180), {(self.children[0][1], self.fid)}, True
            return cursor, set(), True
        with patch.object(file_index.usn, "read", side_effect=read) as read_journal:
            self.assertTrue(self.index.advance(self.db, self.token, self.root, self.epoch))
            self.assertEqual(self.db.execute("SELECT state FROM roots").fetchone()[0], "indexing")
            (self.folder / "hello.txt").write_bytes(b"changed after certificate")
            self.assertTrue(self.index.advance(self.db, self.token, self.root, self.epoch))
            self.assertEqual(tuple(self.db.execute("SELECT state,position FROM roots").fetchone()), ("indexing",180))
            self.assertEqual(self.db.execute("SELECT bytes FROM nodes WHERE fid=?", (self.children[0][1],)).fetchone()[0],
                             len(b"changed after certificate"))
            self.assertFalse(self.index.advance(self.db, self.token, self.root, self.epoch))
            self.assertGreaterEqual(read_journal.call_count, 2)
        self.assertEqual(self.db.execute("SELECT state FROM roots").fetchone()[0], "ready")

    def test_existing_complete_match_is_retired_without_duplicate_growth_or_counts(self):
        store.update(self.db, self.token, "docs", self.rows, 1, False, False)
        self.assertTrue(self.apply())
        self.assertEqual(self.db.execute("SELECT sum(bytes) FROM totals").fetchone()[0], 7)
        self.assertEqual(self.db.execute("SELECT count(*) FROM growth").fetchone()[0], 0)
        self.assertEqual(tuple(self.db.execute("SELECT work_new_names,work_unchanged_names,position FROM roots").fetchone()),
                         (2, 2, 90))

    def test_journal_wrap_identity_and_cursor_fences(self):
        for bounds, saved, proof in [
            ((4, 91, 120), 90, self.proof), ((4, 40, 99), 90, self.proof),
            ((3, 40, 120), 90, self.proof), ((4, 40, 120), 102, self.proof),
            ((4, 40, 120), 90, (*self.proof[:4], "3", 100, 120)),
            ((4, 40, 120), 90, (*self.proof[:4], None, None, None)),
        ]:
            with self.subTest(bounds=bounds, saved=saved, proof=proof[4:]):
                self.db.execute("UPDATE roots SET position=?", (saved,))
                self.bounds.return_value = bounds
                self.assertFalse(self.apply(proof))
                self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0], 1)
                self.assertEqual(self.db.execute("SELECT count(*) FROM totals").fetchone()[0], 0)

    def test_uncovered_replaced_or_dirty_rows_preserve_ordinary_checkpoint(self):
        for query, args in [
            ("UPDATE roots SET paused=1", ()),
            ("UPDATE pending SET serial=serial+1", ()),
            ("UPDATE pending SET rowid=rowid+22", ()),
            ("UPDATE pending SET deep=0", ()),
            ("UPDATE nodes SET fid='wrong'", ()),
            ("INSERT INTO sweeps VALUES(?,'unrelated',NULL,'','')", (self.token,)),
            ("INSERT INTO inaccessible VALUES(?,?)", (self.token, str(Path("docs")/"old"))),
            ("INSERT INTO pending(scope,path) VALUES(?,?)", (self.token, str(Path("docs")/"old"))),
            ("INSERT INTO nodes(scope,parent,path,fid,directory,bytes,category) VALUES(?,'docs','uncovered','old',0,9,'old')", (self.token,)),
            ("INSERT INTO nodes(scope,parent,path,fid,directory,bytes,category) VALUES(?,'other','alias',?,0,9,'old')",
             (self.token, self.children[0][1])),
        ]:
            with self.subTest(query=query):
                self.db.execute("SAVEPOINT vector")
                self.db.execute(query, args)
                state = tuple(self.db.execute("SELECT processed,position FROM roots").fetchone())
                self.assertFalse(self.apply())
                self.assertEqual(tuple(self.db.execute("SELECT processed,position FROM roots").fetchone()), state)
                self.assertIsNotNone(self.db.execute("SELECT 1 FROM pending WHERE path='docs'").fetchone())
                self.db.execute("ROLLBACK TO vector")
                self.db.execute("RELEASE vector")

    def test_no_privileged_name_exclusion_replacement_or_lost_permission_may_apply(self):
        self.index.readers[self.token] = object()
        self.assertFalse(self.apply())
        self.index.readers.clear()
        self.index.commands.append((self.token, self.epoch, "pause"))
        self.assertFalse(self.apply())
        self.index.commands.clear()
        self.scope.protected.add(self.folder / "hello.txt")
        self.assertFalse(self.apply())
        self.scope.protected.clear()
        with patch.object(index_listing, "volume_guid", return_value="replacement"):
            self.assertFalse(self.apply())
        with patch.object(index_listing, "_check_metadata", side_effect=PermissionError):
            self.assertFalse(self.apply())
        alternate = (self.children[0][0], "999", *self.children[0][2:])
        self.assertFalse(self.apply((*self.proof[:3], [alternate, self.children[1]], *self.proof[4:])))
        os.link(self.folder/"two.jpg", self.root/"elsewhere")
        self.assertFalse(self.apply())
        self.assertEqual(self.db.execute("SELECT count(*) FROM totals").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0], 1)
        (self.root / "elsewhere").unlink()
        read = index_listing._check_metadata
        def revoke(path, directory, **kwargs):
            if not directory:
                self.access.set_grant("system_file_metadata", False)
            return read(path, directory, **kwargs)
        with (patch.object(index_listing, "_check_metadata", side_effect=revoke),
              self.assertRaisesRegex(ValueError, "permission_denied")):
            self.apply()
        self.assertEqual(self.db.execute("SELECT count(*) FROM pending").fetchone()[0], 1)

    def test_persisted_metadata_disagreement_is_left_to_normal_worker(self):
        store.update(self.db, self.token, "docs", self.rows, 1, False, False)
        self.db.execute("UPDATE nodes SET modified=3 WHERE parent='docs'")
        self.assertFalse(self.apply())
        self.assertEqual(tuple(self.db.execute("SELECT work_unchanged_names,position FROM roots").fetchone()), (0,90))
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM pending WHERE path='docs'").fetchone())

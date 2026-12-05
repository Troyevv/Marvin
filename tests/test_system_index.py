"""Operate the index on actual permitted directories, without an MCP client or visible window."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from marvin.system.file_index import FileIndex
from marvin.system.file_scope import FileScope
from marvin.mcp.access import LocalAccess


class FileIndexScenario(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        lab = self.enterContext(
            tempfile.TemporaryDirectory(dir=os.environ.get("MARVIN_TEST_NTFS_ROOT"))
        )
        self.root = Path(lab).resolve()
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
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
        self.index = FileIndex(self.module)
        self.addAsyncCleanup(self.index.stop)

    async def wait(self, check, token=None):
        end = time.monotonic() + 22
        result = {}
        while time.monotonic() < end:
            result = await asyncio.to_thread(self.index.report, token or self.token, 24)
            if check(result):
                return result
            await asyncio.sleep(0.08)
        self.fail(f"Timed out: {result}")

    @unittest.skipUnless(os.name == "nt" and os.environ.get("MARVIN_TEST_NTFS_ROOT"),
                         "An ordinary Windows account and the NTFS test volume are required")
    async def test_saved_usn_cursor_data_write_does_not_reenumerate_grandparent(self):
        from unittest.mock import patch
        from marvin.system import file_index

        parent = self.root / "project"
        folder = parent / "active"
        folder.mkdir(parents=True)
        leaf = folder / "changed.bin"
        leaf.write_bytes(b"a")
        aliases = self.root / "aliases"
        aliases.mkdir()
        os.link(leaf, aliases / "other.bin")
        self.index.start()
        initial = await self.wait(lambda r: r["state"] == "ready")
        self.assertEqual((initial["mechanism"], initial["file_count"]), ("usn", 2))
        await self.index.stop()

        # A closed runtime retains its real journal checkpoint and populated database.
        # Only an existing file changes. No synthetic journal page is injected here.
        with leaf.open("ab") as target:
            target.write(b"bc")
        enumerated = []
        update = file_index.store.update

        def track(db, token, directory, *args):
            enumerated.append(directory)
            return update(db, token, directory, *args)

        with patch.object(file_index.store, "update", track):
            self.index.start()
            restored = await self.wait(lambda r: r["state"] == "ready"
                                       and r["logical_bytes"] == 6)
            await self.index.stop()
        self.assertEqual((restored["file_count"], restored["directory_count"]), (2, 3))
        self.assertIn(str(folder.relative_to(self.root)), enumerated)
        self.assertIn(aliases.name, enumerated)
        self.assertNotIn(parent.name, enumerated)
        self.assertNotIn(".", enumerated)

    async def test_cached_categories_directory_growth_and_period_comparison(self):
        from unittest.mock import patch

        temp = self.root / "project" / "cache"
        temp.mkdir(parents=True)
        empty = self.root / "empty"
        empty.mkdir()
        old = temp / "old.tmp"
        old.write_bytes(b"012345")
        stamp = time.time() - 8 * 86400
        os.utime(old, (stamp, stamp))
        self.enterContext(patch.object(tempfile, "tempdir", str(temp)))
        self.index.start()
        initial = await self.wait(lambda r: r["state"] == "ready")
        self.assertEqual(
            initial["temporary_files"][0]["path"], str(old.relative_to(self.root))
        )
        self.assertEqual(initial["directory_count"], 3)
        self.assertEqual(initial["latest"]["used"], 6)
        await self.index.stop()
        # Open the previous index layout with populated rows and no directory counter.
        from contextlib import closing
        import pysqlite3 as sqlite

        with closing(sqlite.connect(self.index.path)) as db, db:
            db.execute("DROP TRIGGER count_directory")
            db.execute("DROP TRIGGER forget_directory")
            db.execute("ALTER TABLE roots DROP COLUMN directory_count")
        empty.rmdir()
        (temp / "fresh.tmp").write_bytes(b"extra")
        self.index.start()
        result = await self.wait(
            lambda r: r["state"] == "ready" and r["latest"]["used"] == 11
        )
        self.assertEqual(
            result["growth"][0], dict(path=str(temp.relative_to(self.root)), bytes=5)
        )
        self.assertEqual(result["directory_count"], 2)
        self.assertEqual(result["history"][0]["used"], 6)
        self.assertEqual(len(result["temporary_files"]), 1)
        self.assertGreater(result["latest"]["free"], 0)

    @unittest.skipUnless(os.name == "nt", "Real Windows notification API required")
    async def test_live_growth_delivers_once_after_committed_metadata(self):
        from unittest.mock import patch
        from marvin.system import file_index

        threshold = 65536
        self.enterContext(patch.object(file_index, "GROWTH_THRESHOLD", threshold))
        folder = self.root / "private"
        folder.mkdir()
        (folder / "initial.bin").write_bytes(b"a" * threshold)
        delivered = []

        def observe(token, epoch, delta, interval, members):
            self.assertIn(str(Path("private") / "additional.bin"), {witness[0] for witness in members})
            report = self.index.report(token, 24)
            delivered.append((delta, interval, report["latest"]["used"]))

        self.module.record_folder_growth = observe
        self.index.start()
        await self.wait(lambda r: r["state"] == "ready")
        self.assertFalse(delivered)
        (folder / "additional.bin").write_bytes(b"a" * threshold)
        await self.wait(lambda r: bool(delivered))
        self.assertEqual(delivered[0][0], threshold)
        self.assertEqual(delivered[0][2], threshold * 2)
        self.assertLessEqual(delivered[0][1], 300)
        (folder / "additional.bin").rename(self.root / "moved.bin")
        await self.wait(
            lambda r: (
                r["state"] == "ready"
                and any(v["path"] == "moved.bin" for v in r["files"])
            )
        )
        self.assertEqual(len(delivered), 1)

    async def test_real_hardlinks_offline_move_and_independent_revocation(self):
        nested = self.root / "nest"
        nested.mkdir()
        (nested / "one.bin").write_bytes(os.urandom(16384))
        os.link(nested / "one.bin", self.root / "another.bin")
        nested_id = self.scope.select(nested)
        self.index.start()
        report = await self.wait(lambda r: r["state"] == "ready")
        self.assertEqual(sum(r["bytes"] for r in report["categories"]), 32768)
        single = await self.wait(lambda r: r["state"] == "ready", nested_id)
        self.assertEqual(report["physical"], single["physical"])
        await self.index.stop()
        (nested / "one.bin").rename(nested / "second.bin")
        (nested / "second.bin").write_bytes(b"0123456789")
        self.index.start()

        def caught(r):
            return (
                r["state"] == "ready"
                and sum(v["bytes"] for v in r["categories"]) == 20
                and any(v["path"].endswith("second.bin") for v in r["files"])
            )

        report = await self.wait(caught)
        if os.name == "nt" and os.environ.get("MARVIN_TEST_NTFS_ROOT"):
            self.assertEqual(report["mechanism"], "usn")
        self.scope.revoke(self.token)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.index.report(self.token, 24)
        remaining = await self.wait(
            lambda r: r["state"] == "ready" and r["files"][0]["bytes"] == 10, nested_id
        )
        self.assertEqual([r["path"] for r in remaining["files"]], ["second.bin"])

    async def test_pause_resume_and_metadata_permission(self):
        (self.root / "first.txt").write_bytes(b"abc")
        self.index.start()
        await self.wait(lambda r: r["state"] == "ready")
        self.index.command(self.token, "pause")
        await self.wait(lambda r: r["state"] == "paused")
        (self.root / "more.txt").write_bytes(b"12345")
        self.index.command(self.token, "reconcile")
        await self.wait(lambda r: r["state"] == "ready" and len(r["files"]) == 2)
        self.access.set_grant("system_file_metadata", False)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.index.report(self.token, 24)

    @unittest.skipUnless(os.name == "nt", "Real Windows notification API required")
    async def test_notifications_and_offline_reconciliation_without_journal_access(
        self,
    ):
        from unittest.mock import patch
        from marvin.system import ntfs_journal

        with patch.object(ntfs_journal, "tail", side_effect=PermissionError()):
            leaf = self.root / "data.bin"
            leaf.write_bytes(b"abc")
            self.index.start()
            ready = await self.wait(lambda r: r["state"] == "ready")
            self.assertEqual(ready["mechanism"], "directory_changes")
            leaf.write_bytes(b"123456789")
            await self.wait(
                lambda r: r["state"] == "ready" and r["files"][0]["bytes"] == 9
            )
            await self.index.stop()
            leaf.write_bytes(b"off")
            self.index.start()
            await self.wait(
                lambda r: r["state"] == "ready" and r["files"][0]["bytes"] == 3
            )
            await self.index.stop()

    async def test_recover_lost_journal_position_and_corrupt_index(self):
        import pysqlite3 as sql

        leaf = self.root / "counter.txt"
        leaf.write_bytes(b"before")
        self.index.start()
        report = await self.wait(lambda r: r["state"] == "ready")
        await self.index.stop()
        if report["mechanism"] == "usn":
            from contextlib import closing

            with closing(sql.connect(self.index.path)) as db, db:
                db.execute("UPDATE roots SET position=-1")
            leaf.write_bytes(b"current")
            self.index.start()
            await self.wait(
                lambda r: r["state"] == "ready" and r["files"][0]["bytes"] == 7
            )
            await self.index.stop()
        self.index.path.write_bytes(b"deliberately damaged disposable index")
        leaf.write_bytes(b"restored!")
        self.index.start()
        recovered = await self.wait(
            lambda r: r["state"] == "ready" and r["files"][0]["bytes"] == 9
        )
        self.assertTrue(recovered["rebuilt_after_damage"])
        self.assertTrue(list(self.profile.glob("damaged-file-index-*")))

    @unittest.skipUnless(
        os.name == "nt" and os.environ.get("MARVIN_TEST_NTFS_ROOT"),
        "Requires a real disposable NTFS journal",
    )
    async def test_same_ntfs_journal_reconciles_restored_directory_acl(self):
        import win32security as security
        from marvin.system import ntfs_journal

        child = self.root / "restricted"
        child.mkdir()
        hidden = child / "ranked-name.bin"
        hidden.write_bytes(b"x" * 100)
        (self.root / "visible.bin").write_bytes(b"ok")
        self.index.start()
        initial = await self.wait(lambda v: v["state"] == "ready" and v["file_count"] == 2)
        self.assertEqual((initial["mechanism"], initial["skipped"]), ("usn", 0))
        journal = ntfs_journal.tail(self.root).journal

        flags = security.DACL_SECURITY_INFORMATION
        original = security.GetFileSecurity(str(child), flags).GetSecurityDescriptorDacl()
        try:
            security.SetNamedSecurityInfo(
                str(child), security.SE_FILE_OBJECT,
                flags | security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, security.ACL(), None,
            )
            with self.assertRaises(PermissionError):
                list(child.iterdir())
            # Returning a cached ranking also rechecks the actual session token.
            self.assertNotIn(hidden.name, str(self.index.report(self.token, 24)["files"]))
            self.index.command(self.token, "reconcile")
            partial = await self.wait(
                lambda v: v["state"] == "partial" and v["skipped"] == 1 and v["file_count"] == 1
            )
            self.assertEqual([r["path"] for r in partial["files"]], ["visible.bin"])
        finally:
            security.SetNamedSecurityInfo(
                str(child), security.SE_FILE_OBJECT, flags, None, None, original, None
            )
        self.index.command(self.token, "reconcile")
        ready = await self.wait(
            lambda v: v["state"] == "ready" and v["file_count"] == 2 and v["skipped"] == 0
        )
        self.assertEqual(ready["files"][0]["path"], str(hidden.relative_to(self.root)))
        self.assertEqual(ntfs_journal.tail(self.root).journal, journal)

    async def test_real_ntfs_incremental_burst(self):
        if not os.environ.get("MARVIN_TEST_NTFS_ROOT"):
            self.skipTest("Disposable NTFS benchmark volume required")
        import logging
        import runpy
        from contextlib import closing
        import pysqlite3

        probe = runpy.run_path(str(Path(__file__).with_name("index_ordinary_windows.py")))["ProofDiagnostics"]()
        logger = logging.getLogger("marvin.system.index_snapshot_visibility")
        old_level, old_propagate = logger.level, logger.propagate
        logger.addHandler(probe)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        self.addCleanup(setattr, logger, "propagate", old_propagate)
        self.addCleanup(logger.setLevel, old_level)
        self.addCleanup(logger.removeHandler, probe)
        def diagnostics(stage):
            data = probe.snapshot(self.index, self.token)
            with closing(pysqlite3.connect(self.index.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                data["durable"] = db.execute(
                    "SELECT state,processed,skipped,work_pending_deep,work_pending_shallow,work_sweeps_pending "
                    "FROM roots WHERE scope=?", (self.token,)
                ).fetchone()
            print("INDEX_BURST_PROOF", stage, json.dumps(data), flush=True)
        self.addCleanup(diagnostics, "final")
        self.index.start()
        before = await self.wait(lambda r: r["state"] == "ready")
        self.assertEqual(before["mechanism"], "usn")
        diagnostics("empty")
        start = time.perf_counter()
        folder = self.root / "batch"
        folder.mkdir()
        for i in range(500):
            (folder / f"{i}.txt").write_bytes(b"payload")
        report = await self.wait(
            lambda r: (
                r["state"] == "ready"
                and sum(c["count"] for c in r["categories"]) == 500
            )
        )
        updated = time.perf_counter()
        diagnostics("created")
        folder.rename(self.root / "renamed")
        for p in (self.root / "renamed").iterdir():
            p.unlink()
        await self.wait(lambda r: r["state"] == "ready" and not r["files"])
        print(
            "INDEX_BURST",
            json.dumps(
                dict(
                    files=500,
                    create_seconds=updated - start,
                    rename_delete_seconds=time.perf_counter() - updated,
                    bytes=report["physical"]["bytes"],
                    db_bytes=self.index.path.stat().st_size,
                )
            ),
            flush=True,
        )


class RevokedIndexCleanup(unittest.TestCase):
    def test_gc_is_bounded_restartable_and_does_not_touch_another_scope(self):
        from contextlib import closing
        from marvin.system import index_store

        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = profile / "file-index.sqlite"
        with closing(index_store.open_index(path)) as db, db:
            for scope in ("retired", "active"):
                db.execute("INSERT INTO roots(scope,mechanism,state) VALUES(?,'usn','ready')", (scope,))
                rows = [(f"{i}.txt", str(i), False, 10, 16, 0, 0, "Документы", False)
                        for i in range(1025)]
                index_store.update(db, scope, ".", rows, 1, False, False)
            index_store.revoke(db, "retired")
            remaining = db.execute("SELECT count(*) FROM nodes WHERE scope='retired'").fetchone()[0]
            self.assertGreater(remaining, 0)
            self.assertLess(remaining, len(rows))
        # A new worker uses the retained roots row even if the process stopped between pages.
        with closing(index_store.open_index(path)) as db:
            for _ in range(10):
                with db:
                    index_store.revoke(db, "retired")
                if not db.execute("SELECT 1 FROM roots WHERE scope='retired'").fetchone():
                    break
            else:
                self.fail("Garbage collection did not finish")
            for table in ("nodes", "objects", "totals", "folders", "space"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE scope='retired'").fetchone())
        active = index_store.report(path, "active", 24)
        self.assertEqual(active["categories"][0]["count"], 1025)
        self.assertEqual(active["physical"]["bytes"], 1025 * 16)

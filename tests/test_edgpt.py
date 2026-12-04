"""All journal, account and snapshot data in this suite are synthetic."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pysqlite3 as sql
from verify_edgpt_archive import verify

from marvin.core.jobs import Jobs
from marvin.core.modules import EventBus, Registry
from marvin.core.storage import SCHEMAS, Store
from marvin.edgpt.collector import SIDECARS, Collector, sidecar
from marvin.edgpt.journal import BATCH_ROWS, ingest_file, signature
from marvin.edgpt.replay import replay


def line(event, **values):
    return (
        json.dumps(dict(timestamp="2026-01-01T00:00:00Z", event=event, **values))
        + "\r\n"
    ).encode()


HEADER = line("Fileheader", gameversion="4.2", part=1)
FUTURE = line(
    "FutureEvent", SystemAddress=18446744073709551615, Unknown=["Игрок", None]
)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.folder = self.base / "Журналы"
        self.folder.mkdir()
        self.log = self.folder / "Journal.01.log"
        self.store = Store(self.base, "edgpt")
        self.addCleanup(self.store.close)
        self.collector = Collector(self.store, self.folder)

    def scan(self):
        while self.collector.tick(0):
            pass
        return self.store.run(self.collector.metrics)

    def rows(self, query):
        return self.store.run(lambda db: [tuple(row) for row in db.execute(query)])

    def test_copy_rename_truncate_diverge_replace_and_rotate(self):
        original = HEADER + FUTURE * 2
        self.log.write_bytes(original)
        self.assertEqual(self.scan()["records"], 3)
        shutil.copyfile(self.log, self.folder / "Journal.copy.log")
        self.log.rename(self.folder / "Journal.renamed.log")
        self.assertEqual(self.scan()["records"], 3)
        self.log.write_bytes(HEADER + FUTURE)
        self.assertEqual(self.scan()["records"], 3)
        self.log.write_bytes(HEADER + line("Distinct"))
        self.assertEqual(self.scan()["records"], 5)
        self.log.write_bytes(original + line("Docked"))
        self.assertEqual(self.scan()["records"], 6)
        replacement = self.folder / "new"
        replacement.write_bytes(original.replace(b"FutureEvent", b"Other_Event", 1))
        os.replace(replacement, self.log)
        self.assertEqual(self.scan()["records"], 9)
        (self.folder / "Journal.02.log").write_bytes(
            line("Fileheader", part=2) + FUTURE
        )
        metrics = self.scan()
        self.assertEqual((metrics["records"], metrics["generations"]), (11, 4))
        self.assertEqual(self.scan()["records"], 11)
        self.assertEqual(
            self.rows(
                "SELECT raw,position FROM raw_events WHERE generation=1 ORDER BY position"
            ),
            [
                (HEADER, 0),
                (FUTURE, len(HEADER)),
                (FUTURE, len(HEADER) + len(FUTURE)),
                (line("Docked"), len(original)),
            ],
        )

    def test_feed_and_rate_follow_committed_events(self):
        self.log.write_bytes(
            HEADER + b"bad\n" + b"".join(line(f"Test{i}") for i in range(7))
        )
        (self.folder / "Status.json").write_bytes(line("Status"))
        with patch("marvin.edgpt.collector.time.monotonic", return_value=100):
            self.collector = Collector(self.store, self.folder)
            metrics = self.scan()
        self.assertEqual(metrics["activity"], [])
        self.assertTrue(metrics["inventory_ready"])
        recent = metrics["recent_events"]
        self.assertEqual(
            [r["event"] for r in recent], [f"Test{i}" for i in range(6, 1, -1)]
        )
        self.assertEqual(metrics["last_event"], recent[0])
        self.assertEqual(
            set(recent[0]), {"seq", "event", "source_time", "observed_at", "filename"}
        )
        self.assertEqual({r["filename"] for r in recent}, {self.log.name})
        with patch("marvin.edgpt.collector.time.monotonic", return_value=102):
            self.assertEqual(self.scan()["activity"], [[-2, 0, 4]])
        shutil.copyfile(self.log, self.folder / "Journal.copy.log")
        with patch("marvin.edgpt.collector.time.monotonic", return_value=104):
            self.assertEqual(self.scan()["activity"], [[-4, -2, 4], [-2, 0, 0]])
        with patch("marvin.edgpt.collector.time.monotonic", return_value=120):
            self.assertEqual(self.scan()["activity"], [[-20, -18, 4], [-18, -16, 0]])
            self.collector = Collector(self.store, self.folder)
        with patch("marvin.edgpt.collector.time.monotonic", return_value=122):
            self.assertEqual(self.scan()["activity"], [[-2, 0, 0]])
        for t in range(123, 200):
            with patch("marvin.edgpt.collector.time.monotonic", return_value=t):
                samples = self.collector.activity_samples(8)
        self.assertEqual(
            (len(samples), samples[0], samples[-1]), (60, [-60, -59, 0], [-1, 0, 0])
        )

    def test_windows_path_and_handle_share_file_signature(self):
        self.log.write_bytes(HEADER)
        stat = self.log.stat()
        common = dict(
            st_dev=stat.st_dev,
            st_ino=stat.st_ino,
            st_mode=stat.st_mode,
            st_size=stat.st_size,
            st_mtime_ns=stat.st_mtime_ns,
            st_birthtime_ns=100,
        )
        with patch("marvin.edgpt.journal.os.name", "nt"):
            by_path = signature(SimpleNamespace(**common, st_ctime_ns=100))
            by_handle = signature(SimpleNamespace(**common, st_ctime_ns=250))
            self.assertEqual(by_path, by_handle)
            replacement = signature(
                SimpleNamespace(
                    **(common | {"st_ino": stat.st_ino + 1}), st_ctime_ns=250
                )
            )
            self.assertNotEqual(by_path, replacement)

    def test_acceptance_verifier_detects_changed_archive(self):
        self.log.write_bytes(HEADER + FUTURE + b"{")
        shutil.copyfile(self.log, self.folder / "Archive.log")
        self.scan()
        self.assertEqual(verify(self.folder, self.store.path), (2, 4, 2))
        self.log.write_bytes(HEADER + line("Mismatch"))
        with self.assertRaisesRegex(ValueError, "Расхождение"):
            verify(self.folder, self.store.path)

    def test_incomplete_corrupt_bytes_and_restart(self):
        invalid = b'{"broken":\xff}\n'
        self.log.write_bytes(HEADER + invalid + FUTURE[:-2])
        data = self.scan()
        self.assertEqual((data["damaged"], data["records"], data["pending"]), (1, 1, 1))
        self.assertEqual(
            self.rows("SELECT filename,position,raw FROM read_errors"),
            [(self.log.name, len(HEADER), invalid)],
        )
        self.collector = Collector(self.store, self.folder)
        self.assertEqual(self.scan()["records"], 1)
        with self.log.open("ab") as f:
            f.write(b"\r\n")
        self.assertEqual(self.scan()["pending"], 0)
        self.assertEqual(
            self.rows("SELECT raw FROM raw_events WHERE event='FutureEvent'"),
            [(FUTURE,)],
        )
        self.assertEqual(
            self.rows("SELECT offset FROM generations"), [(self.log.stat().st_size,)]
        )
        self.assertTrue(self.rows("SELECT * FROM observation_gaps"))

    def test_status_observation_does_not_refresh_old_game_event(self):
        from marvin.edgpt.module import EDGPT
        module = EDGPT(self.store, EventBus(), self.folder)
        module.state = "running"
        path = self.folder / "Status.json"
        path.write_bytes(line("Status"))
        module.metrics = self.scan()
        module.available, module.revision, module.last_observation = self.collector.status_health
        health = module.telemetry()
        self.assertTrue(health["source_time"].startswith("2026-01-01"))
        self.assertNotEqual(health["source_time"], health["observed_at"])
        self.assertIsNotNone(health["processed_at"])
        before = module.source_observation()
        module.metrics = self.scan()
        self.assertEqual(module.source_observation(), before)
        path.write_text('{"Flags":1}')
        module.metrics = self.scan()
        self.assertIsNone(module.source_observation()[2])

    def test_sidecars_retry_deduplicate_and_isolate(self):
        self.log.write_bytes(HEADER + line("NewCommander", FID="F-A") + FUTURE)
        for name in SIDECARS:
            (self.folder / name).write_bytes(line(name[:-5], Unknown=17))
        self.scan()
        status = self.folder / "Status.json"
        last = self.rows("SELECT latest FROM sidecars WHERE name='Status.json'")
        status.write_bytes(b'{"Flags"')
        with self.log.open("ab") as f:
            f.write(
                line("ClearSavedGame", FID="F-A")
                + line("NewCommander", FID="F-A")
                + FUTURE
                + line("Commander", FID="F-B")
                + FUTURE
            )
        for filename, version in [("02", "3.8.0"), ("03", "4.1 Beta")]:
            (self.folder / f"Journal.{filename}.log").write_bytes(
                line("Fileheader", gameversion=version)
                + line("Commander", FID="F-A")
                + FUTURE
            )
        self.scan()
        self.assertEqual(
            self.rows("SELECT latest FROM sidecars WHERE name='Status.json'"), last
        )
        self.assertNotEqual(
            self.rows("SELECT status FROM sidecars WHERE name='Status.json'"), [("ok",)]
        )
        # A Windows file can be rewritten at the same size within one timestamp tick.
        # Model its stable birth time on every OS so this cannot depend on runner speed.
        stamp = status.stat().st_mtime_ns
        with patch("marvin.edgpt.collector.signature", side_effect=lambda st: str(
            (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        )):
            for value in (18, 17):
                status.write_bytes(line("Status", Unknown=value))
                os.utime(status, ns=(stamp, stamp))
                self.scan()
        self.assertEqual(
            self.rows("SELECT count(*) FROM raw_snapshots"), [(len(SIDECARS) + 2,)]
        )
        self.assertEqual(
            self.rows("SELECT DISTINCT commander,session,epoch FROM raw_snapshots"),
            [(None, None, None)],
        )
        scopes = self.rows(
            "SELECT environment,commander,epoch,session FROM raw_events WHERE event='FutureEvent' ORDER BY seq"
        )
        self.assertEqual(len(set(scopes)), 5)
        self.assertEqual({s[0] for s in scopes}, {"live", "legacy", "test"})
        self.assertNotEqual(scopes[0][2], scopes[1][2])
        self.assertIsNone(scopes[-1][2])

    def test_replay_atomic_callback_and_late_history(self):
        self.log.write_bytes(HEADER + FUTURE * BATCH_ROWS)
        self.scan()
        self.store.run(
            lambda db: db.execute("CREATE TABLE derived(id INTEGER PRIMARY KEY)")
        )

        def apply(db, row):
            db.execute("INSERT INTO derived VALUES(?)", (row["seq"],))

        def fail(db, row):
            apply(db, row)
            raise ValueError("interrupted")

        with self.assertRaises(ValueError):
            replay(self.store, "test", 1, fail)
        self.assertEqual(self.rows("SELECT * FROM derived"), [])
        self.assertEqual(self.rows("SELECT * FROM replay_cursors"), [])
        self.assertEqual(replay(self.store, "test", 1, apply), BATCH_ROWS)
        self.assertEqual(replay(self.store, "test", 1, apply), 1)
        self.assertEqual(replay(self.store, "test", 1, apply), 0)
        (self.folder / "Journal.00.log").write_bytes(
            line("Fileheader", gameversion="3.8", part=3)
        )
        self.scan()
        self.assertEqual(replay(self.store, "test", 1, apply), 1)
        self.assertEqual(self.rows("SELECT max(id) FROM derived"), [(BATCH_ROWS + 2,)])

    def test_disk_full_and_busy_resume(self):
        self.log.write_bytes(HEADER)
        self.scan()
        with self.log.open("ab") as f:
            f.write(line("Large", value="A" * 60000))
        db = self.store.db
        db.execute(
            "PRAGMA max_page_count="
            + str(db.execute("PRAGMA page_count").fetchone()[0])
        )
        with self.assertRaises(sql.OperationalError) as full:
            self.scan()
        self.assertIn("full", str(full.exception))
        self.assertEqual(self.rows("SELECT offset FROM generations"), [(len(HEADER),)])
        db.execute("PRAGMA max_page_count=2147483646")
        db.execute("PRAGMA busy_timeout=1")
        blocker = sql.connect(str(self.store.path))
        try:
            blocker.execute("BEGIN IMMEDIATE")
            with self.assertRaisesRegex(sql.OperationalError, "locked"):
                self.scan()
        finally:
            blocker.close()
        self.assertEqual(self.scan()["records"], 2)
        self.assertEqual(
            self.rows("SELECT offset FROM generations"), [(self.log.stat().st_size,)]
        )

    def test_slow_sidecars_leave_time_for_journals(self):
        self.log.write_bytes(HEADER)
        clock = [1.0]

        def slow_snapshot(*args):
            clock[0] += 0.25
            return sidecar(*args)

        with (
            patch("marvin.edgpt.collector.sidecar", slow_snapshot),
            patch(
                "marvin.edgpt.collector.time.monotonic", side_effect=lambda: clock[0]
            ),
        ):
            self.collector.tick(1)
        self.assertEqual(self.rows("SELECT raw FROM raw_events"), [(HEADER,)])

    def test_live_rotation_during_history_and_bounded_pages(self):
        self.log.write_bytes(HEADER + FUTURE * (BATCH_ROWS * 5))
        clock = [10]
        with patch(
            "marvin.edgpt.collector.time.monotonic", side_effect=lambda: clock[0]
        ):
            scan = self.collector.scan()
            next(scan)
            self.assertEqual(
                self.rows("SELECT count(*) FROM raw_events"), [(BATCH_ROWS,)]
            )
            live = self.folder / "Journal.live.log"
            live.write_bytes(line("Fileheader", part=2) + line("LiveMarker"))
            timestamp = time.time_ns() + 1_000_000_000
            os.utime(live, ns=(timestamp, timestamp))
            clock[0] += 2
            next(scan)
            self.assertEqual(
                self.rows("SELECT seq FROM raw_events WHERE event='LiveMarker'"),
                [(BATCH_ROWS + 2,)],
            )
            list(scan)
        self.assertEqual(self.scan()["records"], BATCH_ROWS * 5 + 3)

    def test_resource_limit_and_unreadable_rollback(self):
        self.log.write_bytes(HEADER + line("Large", value="x" * 1000) + FUTURE)
        with patch("marvin.edgpt.journal.MAX_RECORD", 512):
            info = self.scan()
        self.assertIn("превышает", info["error"])
        self.assertEqual(self.rows("SELECT offset FROM generations"), [(len(HEADER),)])
        self.assertEqual(self.scan()["records"], 3)
        self.assertEqual(
            self.rows(
                "SELECT count(*) FROM source_diagnostics WHERE resolved_at IS NULL"
            ),
            [(0,)],
        )
        bad = self.base / "bad.sqlite"
        bad.write_bytes(b"broken synthetic backup")
        with self.assertRaises(sql.DatabaseError):
            self.store.restore(bad)
        self.store.verify()
        self.assertEqual(self.rows("SELECT count(*) FROM observations"), [(3,)])

    def test_renamed_archive_missing_directory_and_heartbeat(self):
        self.log.write_bytes(HEADER + FUTURE)
        (self.folder / "other.log").write_text("different application")
        status = self.folder / "Status.json"
        status.write_bytes(line("Status", Flags=4))
        self.scan()
        self.log.rename(self.folder / "Рейс.log")
        self.assertEqual(self.scan()["records"], 2)
        self.store.run(
            lambda db: db.execute(
                "UPDATE sidecars SET observed_at='2020-01-01T00:00:00+00:00'"
            )
        )
        self.scan()
        self.assertEqual(self.rows("SELECT count(*) FROM raw_snapshots"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM snapshot_heartbeats"), [(1,)])
        elsewhere = self.base / "elsewhere"
        self.folder.rename(elsewhere)
        self.assertTrue(self.scan()["error"])
        elsewhere.rename(self.folder)
        self.assertIsNone(self.scan()["error"])
        self.assertEqual(self.rows("SELECT count(*) FROM raw_events"), [(2,)])

    def test_crash_on_either_side_of_commit(self):
        self.log.write_bytes(HEADER + FUTURE * (BATCH_ROWS + 3))
        script = """
import os, sys
from pathlib import Path
from marvin.core.storage import Store
from marvin.edgpt.journal import ingest_file,commit_batch
s = Store(Path(sys.argv[1]),"edgpt")
run = s.run
def crash(fn,*args):
    if fn is commit_batch:
        if sys.argv[3]=="before":
            def fail(db):
                fn(db,*args)
                os._exit(91)
            run(fail)
        run(fn,*args)
        os._exit(92)
    return run(fn,*args)
s.run=crash
list(ingest_file(s,1,Path(sys.argv[2])))
"""
        for phase, expected, count in [("before", 91, 0), ("after", 92, BATCH_ROWS)]:
            child = subprocess.run(
                [sys.executable, "-c", script, str(self.base), str(self.log), phase],
                check=False,
                timeout=20,
            )
            self.assertEqual(child.returncode, expected)
            self.assertEqual(self.rows("SELECT count(*) FROM observations"), [(count,)])
        self.assertEqual(self.scan()["records"], BATCH_ROWS + 4)
        self.assertEqual(
            self.rows("SELECT offset FROM generations"), [(self.log.stat().st_size,)]
        )

    def test_v1_migration_wal_backup_restore_and_continue(self):
        folder = self.base / "old"
        folder.mkdir()
        path = folder / "edgpt.sqlite"
        db = sql.connect(str(path))
        ident, migrations = SCHEMAS["edgpt"]
        db.execute(migrations[0][0])
        db.execute("INSERT INTO source_health VALUES ('Status.json',1,1,1,'old',1)")
        db.execute(f"PRAGMA application_id={ident}")
        db.execute("PRAGMA user_version=1")
        db.commit()
        db.close()
        migrated = Store(folder, "edgpt")
        self.addCleanup(migrated.close)
        self.assertEqual(
            migrated.db.execute("SELECT observed FROM source_health").fetchone()[0],
            "old",
        )
        self.assertTrue((folder / "backups/before-v1/edgpt.sqlite").is_file())
        self.log.write_bytes(HEADER + FUTURE * (BATCH_ROWS + 1))
        source = Collector(migrated, self.folder).source
        stream = ingest_file(migrated, source, self.log)
        next(stream)
        dest = self.base / "online.sqlite"
        migrated.backup(dest)
        list(stream)
        migrated.restore(dest)
        migrated.verify()
        self.assertEqual(
            migrated.db.execute("SELECT count(*) FROM observations").fetchone()[0],
            BATCH_ROWS,
        )
        list(ingest_file(migrated, source, self.log))
        self.assertEqual(
            migrated.db.execute("SELECT count(*) FROM raw_events").fetchone()[0],
            BATCH_ROWS + 2,
        )

    def test_headless_lifecycle_and_task_manager(self):
        core = Store(self.base, "core")
        self.addCleanup(core.close)
        stores = {"edgpt": self.store, "core": core}
        jobs = Jobs(stores, self.base)
        with patch.dict(os.environ, {"ELITE_JOURNAL_DIR": str(self.folder)}):
            registry = Registry(stores, EventBus(), jobs=jobs)
        self.log.write_bytes(HEADER)

        async def run():
            module = registry.modules["edgpt"]
            module.settings["interval"] = 0.02

            async def wait_count(n):
                async with asyncio.timeout(5):
                    while module.metrics.get("records") != n:
                        await asyncio.sleep(0.01)

            await registry.change("edgpt", True)
            await wait_count(1)
            # Raw records are committed before directory reconciliation finishes.
            async with asyncio.timeout(5):
                while (task := jobs.get(module.metrics["import_id"]))["state"] == "running":
                    await asyncio.sleep(0.01)
            self.assertEqual(
                (task["kind"], task["checkpoint"], task["total"], task["state"]),
                ("edgpt_import", 1, 1, "succeeded"),
            )
            await registry.configure("edgpt", False)
            with self.log.open("ab") as f:
                f.write(FUTURE)
            self.assertEqual(self.rows("SELECT count(*) FROM raw_events"), [(1,)])
            await registry.configure("edgpt", True)
            await wait_count(2)
            other = self.base / "second"
            other.mkdir()
            shutil.copyfile(self.log, other / "Journal.copy.log")
            await registry.set_journal_folder(other)
            await wait_count(2)
            self.assertNotEqual(module.metrics["import_id"], task["id"])
            await registry.configure("edgpt", False)

        asyncio.run(run())

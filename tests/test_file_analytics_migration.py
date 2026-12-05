"""Profile-copy retirement, crash replay and updater inode preservation."""

from contextlib import closing
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import pysqlite3 as sql

from marvin.core.storage import SCHEMAS, Store
from marvin.system.descriptor import SYSTEM_SCHEMA
from marvin.system import file_analytics_migration as migration


# Published v1 core layout, frozen here so deleting the old index implementation
# cannot silently change this migration fixture into the new schema.
LEGACY = """
CREATE TABLE roots(scope TEXT PRIMARY KEY,mechanism TEXT,state TEXT,journal TEXT,position INTEGER);
CREATE TABLE nodes(scope TEXT,path TEXT,parent TEXT,fid TEXT,directory INTEGER,bytes INTEGER,allocated INTEGER,
 modified INTEGER,created INTEGER,category TEXT,temp INTEGER,seen INTEGER,PRIMARY KEY(scope,path)) WITHOUT ROWID;
CREATE TABLE pending(scope TEXT,path TEXT,serial INTEGER,deep INTEGER,PRIMARY KEY(scope,path));
CREATE TABLE objects(scope TEXT,fid TEXT,links INTEGER,allocated INTEGER,PRIMARY KEY(scope,fid)) WITHOUT ROWID;
CREATE TABLE totals(scope TEXT,category TEXT,bytes INTEGER,count INTEGER,PRIMARY KEY(scope,category)) WITHOUT ROWID;
CREATE TABLE folders(scope TEXT,path TEXT,bytes INTEGER,PRIMARY KEY(scope,path)) WITHOUT ROWID;
CREATE TABLE growth(scope TEXT,hour INTEGER,path TEXT,delta INTEGER,PRIMARY KEY(scope,hour,path)) WITHOUT ROWID;
CREATE TABLE trend(scope TEXT,hour INTEGER,used INTEGER,free INTEGER,PRIMARY KEY(scope,hour)) WITHOUT ROWID;
CREATE TABLE space(scope TEXT PRIMARY KEY,bytes INTEGER,unknown INTEGER);
"""


def contents(profile):
    return {str(path.relative_to(profile)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in profile.rglob("*") if path.is_file() and not path.name.endswith(("-shm", "-wal"))}


class FileAnalyticsMigration(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.donor = self.base / "donor"
        self.donor.mkdir()
        self.active = self.base / "active"
        # Until the parent integrates descriptor.py, use exactly its agreed next
        # migration. Once integrated this branch naturally uses the real schema.
        schema = SYSTEM_SCHEMA
        if not any("CREATE TABLE volume_space_history" in statement for step in schema[1] for statement in step):
            schema = (schema[0], (*schema[1], migration.FILE_ANALYTICS_MIGRATION))
        self.enterContext(patch.dict(SCHEMAS, system=schema))

    def legacy(self, version=2):
        with closing(sql.connect(self.donor / "file-index.sqlite")) as db, db:
            db.executescript(LEGACY)
            db.execute(f"PRAGMA application_id={migration.INDEX_DATABASE[1]}")
            db.execute(f"PRAGMA user_version={version}")
            db.execute("INSERT INTO roots VALUES('scope-a','usn','ready','journal-id',42)")
            db.execute("INSERT INTO nodes VALUES('scope-a','private/file','private','private-id',0,17,4096,1,2,'other',0,3)")
            db.execute("INSERT INTO pending VALUES('scope-a','private',7,1)")
            db.execute("INSERT INTO objects VALUES('scope-a','private-id',1,4096)")
            db.execute("INSERT INTO folders VALUES('scope-a','private',17)")
            db.execute("INSERT INTO totals VALUES('scope-a','other',17,1)")
            db.execute("INSERT INTO space VALUES('scope-a',4096,0)")
            db.execute("INSERT INTO trend VALUES('scope-a',100,17,100000)")
            # Nested values repeat ancestor contributions. 12 + (-3), not 12+12-3.
            db.executemany("INSERT INTO growth VALUES('scope-a',100,?,?)",
                           [("first", 12), ("first/nested", 12), ("second", -3)])
            if version >= 2:
                db.execute("CREATE TABLE latest(scope TEXT PRIMARY KEY,observed REAL,used INTEGER,free INTEGER)")
                db.execute("INSERT INTO latest VALUES('scope-a',361234.125,23,99999)")
                db.execute("CREATE TABLE sweeps(scope TEXT,path TEXT,generation INTEGER,history TEXT,cursor TEXT)")
                db.execute("CREATE TABLE inaccessible(scope TEXT,path TEXT)")
                db.execute("CREATE TABLE index_sample_proofs(scope TEXT,kind TEXT,hour INTEGER,items TEXT)")
                db.execute("INSERT INTO index_sample_proofs VALUES('scope-a','members',0,'private/file:private-id')")
        with closing(sql.connect(self.donor / "system.sqlite")) as db, db:
            for step in SYSTEM_SCHEMA[1][:8]:
                for statement in step:
                    db.execute(statement)
            db.execute(f"PRAGMA application_id={SYSTEM_SCHEMA[0]}")
            db.execute("PRAGMA user_version=8")
            db.execute("INSERT INTO file_scans VALUES('scan','scope-a','{\"logical_bytes\":17}')")
            db.execute("INSERT INTO file_entries VALUES('scan','private/file',17,NULL,'private-id')")
            db.execute("INSERT INTO file_scan_progress VALUES('running','scope-a',1)")
            db.execute("INSERT INTO monitor_settings VALUES('storage',1)")
            db.execute("INSERT INTO marker_recovery VALUES('approved','digest','A',7)")
            db.execute("INSERT INTO file_material(operation_id,ordinal,content,original) VALUES('approved',0,X'6162',X'6364')")
            db.execute("INSERT INTO file_replace_intent VALUES('approved',0,'staged','hash','stage-name')")
            db.execute("""INSERT INTO cleanup_targets(operation_id,ordinal,path,bytes,provider,identity,parent)
                       VALUES('approved',0,'selected/temporary',17,'temp','approved-id','parent-id')""")
            db.execute("INSERT INTO diagnostic_snapshots(id,category,info) VALUES('history','storage','retained-volume-history')")
        # Opaque Core data and configuration must not be touched by this owner.
        (self.donor / "core.sqlite").write_bytes(b"untouched core fixture")
        (self.donor / "settings.json").write_text('{"keep":true}')
        (self.donor / "access-policy.json").write_text('{"permission":"keep"}')
        (self.donor / "file-scopes.json").write_text('{"scope":"keep"}')
        backup = self.donor / "backups" / "before-v1"
        backup.mkdir(parents=True)
        shutil.copy2(self.donor / "file-index.sqlite", backup / "file-index.sqlite")
        shutil.copytree(self.donor, self.active)

    def store(self):
        return self.enterContext(closing(Store(self.active, "system", migration_backup=False)))

    def test_v1_and_v2_copy_retire_without_touching_donor_or_other_system_data(self):
        for version in (1, 2):
            with self.subTest(version=version):
                if self.active.exists():
                    shutil.rmtree(self.active)
                    shutil.rmtree(self.donor)
                    self.donor.mkdir()
                self.legacy(version)
                original = contents(self.donor)
                old_inode = (self.active / "file-index.sqlite").stat().st_ino
                self.assertEqual(migration.preflight_legacy_index(self.active), version)
                with closing(Store(self.active, "system", migration_backup=False)) as system:
                    result = migration.retire_legacy_index(system, self.active)
                    self.assertEqual(result, dict(state="retired", imported=3 if version == 2 else 2))
                    tables = {row[0] for row in system.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    self.assertFalse(tables & {"file_scans", "file_entries", "file_scan_progress"})
                    self.assertEqual(system.db.execute("SELECT * FROM monitor_settings").fetchone()[:], ("storage", 1))
                    self.assertEqual(system.db.execute("SELECT * FROM marker_recovery").fetchone()[:], ("approved", "digest", "A", 7))
                    self.assertEqual(system.db.execute("SELECT content,original FROM file_material").fetchone()[:], (b"ab", b"cd"))
                    self.assertEqual(system.db.execute("SELECT identity FROM cleanup_targets").fetchone()[0], "approved-id")
                    self.assertEqual(system.db.execute("SELECT original_hash FROM file_replace_intent").fetchone()[0], "hash")
                    self.assertEqual(system.db.execute("SELECT info FROM diagnostic_snapshots").fetchone()[0], "retained-volume-history")
                    self.assertEqual(system.db.execute("SELECT count(*) FROM volume_space_history").fetchone()[0], 0)
                self.assertEqual((self.active / "file-index.sqlite").stat().st_ino, old_inode)
                self.assertEqual(migration.preflight_legacy_index(self.active), 3)
                with closing(sql.connect(self.active / "file-index.sqlite")) as db:
                    self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [("retired_file_analytics",)])
                self.assertEqual(contents(self.donor), original)
                for name in ("core.sqlite", "settings.json", "access-policy.json", "file-scopes.json", "backups/before-v1/file-index.sqlite"):
                    self.assertEqual((self.active / name).read_bytes(), (self.donor / name).read_bytes())

    def test_legacy_meanings_and_hour_uncertainty_survive_without_paths_or_file_ids(self):
        self.legacy()
        system = self.store()
        migration.retire_legacy_index(system, self.active)
        samples = {row["kind"]: row for row in migration.legacy_samples(system.db, "scope-a")}
        self.assertEqual(samples["latest"]["observed_at"], 361234.125)
        self.assertEqual(samples["latest"]["logical_bytes"], 23)
        self.assertIsNone(samples["trend"]["observed_at"])
        self.assertEqual((samples["trend"]["interval_start"], samples["trend"]["interval_end"]), (360000, 363600))
        self.assertEqual(samples["growth"]["logical_delta"], 9)
        self.assertIn("excludes_root_files", samples["growth"]["quality"])
        for row in samples.values():
            self.assertIsNone(row["capacity"])
            self.assertIsNone(row["used"])
            self.assertIn("unverified", row["quality"])
        self.assertNotIn("private/file", repr(samples))
        self.assertNotIn("private-id", repr(samples))

    def test_crash_after_history_commit_replays_without_losing_or_duplicating_samples(self):
        self.legacy()
        system = self.store()
        with patch.object(migration, "_retire_connection", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                migration.retire_legacy_index(system, self.active)
        self.assertEqual(migration.preflight_legacy_index(self.active), 2)
        self.assertEqual(system.db.execute("SELECT count(*) FROM legacy_file_space_history").fetchone()[0], 3)
        migration.retire_legacy_index(system, self.active)
        self.assertEqual(migration.retire_legacy_index(system, self.active), dict(state="retired", imported=0))
        self.assertEqual(system.db.execute("SELECT count(*) FROM legacy_file_space_history").fetchone()[0], 3)

    def test_import_failure_rolls_back_and_preserves_entire_source(self):
        self.legacy()
        system = self.store()
        with closing(sql.connect(self.active / "file-index.sqlite")) as db, db:
            db.execute("UPDATE latest SET used=-1")
        before = (self.active / "file-index.sqlite").read_bytes()
        with self.assertRaisesRegex(ValueError, "invalid_legacy"):
            migration.retire_legacy_index(system, self.active)
        self.assertEqual(system.db.execute("SELECT count(*) FROM legacy_file_space_history").fetchone()[0], 0)
        self.assertEqual((self.active / "file-index.sqlite").read_bytes(), before)
        self.assertEqual(migration.preflight_legacy_index(self.active), 2)

    def test_interruption_inside_drop_transaction_restores_tree_and_allows_retry(self):
        self.legacy()
        system = self.store()

        def interrupted(db, version, count):
            db.execute("DROP TABLE nodes")
            db.execute("DROP TABLE pending")
            raise RuntimeError("interrupted during retirement")

        with patch.object(migration, "_retire_connection", side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError, "during retirement"):
                migration.retire_legacy_index(system, self.active)
        self.assertEqual(migration.preflight_legacy_index(self.active), 2)
        with closing(sql.connect(self.active / "file-index.sqlite")) as db:
            self.assertEqual(db.execute("SELECT path,fid FROM nodes").fetchall(), [("private/file", "private-id")])
            self.assertEqual(db.execute("SELECT path FROM pending").fetchall(), [("private",)])
        migration.retire_legacy_index(system, self.active)
        self.assertEqual(migration.preflight_legacy_index(self.active), 3)
        self.assertEqual(system.db.execute("SELECT count(*) FROM legacy_file_space_history").fetchone()[0], 3)

    def test_future_foreign_or_unknown_layout_fail_before_any_retirement(self):
        self.legacy()
        path = self.active / "file-index.sqlite"
        for statement in ("PRAGMA user_version=4", "PRAGMA application_id=12", "CREATE TABLE unknown_history(value TEXT)"):
            with self.subTest(statement=statement):
                shutil.copy2(self.donor / "file-index.sqlite", path)
                with closing(sql.connect(path)) as db, db:
                    db.execute(statement)
                before = contents(self.active)
                with self.assertRaisesRegex(ValueError, "incompatible"):
                    migration.preflight_legacy_index(self.active)
                with self.assertRaisesRegex(ValueError, "incompatible"):
                    migration.cleanup_retired_index(self.active)
                self.assertEqual(contents(self.active), before)

    def test_cleanup_removes_only_active_tombstone_after_stage_checks(self):
        from marvin.updates.transaction import database_files, require_databases, verify_stage

        self.legacy()
        self.assertFalse(migration.cleanup_retired_index(self.active))
        previous = database_files(self.active)
        original = {"file-index.sqlite": "old-digest", "system.sqlite": "old-digest"}
        system = self.store()
        migration.retire_legacy_index(system, self.active)
        verify_stage(self.active, original)
        require_databases(self.active, previous)
        self.assertTrue(migration.cleanup_retired_index(self.active))
        self.assertFalse(migration.cleanup_retired_index(self.active))
        self.assertTrue((self.active / "backups/before-v1/file-index.sqlite").is_file())
        self.assertTrue((self.donor / "file-index.sqlite").is_file())
        self.assertTrue((self.active / "system.sqlite").is_file())

    def test_missing_database_does_not_create_a_new_index(self):
        self.active.mkdir()
        system = self.store()
        self.assertIsNone(migration.preflight_legacy_index(self.active))
        self.assertIsNone(migration.retire_legacy_index(system, self.active))
        self.assertFalse(migration.cleanup_retired_index(self.active))
        self.assertFalse((self.active / "file-index.sqlite").exists())

    def test_updater_migrates_only_the_copy_and_old_profile_remains_rollback_ready(self):
        from marvin.updates.transaction import duplicate_profile, migrate, inventory, database_files, verify_stage, require_databases

        self.legacy()
        # Replace this test's opaque placeholders with a real, closed Core store
        # and absent/default configuration for the full updater entry point.
        for name in ("core.sqlite", "settings.json", "access-policy.json"):
            (self.donor / name).unlink()
        with closing(Store(self.donor, "core", migration_backup=False)) as core:
            core.run(lambda db: db.execute("INSERT INTO audit(at,event,object_id) VALUES('before','fixture','retained')"))
        shutil.rmtree(self.active)
        before = contents(self.donor)
        duplicate_profile(self.donor, self.active)
        original = inventory(self.donor)
        identities = database_files(self.active)
        migrate(self.active)
        verify_stage(self.active, original)
        require_databases(self.active, identities)
        self.assertEqual(migration.preflight_legacy_index(self.active), 3)
        self.assertEqual(migration.preflight_legacy_index(self.donor), 2)
        self.assertEqual(contents(self.donor), before)
        with closing(sql.connect(self.donor / "file-index.sqlite")) as db:
            self.assertEqual(db.execute("SELECT path,fid FROM nodes").fetchall(), [("private/file", "private-id")])

    def test_updater_future_index_preflight_does_not_migrate_other_stores(self):
        from marvin.updates.transaction import migrate

        self.legacy()
        with closing(sql.connect(self.active / "file-index.sqlite")) as db:
            db.execute("PRAGMA user_version=4")
        before = contents(self.active)
        with self.assertRaisesRegex(ValueError, "incompatible"):
            migrate(self.active)
        self.assertEqual(contents(self.active), before)

    def test_hardlinked_database_is_never_retired_in_place(self):
        self.legacy()
        (self.active / "alias.sqlite").hardlink_to(self.active / "file-index.sqlite")
        with self.assertRaisesRegex(ValueError, "independent"):
            migration.preflight_legacy_index(self.active)


if __name__ == "__main__":
    unittest.main()

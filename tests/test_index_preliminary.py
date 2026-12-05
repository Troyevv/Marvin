"""Exercise the public report path against live metadata, including changed permissions."""

from contextlib import closing, contextmanager, nullcontext
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import tempfile
from types import SimpleNamespace
from time import perf_counter, time
import unittest
from unittest.mock import patch

from marvin.mcp.access import LocalAccess
from marvin.system import directory_metadata, index_store, index_visibility
from marvin.system.file_index import FileIndex
from marvin.system.file_scope import FileScope


class PreliminaryIndexReport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        profile = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.scope = FileScope(profile)
        self.token = self.scope.select(self.root)
        self.access = LocalAccess()
        self.access.module("system", True)
        self.access.configure({"system_file_metadata"})
        self.index = FileIndex(SimpleNamespace(
            jobs=SimpleNamespace(profile=profile), files=SimpleNamespace(scope=self.scope),
            state="running", probe=SimpleNamespace(access=self.access),
        ))
        self.index.database_ready.set()
        self.index.validated[self.token] = self.access.generation("system_file_metadata")

    def populate(self, entries, state="indexing"):
        for relative, size in entries.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * size)
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("INSERT INTO roots(scope,state,mechanism) VALUES(?,?,'usn')", (self.token, state))
            for folder, _, _ in os.walk(self.root):
                relative = str(Path(folder).relative_to(self.root))
                batch = list(directory_metadata.records(self.scope, self.token, relative, lambda: None))
                index_store.update(db, self.token, relative, batch, 11, False, False)

    def read(self):
        return self.index.report(self.token, 24)

    def test_preliminary_group_membership_and_current_size(self):
        self.populate({"alpha/nested/a": 3, "alpha/b": 7, "beta/c": 5, "direct": 2})
        # The same authorized object changed length since indexing.
        (self.root / "alpha" / "b").write_bytes(b"updated live")
        result = self.read()
        self.assertEqual(result["state"], "indexing")
        self.assertFalse(result["files"])
        self.assertIsNone(result["logical_bytes"])
        evidence = result["preliminary"]
        self.assertEqual((evidence["coverage"], evidence["verified_files"], evidence["logical_bytes"]),
                         ("verified_sample", 4, 22))
        self.assertEqual(evidence["folders"], [
            {"path": "alpha", "bytes": 15}, {"path": "beta", "bytes": 5}, {"path": ".", "bytes": 2},
        ])
        self.assertEqual(evidence["files"][0], {"path": str(Path("alpha") / "b"), "bytes": 12})
        self.assertNotIn("_fid", json.dumps(result))

    def test_zero_is_observed_and_nothing_is_published_for_suspended_or_stale_grant(self):
        self.populate({"zero": 0})
        evidence = self.read()["preliminary"]
        self.assertEqual((evidence["logical_bytes"], evidence["verified_files"]), (0, 1))
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("UPDATE roots SET state='paused',paused=1")
        self.assertIsNone(self.read()["preliminary"])
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("UPDATE roots SET state='indexing',paused=0")
        self.index.validated.clear()
        self.assertIsNone(self.read()["preliminary"])
        self.scope.revoke(self.token)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.read()

    def test_producer_candidates_cannot_publish_stale_size_or_double_count(self):
        # Use the real grant and handle checks for each of the second source's hints.
        self.populate({"ordinary/cached": 8, "ordinary/second": 14})
        helper_only = self.root / "new" / "fresh"
        helper_only.parent.mkdir()
        helper_only.write_bytes(b"fresh")
        cached = self.root / "ordinary" / "cached"
        rows = [
            {"path": str(cached.relative_to(self.root)), "_fid": str(cached.stat().st_ino), "bytes": 85413},
            {"path": str(helper_only.relative_to(self.root)), "_fid": str(helper_only.stat().st_ino), "bytes": 92307},
            {"path": "absent", "_fid": "456", "bytes": 88423},
        ]
        self.index.analytics = SimpleNamespace(candidates=lambda *_: list(rows), folder_candidates=lambda *_: [],
                                               evidence=lambda *_: ())
        evidence = self.read()["preliminary"]
        self.assertEqual((evidence["verified_files"], evidence["logical_bytes"]), (3, 27))
        self.assertEqual(evidence["folders"], [{"path": "ordinary", "bytes": 22}, {"path": "new", "bytes": 5}])
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("UPDATE roots SET state='ready',updated=123.0")
        incomplete = self.read()
        self.assertEqual((incomplete["state"], incomplete["reason"]), ("partial", "ranking_changed"))
        self.assertIsNone(incomplete["logical_bytes"])
        helper_only.unlink()
        helper_only.parent.rmdir()
        ready = self.read()
        self.assertEqual(ready["state"], "ready")
        self.assertEqual(ready["logical_bytes"], 22)
        self.assertIsNone(ready["preliminary"])
        self.assertNotIn("fresh", json.dumps(ready))
        self.assertNotIn("85413", json.dumps(evidence))
        self.assertNotIn("absent", json.dumps(evidence))

    def test_missing_cached_identity_can_be_replaced_by_independent_current_hint(self):
        self.populate({"retained/a": 9, "new/name": 18921}, state="ready")
        target = self.root / "new" / "name"
        target.rename(self.root / "held")
        target.write_bytes(b"four")
        rows = [{"path": str(target.relative_to(self.root)), "_fid": str(target.stat().st_ino), "bytes": 19}]
        self.index.analytics = SimpleNamespace(candidates=lambda *_: list(rows), folder_candidates=lambda *_: [],
                                               evidence=lambda *_: ())
        result = self.read()
        self.assertEqual((result["state"], result["reason"]), ("partial", "ranking_changed"))
        self.assertEqual(result["preliminary"]["logical_bytes"], 13)
        self.assertEqual(result["preliminary"]["verified_files"], 2)
        self.assertEqual(result["files"][0]["path"], str(Path("retained") / "a"))
        self.assertIsNone(result["logical_bytes"])
        self.assertNotIn("18921", json.dumps(result))

    def test_historical_sums_require_current_access_to_original_contributors(self):
        self.populate({"docs/stays": 2, "docs/former": 13}, state="ready")
        hour = int(time() // 3600)
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("INSERT INTO trend VALUES(?,?,15,123)", (self.token, hour))
            db.execute("INSERT INTO latest VALUES(?,?,15,123)", (self.token, time()))
            index_store.record_sample(db, self.token, "trend", hour)
            index_store.record_sample(db, self.token, "latest", 0)
            (self.root / "docs" / "new").write_bytes(b"x" * 19)
            entries = list(directory_metadata.records(self.scope, self.token, "docs", lambda: None))
            index_store.update(db, self.token, "docs", entries, 12, False, True)
        initial = self.read()
        self.assertEqual(initial["logical_bytes"], 34)
        self.assertEqual((initial["latest"]["used"], initial["history"][0]["used"]), (15, 15))
        self.assertEqual(initial["growth"], [dict(path="docs", bytes=19)])

        (self.root / "docs" / "former").unlink()
        with closing(index_store.open_index(self.index.path)) as db, db:
            index_store.discard(db, self.token, str(Path("docs") / "former"), True)
            self.assertEqual(db.execute("SELECT delta FROM growth WHERE path='docs'").fetchone()[0], 6)
        current = self.read()
        self.assertEqual((current["state"], current["logical_bytes"]), ("ready", 21))
        self.assertIsNone(current["latest"])
        self.assertFalse(current["history"])
        self.assertFalse(current["growth"])
        self.assertNotIn("former", json.dumps(current))

    def test_legacy_history_kept_on_disk_without_upgrading_missing_provenance(self):
        self.populate({"docs/stays": 3}, state="ready")
        hour = int(time() // 3600)
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("INSERT INTO growth VALUES(?,?, 'docs',97123)", (self.token, hour))
            db.execute("INSERT INTO trend VALUES(?,?,97123,0)", (self.token, hour))
            db.execute("INSERT INTO latest VALUES(?,?,97123,0)", (self.token, time()))
            (self.root / "docs" / "stays").write_bytes(b"four")
            entries = list(directory_metadata.records(self.scope, self.token, "docs", lambda: None))
            index_store.update(db, self.token, "docs", entries, 12, False, True)
            self.assertIsNone(db.execute("SELECT items FROM index_sample_proofs WHERE kind='growth'").fetchone()[0])
            self.assertEqual(db.execute("SELECT delta FROM growth WHERE path='docs'").fetchone()[0], 97124)
        data = self.read()
        self.assertEqual(data["logical_bytes"], 4)
        self.assertFalse(data["growth"])
        self.assertFalse(data["history"])
        self.assertIsNone(data["latest"])
        self.assertNotIn("9712", json.dumps(data))

    def test_live_alert_window_requires_every_original_contributor_including_root_files(self):
        self.populate({"old": 3}, state="ready")
        epoch = self.index.permit(self.token)
        new = self.root / "new"
        with closing(index_store.open_index(self.index.path)) as db, db:
            self.index.growth_sample(db, self.token, epoch, 1, False)
            new.write_bytes(b"recently grown")
            batch = list(directory_metadata.records(self.scope, self.token, ".", lambda: None))
            index_store.update(db, self.token, ".", batch, 12, False, "live")
            with patch("marvin.system.file_index.GROWTH_THRESHOLD", 1):
                self.index.growth_sample(db, self.token, epoch, 2, True)
            _, delta, _, members = self.index.growth_alerts.pop(self.token)
            self.assertEqual(delta, 14)
            self.assertEqual([item[0] for item in members], ["new"])
            self.assertTrue(index_visibility.growth_witnesses_visible(self.scope, self.token, members))
            self.scope.protected.add(new)
            self.assertFalse(index_visibility.growth_witnesses_visible(self.scope, self.token, members))

            self.index.growth_sample(db, self.token, epoch, 400, False)
            index_store.folder_delta(db, self.token, ".", 7, "live", witnesses=None)
            index_store.folder_delta(db, self.token, ".", 2, "live", witnesses=members)
            with patch("marvin.system.file_index.GROWTH_THRESHOLD", 1):
                self.index.growth_sample(db, self.token, epoch, 401, True)
            self.assertNotIn(self.token, self.index.growth_alerts)

    def test_large_certification_invalidated_during_historical_member_check(self):
        self.populate({"old": 7}, state="ready")
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("INSERT INTO latest VALUES(?,?,7,9)", (self.token, time()))
            index_store.record_sample(db, self.token, "latest", 0)
            for n in range(129):
                (self.root / str(n)).touch()
            batch = list(directory_metadata.records(self.scope, self.token, ".", lambda: None))
            index_store.update(db, self.token, ".", batch, 12, False, False)
        current = True
        self.index.certifications[self.token] = SimpleNamespace(allows=lambda *_: current)
        original = index_visibility._visible_witness
        def change_security(*args):
            nonlocal current
            current = False
            return original(*args)
        with patch.object(index_visibility, "_visible_witness", side_effect=change_security) as verify:
            result = self.read()
        verify.assert_called_once()
        self.assertEqual(result["reason"], "aggregate_visibility_unverified")
        self.assertIsNone(result["logical_bytes"])
        self.assertIsNone(result["latest"])
        self.assertFalse(result["categories"])
        self.assertTrue(result["files"])

    def test_large_sample_requires_the_same_fully_authorized_members(self):
        self.populate({f"name-{n}": 2 for n in range(130)}, state="ready")
        hour = int(time() // 3600)
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("INSERT INTO latest VALUES(?,?,260,987)", (self.token, time()))
            db.execute("INSERT INTO trend VALUES(?,?,260,987)", (self.token, hour))
            index_store.record_sample(db, self.token, "latest", 0)
            index_store.record_sample(db, self.token, "trend", hour)
            index_store.expire_sample_proofs(db, self.token, hour - 24 * 30)
        self.assertIsNone(self.read()["latest"])
        self.index.certifications[self.token] = SimpleNamespace(allows=lambda *_: True)
        ready = self.read()
        self.assertEqual((ready["latest"]["used"], ready["history"][0]["used"]), (260, 260))

        with closing(index_store.open_index(self.index.path)) as db, db:
            # An older writer withdraws then reinserts a row without touching
            # this version's worker counters. Cardinality and byte counts match.
            row = db.execute("SELECT * FROM nodes WHERE scope=? AND path='name-7'", (self.token,)).fetchone()
            db.execute("DELETE FROM nodes WHERE scope=? AND path='name-7'", (self.token,))
            db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", tuple(row))
        changed = self.read()
        self.assertEqual(changed["logical_bytes"], 260)
        self.assertEqual(changed["reason"], "history_visibility_unverified")
        self.assertIsNone(changed["latest"])
        self.assertFalse(changed["history"])

        with closing(index_store.open_index(self.index.path)) as db, db:
            index_store.record_sample(db, self.token, "latest", 0)
            # A pre-provenance version overwrites latest without a replacement proof.
            db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,123,456)", (self.token, time()))
        self.assertIsNone(self.read()["latest"])
        self.scope.revoke(self.token)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.read()

    def test_completed_directory_scope_passes_its_committed_fence_to_certification(self):
        from marvin.system import index_snapshot_visibility as security
        from marvin.system.ntfs_journal import Cursor

        self.populate({f"nested/file-{n}": 2 for n in range(130)}, state="ready")
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("DELETE FROM pending WHERE scope=?", (self.token,))
            db.execute("UPDATE roots SET journal='17',position=84,updated=300 WHERE scope=?", (self.token,))
            # Construct the certificate exactly as the writer does after commit.
            row = db.execute("SELECT * FROM roots WHERE scope=?", (self.token,)).fetchone()
        epoch = self.index.permit(self.token)
        binding = (self.root, self.scope.identity_for(self.token), "ordinary-volume", "principal")
        guard = security.AggregateWatch(self.scope, self.token, epoch, binding, object(), self.index.path)
        self.index.authority_watches[self.token] = guard
        with (patch.object(security, "_binding", return_value=binding),
              patch.object(security, "volume_guid", return_value="ordinary-volume"),
              patch.object(security.ntfs_journal, "tail", return_value=Cursor(17, 84)),
              patch.object(guard, "_collect")):
            self.index.certify(self.token, row)
            ready = self.read()
            self.assertEqual((ready["state"], ready["reason"], ready["file_count"], ready["logical_bytes"]),
                             ("ready", None, 130, 260))
            self.assertIsNone(ready["work"]["journal_at_tail"])
            # A subsequent committed ticket invalidates the earlier certificate,
            # even before the SQLite state changes to indexing.
            with closing(index_store.open_index(self.index.path)) as db, db:
                index_store.queue(db, self.token, "nested")
            pending = self.read()
            self.assertEqual(pending["reason"], "aggregate_visibility_unverified")
            self.assertIsNone(pending["logical_bytes"])

    def test_replaced_file_contributes_no_old_or_new_bytes(self):
        self.populate({"secret/old": 15731, "present/file": 7}, state="ready")
        old = self.root / "secret" / "old"
        old.rename(self.root / "held")
        old.write_bytes(b"replacement")
        result = self.read()
        self.assertEqual((result["state"], result["reason"]), ("partial", "ranking_changed"))
        self.assertEqual(result["preliminary"]["folders"], [{"path": "present", "bytes": 7}])
        self.assertEqual(result["preliminary"]["logical_bytes"], 7)
        self.assertIsNone(result["logical_bytes"])
        self.assertIsNone(result["physical"])
        self.assertFalse(result["folders"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("15731", json.dumps(result))

    @contextmanager
    def deny_listing(self, folder):
        if os.name == "nt":
            import win32security as security

            flag = security.DACL_SECURITY_INFORMATION
            original = security.GetFileSecurity(str(folder), flag)
            security.SetNamedSecurityInfo(str(folder), security.SE_FILE_OBJECT,
                                          flag | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                          None, None, security.ACL(), None)
            try:
                yield
            finally:
                security.SetNamedSecurityInfo(str(folder), security.SE_FILE_OBJECT, flag,
                                              None, None, original.GetSecurityDescriptorDacl(), None)
        else:
            if os.geteuid() == 0:
                self.skipTest("Standard-account directory permissions required")
            previous = folder.stat().st_mode
            folder.chmod(0o111)
            try:
                yield
            finally:
                folder.chmod(previous)

    def test_unlistable_ancestor_never_contributes_names_or_bytes(self):
        self.populate({"hidden/inner/huge": 91823, "visible/review": 11}, state="ready")
        with self.deny_listing(self.root / "hidden"):
            result = self.read()
            self.assertEqual((result["state"], result["reason"]), ("partial", "ranking_changed"))
            self.assertEqual(result["preliminary"]["folders"], [{"path": "visible", "bytes": 11}])
            self.assertEqual(result["preliminary"]["verified_files"], 1)
            self.assertNotIn("hidden", json.dumps(result))
            self.assertNotIn("91823", json.dumps(result))
            self.assertIsNone(result["logical_bytes"])
            self.assertIsNone(result["work"])

    def test_partial_counts_only_currently_listable_scope_after_pruning_and_acl_restore(self):
        self.populate({"restricted/hidden.bin": 173, "visible.bin": 2}, state="ready")
        denied = self.root / "restricted"
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("DELETE FROM pending WHERE scope=?", (self.token,))
            db.execute("UPDATE roots SET journal='7',position=80 WHERE scope=?", (self.token,))
        self.assertEqual(self.read()["file_count"], 2)
        with self.deny_listing(denied):
            self.assertIsNone(self.read()["file_count"])
            with closing(index_store.open_index(self.index.path)) as db, db:
                # The child listing failed after its directory row was admitted.
                db.execute("INSERT INTO inaccessible VALUES(?,'restricted')", (self.token,))
                db.execute("UPDATE roots SET state='partial',skipped=1,reason='inaccessible_directories'")
            self.assertIsNone(self.read()["file_count"])  # retained, inaccessible descendant
            with closing(index_store.open_index(self.index.path)) as db, db:
                index_store.discard(db, self.token, str(Path("restricted") / "hidden.bin"), False)
            known = self.read()
            self.assertEqual((known["state"], known["reason"], known["file_count"], known["directory_count"],
                              known["logical_bytes"]), ("partial", "inaccessible_directories", 1, 0, 2))
            with closing(index_store.open_index(self.index.path)) as db, db:
                # Native parent EOF can instead omit the denied child entirely.
                index_store.discard(db, self.token, "restricted", False)
                while index_store.drain(db, self.token):
                    pass
                db.execute("INSERT OR IGNORE INTO inaccessible VALUES(?,'.')", (self.token,))
            partial = self.read()
            self.assertEqual((partial["state"], partial["skipped"], partial["file_count"], partial["logical_bytes"]),
                             ("partial", 1, 1, 2))
            self.assertEqual([row["path"] for row in partial["files"]], ["visible.bin"])
            self.assertNotIn("restricted", json.dumps(partial))
            self.assertFalse(partial["categories"])
            self.assertIsNone(partial["physical"])
        # Permission is back but SQLite doesn't yet contain the now-visible member.
        self.assertIsNone(self.read()["file_count"])
        with closing(index_store.open_index(self.index.path)) as db, db:
            for parent in (".", "restricted"):
                rows = list(directory_metadata.records(self.scope, self.token, parent, lambda: None))
                index_store.update(db, self.token, parent, rows, 12, False, False)
            db.execute("DELETE FROM pending WHERE scope=?", (self.token,))
            db.execute("DELETE FROM inaccessible WHERE scope=?", (self.token,))
            db.execute("UPDATE roots SET state='ready',skipped=0,reason=NULL")
            self.assertEqual(db.execute("SELECT journal FROM roots").fetchone()[0], "7")
        restored = self.read()
        self.assertEqual((restored["file_count"], restored["logical_bytes"], restored["skipped"]), (2, 175, 0))

    def test_skipped_leaf_requires_current_metadata_denial_even_at_the_final_check(self):
        self.populate({"parent/denied": 89, "allowed": 3}, state="ready")
        relative = str(Path("parent") / "denied")
        with closing(index_store.open_index(self.index.path)) as db, db:
            index_store.discard(db, self.token, relative, False)
            db.execute("DELETE FROM pending WHERE scope=?", (self.token,))
            db.execute("INSERT INTO inaccessible VALUES(?,'parent')", (self.token,))
            db.execute("UPDATE roots SET state='partial',skipped=1,reason='inaccessible_directories'")
        original = index_visibility._check_metadata
        def check(path, directory, **kwargs):
            if path == self.root / relative:
                if next(denials):
                    raise PermissionError
            return original(path, directory, **kwargs)
        with patch.object(index_visibility, "_check_metadata", side_effect=check):
            denials = iter((True, True))
            partial = self.read()
            self.assertEqual((partial["state"], partial["file_count"], partial["directory_count"],
                              partial["logical_bytes"]), ("partial", 1, 1, 3))
            denials = iter((True, False))
            self.assertIsNone(self.read()["file_count"])
        with closing(index_store.open_index(self.index.path)) as db, db:
            index_store.queue(db, self.token, "parent")
        with patch.object(index_visibility, "_check_metadata", side_effect=check):
            denials = iter((True, True))
            self.assertIsNone(self.read()["file_count"])

    def test_inaccessible_leading_page_still_finds_smaller_accessible_group(self):
        entries = {f"private/name-{i}": 11 for i in range(40)}
        self.populate({**entries, "work/visible": 2}, state="ready")
        with self.deny_listing(self.root / "private"):
            result = self.read()
            self.assertEqual(result["reason"], "ranking_changed")
            self.assertEqual(result["preliminary"]["folders"], [{"path": "work", "bytes": 2}])
            self.assertEqual(result["preliminary"]["verified_files"], 1)
            self.assertIsNone(result["logical_bytes"])
            self.assertNotIn("private", json.dumps(result))

    def test_volume_occupancy_requires_independent_inventory_and_matching_mount(self):
        root = PureWindowsPath("X:/")
        self.scope.volumes[self.token] = "selected-volume"
        usage = SimpleNamespace(used=7_000, free=3_000, total=10_000)
        with (patch.object(self.scope, "pinned_listing", return_value=nullcontext((root, object()))),
              patch.object(index_visibility, "volume_guid", return_value="selected-volume") as mounted,
              patch.object(index_visibility.shutil, "disk_usage", return_value=usage) as measure):
            self.assertIsNone(self.read()["volume_space"])
            measure.assert_not_called()
            self.access.set_grant("system_inventory", True)
            early = self.read()
            self.assertEqual(early["state"], "waiting")
            self.assertEqual(early["volume_space"], dict(used=7000, free=3000, total=10000))
            measure.assert_called_once_with("selected-volume")
            self.assertIsNone(early["preliminary"])

            mounted.side_effect = ["selected-volume", "other-volume"]
            self.assertIsNone(self.read()["volume_space"])
            mounted.side_effect = ["selected-volume", "selected-volume", "other-volume"]
            self.assertIsNone(self.read()["volume_space"])
            mounted.side_effect = None

            def revoke_and_regrant(_volume):
                self.access.set_grant("system_inventory", False)
                self.access.set_grant("system_inventory", True)
                return usage

            measure.side_effect = revoke_and_regrant
            self.assertIsNone(self.read()["volume_space"])
            self.access.set_grant("system_file_metadata", False)
            measure.reset_mock()
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.read()
            measure.assert_not_called()

    def test_directory_scope_never_queries_volume_even_with_inventory(self):
        self.access.set_grant("system_inventory", True)
        with patch.object(index_visibility.shutil, "disk_usage") as measure:
            self.assertIsNone(self.read()["volume_space"])
            measure.assert_not_called()

    @unittest.skipUnless(os.name == "nt" and os.environ.get("MARVIN_TEST_NTFS_ROOT"),
                         "Requires the disposable NTFS test volume")
    def test_native_space_observation_while_index_starts(self):
        root = Path(Path(os.environ["MARVIN_TEST_NTFS_ROOT"]).resolve().anchor)
        volume_token = self.scope.select(root)
        self.assertIsNone(self.index.report(volume_token, 24)["volume_space"])
        self.access.set_grant("system_inventory", True)
        observation = self.index.report(volume_token, 24)["volume_space"]
        self.assertIsNotNone(observation)
        self.assertGreater(observation["total"], 0)
        self.assertEqual(observation["free"] + observation["used"], observation["total"])
        self.access.set_grant("system_inventory", False)
        self.assertIsNone(self.index.report(volume_token, 24)["volume_space"])

    def test_full_leaf_totals_can_exceed_the_top_file_sample_without_inventory(self):
        self.enterContext(patch.object(index_visibility, "time", SimpleNamespace(monotonic=lambda: 0, perf_counter=perf_counter)))
        self.populate({**{f"photos/{n}.jpg": 9 for n in range(60)}, "other/large": 24})
        # One new authorized file is present only in the live directory.
        (self.root / "photos" / "new.bin").write_bytes(b"extra")
        data = self.read()
        self.assertEqual(data["verified_folders"], [
            dict(path="photos", bytes=60 * 9 + 5, file_count=61),
            dict(path="other", bytes=24, file_count=1),
        ])
        self.assertLess(data["preliminary"]["logical_bytes"], data["verified_folders"][0]["bytes"])
        self.assertIsNone(data["logical_bytes"])
        self.assertIsNone(data["volume_space"])
        self.access.set_grant("system_inventory", True)
        self.assertEqual(self.read()["verified_folders"], data["verified_folders"])
        self.access.set_grant("system_inventory", False)
        self.assertEqual(self.read()["verified_folders"], data["verified_folders"])

    def test_one_unreadable_or_private_child_withholds_whole_directory(self):
        self.enterContext(patch.object(index_visibility, "time", SimpleNamespace(monotonic=lambda: 0, perf_counter=perf_counter)))
        self.populate({**{f"mixed/visible-{i}": 11 for i in range(37)}, "mixed/small": 2,
                       "elsewhere/only": 8})
        self.scope.protected.add(self.root / "mixed" / "small")
        data = self.read()
        self.assertEqual(data["verified_folders"], [dict(path="elsewhere", bytes=8, file_count=1)])
        self.assertIsNone(data["logical_bytes"])
        self.assertNotIn('"bytes": 409', json.dumps(data))
        self.assertNotIn(str(Path("mixed") / "small"), json.dumps(data))
        self.assertGreater(data["preliminary"]["verified_files"], 0)

    @unittest.skipUnless(os.name == "nt", "Requires Windows FILE_READ_ATTRIBUTES ACLs")
    def test_denied_unranked_file_suppresses_all_folder_bytes_under_standard_token(self):
        self.enterContext(patch.object(index_visibility, "time", SimpleNamespace(monotonic=lambda: 0, perf_counter=perf_counter)))
        self.populate({**{f"mixed/visible-{i}": 33 for i in range(40)}, "mixed/small": 3,
                       "independent/only": 44})
        with self.deny_listing(self.root / "mixed" / "small"):
            data = self.read()
            self.assertEqual(data["verified_folders"], [dict(path="independent", bytes=44, file_count=1)])
            self.assertIsNone(data["logical_bytes"])
            self.assertNotIn('"bytes": 1323', json.dumps(data))

    def test_candidate_lookup_stops_in_large_directory_without_scanning_its_names(self):
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("INSERT INTO roots(scope,state,mechanism) VALUES(?,'indexing','usn')", (self.token,))
            for name in ("huge", "small"):
                db.execute("INSERT INTO nodes(scope,path,parent,fid,directory,bytes) VALUES(?,? ,'.',?,1,0)",
                           (self.token, name, name))
            for offset in range(0, 5000, 200):
                rows = [(str(i), str(i), False, 2, 0, 0, 0, "other", False) for i in range(offset, offset+200)]
                index_store.update(db, self.token, "huge", rows, 1, False, False)
            index_store.update(db, self.token, "small", [("one","unique",False,1,0,0,0,"other",False)], 1, False, False)
            # Interrupt on ~10k VM instructions; walking 5k rows exceeds the cap.
            db.set_progress_handler(lambda: 1, 10000)
            candidates = index_store._folder_candidates(db, self.token, [])
            db.set_progress_handler(None, 0)
            self.assertEqual([r["path"] for r in candidates], ["small"])

    def test_producer_folder_requires_full_ordinary_listing_without_preliminary_files(self):
        def directory(name):
            path = self.root / name
            path.mkdir()
            return dict(path=name, _fid=str(path.stat().st_ino), bytes=9876543)
        empty = directory("empty")
        mixed = directory("mixed")
        (self.root / "mixed" / "subdirectory").mkdir()
        full = directory("full")
        for i in range(65):
            (self.root / "full" / str(i)).write_bytes(b"a")
        self.index.analytics = SimpleNamespace(candidates=lambda *_: [], evidence=lambda *_: (),
            folder_candidates=lambda *_: [empty, mixed, full])
        data = self.read()
        self.assertIsNone(data["preliminary"])
        self.assertEqual(data["verified_folders"], [dict(path="empty", bytes=0, file_count=0)])
        self.assertNotIn("9876543", json.dumps(data))
        empty["_fid"] = "other_identity"
        self.assertFalse(self.read()["verified_folders"])

    def test_verified_folder_ignores_hardlinked_files_and_rejects_incomplete_or_churning_listing(self):
        self.populate({"stable/a": 5, "linked/a": 22})
        os.link(self.root / "linked" / "a", self.root / "outside")
        self.assertEqual(self.read()["verified_folders"], [dict(path="stable", bytes=5, file_count=1)])
        if os.name != "nt":
            link = self.root / "stable" / "link"
            link.symlink_to(self.root / "elsewhere")
            self.assertFalse(self.read()["verified_folders"])
            link.unlink()
        read = index_visibility._check_metadata
        def add_name(path, directory, **kw):
            value = read(path, directory, **kw)
            if kw.get("simple_file") and path.name == "a" and path.parent.name == "stable":
                (path.parent / "arrived").touch()
                # Make the change visible even to filesystems with coarse mtimes.
                os.utime(path.parent, (1110000000, 1110000000))
            return value
        with patch.object(index_visibility, "_check_metadata", side_effect=add_name):
            self.assertFalse(self.read()["verified_folders"])
        with patch.object(index_visibility, "_verify_leaf_folder", side_effect=AssertionError("over budget")):
            rows, _ = index_visibility._verified_directories(self.scope, self.token, self.root, [],
                                                              [dict(path="stable", _fid="0")], 0, {"aggregate_seconds": 0.0}, set())
            self.assertEqual(rows, [])

    def test_regrant_during_whole_folder_check_blocks_the_response(self):
        self.populate({"folder/a": 5, "folder/b": 4})
        read = index_visibility._check_metadata
        def change_epoch(path, directory, **kw):
            if kw.get("simple_file"):
                self.access.set_grant("system_file_metadata", False)
                self.access.set_grant("system_file_metadata", True)
            return read(path, directory, **kw)
        with (patch.object(index_visibility, "_check_metadata", side_effect=change_epoch),
              self.assertRaisesRegex(ValueError, "permission_denied")):
            self.read()

    def test_ready_and_pause_keep_their_existing_coverage(self):
        self.populate({"small/a": 8}, state="ready")
        with patch.object(index_visibility, "_verify_leaf_folder", side_effect=AssertionError("unexpected listing")):
            self.assertFalse(self.read()["verified_folders"])
            with closing(index_store.open_index(self.index.path)) as db, db:
                db.execute("UPDATE roots SET state='paused',paused=1")
            self.assertFalse(self.read()["verified_folders"])

    def observe_tree(self, entries):
        """Feed native-shaped ordinary pages while SQLite is still empty."""
        for relative, size in entries.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * size)
        for ticket, (folder, dirs, files) in enumerate(os.walk(self.root), 1):
            path = Path(folder)
            rows = []
            for name in dirs + files:
                st = (path / name).stat(follow_symlinks=False)
                directory = stat.S_ISDIR(st.st_mode)
                rows.append((name, str(st.st_ino), directory, 0 if directory else st.st_size,
                             None, st.st_mtime_ns, None, "other", False))
            self.index.analytics.observe(self.token, self.index.validated[self.token], ticket,
                str(path.relative_to(self.root)), rows, True, sequence=0, folder_fid=str(path.stat().st_ino))

    def test_whole_independent_multilevel_branches_are_available_before_sqlite(self):
        self.enterContext(patch.object(index_visibility, "time", SimpleNamespace(monotonic=lambda: 0, perf_counter=perf_counter)))
        self.observe_tree({**{f"games/shared/files/{n}": 9 for n in range(130)},
                           **{f"games/local/{n}": 5 for n in range(50)},
                           **{f"photos/backups/{n}": 7 for n in range(100)}})
        data = self.read()
        self.assertFalse(self.index.path.exists())
        self.assertEqual(data["live_folders"], [
            dict(path="games", logical_bytes=1420, file_count=180, coverage="complete"),
            dict(path="photos", logical_bytes=700, file_count=100, coverage="complete")])
        self.assertLessEqual(data["preliminary"]["verified_files"], 32)
        self.assertIsNone(data["logical_bytes"])
        for row in data["live_folders"]:
            self.assertNotIn("_fid", row)

    def test_unreadable_descendant_loses_its_contribution_without_hiding_other_branches(self):
        self.enterContext(patch.object(index_visibility, "time", SimpleNamespace(monotonic=lambda: 0, perf_counter=perf_counter)))
        self.observe_tree({"build/hidden/confidential": 19187, "build/public/readme": 11, "media/clip": 23})
        self.scope.protected.add(self.root / "build" / "hidden")
        data = self.read()
        self.assertEqual(data["live_folders"], [
            dict(path="media", logical_bytes=23, file_count=1, coverage="complete"),
            dict(path="build", logical_bytes=11, file_count=1, coverage="verified_subtotal"),
        ])
        self.assertNotIn("19187", json.dumps(data))
        self.assertNotIn("hidden", json.dumps(data))
        self.assertIsNone(data["logical_bytes"])
        self.assertEqual(data["reason"], "ranking_changed")

    def test_names_that_arrive_after_eof_prevent_complete_branch_claim(self):
        self.observe_tree({"game/pack/first": 31, "game/pack/second": 4})
        (self.root / "game" / "pack" / "after").write_bytes(b"later")
        self.assertEqual(self.read()["live_folders"], [
            dict(path="game", logical_bytes=35, file_count=2, coverage="verified_subtotal")])
        self.index.analytics.discard(self.token)
        self.assertEqual(self.read()["live_folders"], [])

    def test_ram_page_identity_and_report_budgets_survive_retries(self):
        from marvin.system.directory_analytics import MAX_DIRECTORY_MEMBERS
        self.enterContext(patch.object(index_visibility, "time", SimpleNamespace(monotonic=lambda: 0, perf_counter=perf_counter)))
        self.observe_tree({f"many/f-{n:03}": 2 for n in range(MAX_DIRECTORY_MEMBERS+40)})
        data = self.read()["live_folders"]
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["coverage"], "verified_subtotal")
        self.assertLessEqual(data[0]["file_count"], MAX_DIRECTORY_MEMBERS + 12)
        self.assertEqual(data[0]["logical_bytes"], 2 * data[0]["file_count"])
        analytics = self.index.analytics
        epoch = self.index.validated[self.token]
        folder = self.root / "many"
        proof = ("f-000", str((folder / "f-000").stat().st_ino), False, 2, None, 0, None, "other", False)
        for ticket, sequence in [(100, 0), (100, 0), (90, 0), (100, 2)]:
            analytics.observe(self.token, epoch, ticket, "many", [proof], False, sequence=sequence,
                              folder_fid=str(folder.stat().st_ino))
        row, = self.read()["live_folders"]
        self.assertEqual((row["file_count"], row["logical_bytes"], row["coverage"]), (1, 2, "verified_subtotal"))
        self.access.set_grant("system_file_metadata", False)
        self.access.set_grant("system_file_metadata", True)
        self.assertEqual(self.read()["live_folders"], [])

    def test_durable_fifo_dispatch_page_contains_only_selected_scope_directory_fids(self):
        self.populate({"folder/one": 1})
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("DELETE FROM pending")
            for name in (".", "folder", "removed"):
                index_store.queue(db, self.token, name, True)
            index_store.queue(db, "other", "folder")
            rows = index_store.pending_batch(db, self.token, 2)
            self.assertEqual([r[1] for r in rows], [".", "folder"])
            self.assertEqual([r[4] for r in rows], [None, str((self.root / "folder").stat().st_ino)])
            self.assertEqual(rows[0][2:4], (1, 1))

    def test_candidates_are_bounded_and_revocation_during_read_blocks_response(self):
        self.populate({f"file-{i:03}": i for i in range(100)})
        evidence = self.read()["preliminary"]
        self.assertLessEqual(evidence["verified_files"], 32)
        self.assertLessEqual(len(evidence["files"]), 10)
        self.assertEqual(evidence["files"][0]["bytes"], 99)
        read = index_visibility._check_metadata

        def revoke_at_first_file(path, directory, **kw):
            if not directory:
                self.access.set_grant("system_file_metadata", False)
            return read(path, directory, **kw)

        with patch.object(index_visibility, "_check_metadata", side_effect=revoke_at_first_file):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.read()

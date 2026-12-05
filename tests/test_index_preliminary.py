"""Exercise the public report path against live metadata, including changed permissions."""

from contextlib import closing, contextmanager, nullcontext
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marvin.mcp.access import LocalAccess
from marvin.system import index_store, index_visibility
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
            for folder, dirs, files in os.walk(self.root):
                parent = Path(folder)
                batch = []
                for name in [*dirs, *files]:
                    info = (parent / name).stat(follow_symlinks=False)
                    directory = stat.S_ISDIR(info.st_mode)
                    batch.append((name, str(info.st_ino), directory, 0 if directory else info.st_size,
                                  None, info.st_mtime_ns, None, "docs", False))
                index_store.update(db, self.token, str(parent.relative_to(self.root)), batch, 11, False, False)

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

    def test_accelerated_candidates_cannot_publish_stale_size_or_double_count(self):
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
        self.index.accelerator = SimpleNamespace(status=lambda *_: None, candidates=lambda *_: list(rows), published=lambda *_: None)
        evidence = self.read()["preliminary"]
        self.assertEqual((evidence["verified_files"], evidence["logical_bytes"]), (3, 27))
        self.assertEqual(evidence["folders"], [{"path": "ordinary", "bytes": 22}, {"path": "new", "bytes": 5}])
        with closing(index_store.open_index(self.index.path)) as db, db:
            db.execute("UPDATE roots SET state='ready',updated=123.0")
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
        self.index.accelerator = SimpleNamespace(status=lambda *_: None, candidates=lambda *_: list(rows), published=lambda *_: None)
        result = self.read()
        self.assertEqual((result["state"], result["reason"]), ("partial", "ranking_changed"))
        self.assertEqual(result["preliminary"]["logical_bytes"], 13)
        self.assertEqual(result["preliminary"]["verified_files"], 2)
        self.assertEqual(result["files"][0]["path"], str(Path("retained") / "a"))
        self.assertIsNone(result["logical_bytes"])
        self.assertNotIn("18921", json.dumps(result))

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

    def test_candidates_are_bounded_and_revocation_during_read_blocks_response(self):
        self.populate({f"file-{i:03}": i for i in range(100)})
        evidence = self.read()["preliminary"]
        self.assertLessEqual(evidence["verified_files"], 32)
        self.assertLessEqual(len(evidence["files"]), 10)
        self.assertEqual(evidence["files"][0]["bytes"], 99)
        read = index_visibility._check_metadata

        def revoke_at_first_file(path, directory):
            if not directory:
                self.access.set_grant("system_file_metadata", False)
            return read(path, directory)

        with patch.object(index_visibility, "_check_metadata", side_effect=revoke_at_first_file):
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                self.read()

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from marvin.system import directory_metadata, index_snapshot_visibility as visibility
from marvin.system.file_scope import FileScope
from marvin.system.ntfs_journal import Cursor


class AggregatePublication(unittest.TestCase):
    def setUp(self):
        lab = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = lab / "scope"
        self.root.mkdir()
        self.profile = lab / "profile"
        self.profile.mkdir()
        self.scope = FileScope(self.profile)
        self.token = self.scope.select(self.root)
        folder = self.root / "folder"
        folder.mkdir()
        for i in range(12):
            (folder / f"file-{i:02}.txt").write_bytes(bytes(4 + i))
        os.link(folder / "file-00.txt", self.root / "alias.txt")
        self.rows = []
        for parent in (".", "folder"):
            for name, fid, directory, size, allocated, modified, created, category, temp in directory_metadata.records(
                    self.scope, self.token, parent, lambda: None):
                rel = name if parent == "." else os.path.join(parent, name)
                self.rows.append(dict(path=rel, parent=parent, fid=fid, directory=directory, bytes=size,
                                      allocated=allocated, modified=modified, created=created, category=category, temp=temp))
        files = [row for row in self.rows if not row["directory"]]
        self.payload = dict(state="ready", skipped=0, _aggregate_manifest=self.rows, file_count=len(files),
                            logical_bytes=sum(r["bytes"] for r in files), directory_count=1,
                            files=[dict(path=files[-1]["path"], bytes=files[-1]["bytes"])],
                            folders=[dict(path="folder", bytes=sum(r["bytes"] for r in files if r["parent"] == "folder"))])

    def check(self):
        return visibility.authorize_aggregates(self.scope, self.token, 1, self.payload, None, time.monotonic() + 5)

    def test_exhaustive_current_permission_includes_files_outside_the_ranking(self):
        from marvin.system import index_visibility
        self.assertTrue(self.check())
        file = self.root / "folder" / "file-02.txt"
        self.assertNotEqual(file, self.root / self.payload["files"][0]["path"])
        original = index_visibility._check_metadata

        def current_permission(path, directory):
            if path == file:
                raise PermissionError("fixture member is outside its current grant")
            return original(path, directory)

        with patch.object(index_visibility, "_check_metadata", side_effect=current_permission):
            self.assertFalse(self.check())
        self.assertTrue(self.payload["_aggregate_changed"])

    def test_manifest_membership_and_published_subtree_sums_have_to_match(self):
        self.payload["folders"][0]["bytes"] -= 1
        self.assertFalse(self.check())
        self.payload["folders"][0]["bytes"] += 1
        (self.root / "folder" / "new.txt").touch()
        self.assertFalse(self.check())
        self.assertTrue(self.payload["_aggregate_changed"])

    def test_migrated_unknown_coverage_and_timeout_do_not_claim_corruption(self):
        self.payload["_aggregate_manifest"] = None
        self.assertFalse(self.check())
        self.payload["_aggregate_manifest"] = self.rows
        self.assertFalse(visibility.authorize_aggregates(self.scope, self.token, 1, self.payload, None, 0))
        self.assertNotIn("_aggregate_changed", self.payload)

    def test_watch_diagnostics_expose_only_reason_and_numeric_error(self):
        with self.assertLogs(visibility.__name__, level="DEBUG") as output:
            self.assertFalse(visibility.evidence_event("start_watch", PermissionError(13, "private path")))
        self.assertEqual(output.records[0].getMessage(), "aggregate_evidence start_watch 13")

    def test_external_journal_range_checks_both_file_and_parent_against_coverage(self):
        import pysqlite3
        path = self.profile / "index.sqlite"
        db = pysqlite3.connect(path)
        with db:
            db.executescript("CREATE TABLE roots(scope,journal,position,generation,processed,updated);"
                             "CREATE TABLE nodes(scope,fid); CREATE INDEX identity ON nodes(scope,fid);")
            db.execute("INSERT INTO roots VALUES(?,'8',10,2,4,55)", (self.token,))
            db.execute("INSERT INTO nodes VALUES(?,'201')", (self.token,))
        db.close()
        binding = (self.root, (7, 100), "fixture-guid", "principal", frozenset(), frozenset())
        guard = visibility.AggregateWatch(self.scope, self.token, 11, binding, object(), path)
        fence = ("8", 10, 2, 4, 55)
        end = Cursor(8, 15)
        for ids, accepted in (({("401", "400")}, True), ({("201", "400")}, False),
                              ({("401", "201")}, False), ({("401", "100")}, False)):
            with self.subTest(ids=ids), patch.object(visibility.ntfs_journal, "read", return_value=(end, ids, True)):
                self.assertEqual(guard._external_changes(self.root, fence, end), accepted)

    def test_buffered_notifications_remain_pending_until_every_page_is_transferred(self):
        from unittest.mock import Mock
        binding = (self.root, self.scope.identity_for(self.token), "fixture-guid", 1, frozenset(), frozenset())
        guard = visibility.AggregateWatch(self.scope, self.token, 11, binding, Mock())
        fence = dict(journal="8", position=10, root_generation=7, processed=80, updated=9)
        names = [f"changed-{i:03}.txt" for i in range(2 * visibility.NOTICE_PAGE + 1)]
        guard.notices.update(dict.fromkeys(names))
        with patch.object(visibility, "_binding", return_value=binding), patch.object(guard, "_collect"), \
                patch.object(visibility, "volume_guid", return_value="fixture-guid"), \
                patch.object(visibility.ntfs_journal, "tail", return_value=Cursor(8, 10)):
            for start in range(0, len(names), visibility.NOTICE_PAGE):
                self.assertIsNone(guard.certify(fence))
                self.assertEqual(set(guard.changes()), set(names[start:start + visibility.NOTICE_PAGE]))
            self.assertFalse(guard.gap)
            self.assertEqual(guard.changes(), {})
            self.assertIsNotNone(guard.certify(fence))

    def test_notification_completion_rearms_before_consumption_and_real_overflow_is_a_gap(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock
        watch = Mock()
        binding = (self.root, self.scope.identity_for(self.token), "fixture-guid", 1, frozenset(), frozenset())
        guard = visibility.AggregateWatch(self.scope, self.token, 11, binding, watch)
        names = [f"file-{i:03}.txt" for i in range(145)]
        completed = SimpleNamespace(GetOverlappedResult=Mock(side_effect=[8192, 0]),
                                    FILE_NOTIFY_INFORMATION=Mock(return_value=[(3, name) for name in names]))
        event = SimpleNamespace(WAIT_OBJECT_0=0, WAIT_TIMEOUT=258,
                                WaitForSingleObject=Mock(side_effect=[0, 258, 258, 0]))
        with patch.dict(sys.modules, {"win32file": completed, "win32event": event}):
            self.assertEqual(guard.changes(), dict.fromkeys(names[:visibility.NOTICE_PAGE], True))
            watch.arm.assert_called_once_with()
            self.assertEqual(guard.changes(), dict.fromkeys(names[visibility.NOTICE_PAGE:], True))
            self.assertFalse(guard.gap)
            self.assertIsNone(guard.changes())
            self.assertTrue(guard.gap)
        completed.FILE_NOTIFY_INFORMATION.assert_called_once_with(watch.buffer, 8192)

    def test_metadata_events_stay_shallow_and_cannot_downgrade_a_security_event(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock
        critical, metadata = Mock(), Mock()
        binding = (self.root, self.scope.identity_for(self.token), "fixture-guid", 1, frozenset(), frozenset())
        guard = visibility.AggregateWatch(self.scope, self.token, 11, binding, critical, metadata=metadata)
        event = SimpleNamespace(WAIT_OBJECT_0=0, WAIT_TIMEOUT=258,
                                WaitForSingleObject=Mock(side_effect=[0, 258, 0, 258]))
        completed = SimpleNamespace(GetOverlappedResult=Mock(return_value=200),
                FILE_NOTIFY_INFORMATION=Mock(side_effect=[[(3, "existing")], [(3, "existing"), (3, "timestamp")]]))
        with patch.dict(sys.modules, {"win32file": completed, "win32event": event}):
            self.assertEqual(guard.changes(), {"existing": True, "timestamp": False})
        metadata.arm.assert_called_once_with()
        critical.arm.assert_called_once_with()

    def test_closing_a_guard_wakes_joins_and_then_releases_both_pending_watches(self):
        import sys
        import threading
        from types import SimpleNamespace
        from unittest.mock import Mock
        critical, metadata = Mock(), Mock()
        binding = (self.root, self.scope.identity_for(self.token), "fixture-guid", 1, frozenset(), frozenset())
        guard = visibility.AggregateWatch(self.scope, self.token, 11, binding, critical, metadata=metadata)
        waiting, stopped = threading.Event(), threading.Event()
        stop_handle = Mock()

        def wait(*args):
            waiting.set()
            if not stopped.wait(2):
                raise RuntimeError("pump did not receive disconnect")
            return 0

        event = SimpleNamespace(WAIT_OBJECT_0=0, INFINITE=-1, WaitForMultipleObjects=wait,
                                CreateEvent=Mock(return_value=stop_handle), SetEvent=lambda _: stopped.set())
        with patch.dict(sys.modules, {"win32event": event}):
            guard.start_pump()
            self.assertTrue(waiting.wait(2))
            guard.close()
            guard.close()
        self.assertFalse(guard.pump.is_alive())
        self.assertIsNone(guard.changes())
        critical.close.assert_called_once_with()
        metadata.close.assert_called_once_with()
        stop_handle.Close.assert_called_once_with()

    def test_large_certificate_is_bound_to_principal_epoch_and_committed_queue(self):
        from unittest.mock import Mock
        binding = (self.root, self.scope.identity_for(self.token), "fixture-guid", 1, frozenset(), frozenset())
        guard = visibility.AggregateWatch(self.scope, self.token, 11, binding, Mock())
        fence = dict(journal="8", position=10, root_generation=7, processed=80, updated=9)
        work = dict(pending_deep=0, pending_shallow=0, sweeps_pending=0, inaccessible_directories=0)
        state = dict(state="ready", skipped=0, work=work, _aggregate_fence=fence)
        with patch.object(visibility, "_binding", return_value=binding), patch.object(guard, "_collect"), \
                patch.object(visibility, "volume_guid", return_value="fixture-guid"), \
                patch.object(visibility.ntfs_journal, "tail", return_value=Cursor(8, 10)):
            cert = guard.certify(fence)
            self.assertIsNotNone(cert)
            self.assertTrue(cert.allows(self.scope, self.token, 11, state))
            self.assertFalse(cert.allows(self.scope, self.token, 12, state))
            self.assertFalse(cert.allows(self.scope, self.token, 11, state | {"skipped": 1}))
            with patch.object(visibility, "_binding", return_value=binding[:3] + (2,) + binding[4:]):
                self.assertFalse(cert.allows(self.scope, self.token, 11, state))
            guard.notices["changed.txt"] = None
            self.assertFalse(cert.allows(self.scope, self.token, 11, state))
            guard.close()
            self.assertFalse(cert.allows(self.scope, self.token, 11, state))

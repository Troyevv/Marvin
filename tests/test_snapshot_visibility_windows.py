"""Real Win32 guard tests under the ordinary CI account, on disposable paths only.

The tiny RAM callback fixture isolates notification/ACL publication evidence.
The native store's resolve/hide accounting has its separate native tests.
No test changes an actual volume-root ACL or follows a junction target.
"""

import os
import json
from contextlib import ExitStack
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from marvin.system.file_scope import FileScope
from marvin.system.native_directory_scan import require_ordinary_token
from marvin.system import snapshot_visibility as visibility


@unittest.skipUnless(os.name == "nt", "requires ordinary-user Windows notifications and ACLs")
class SnapshotVisibilityWindows(unittest.TestCase):
    def setUp(self):
        require_ordinary_token()
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "scope"
        self.root.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.root / "branch").mkdir()
        (self.root / "kept.bin").write_bytes(b"kept")
        (self.root / "shared.bin").write_bytes(b"shared")
        self.scope = FileScope(self.base / "profile")
        self.token = self.scope.select(self.root)
        self.known = {".", "branch", "kept.bin", "shared.bin"}
        self.hidden = []

    def invalidate(self, relative):
        if relative not in self.known:
            return False
        self.hidden.append(relative)
        self.known = {name for name in self.known if name != relative and not name.startswith(relative + "\\")}
        return True

    def guard(self, directory="."):
        guard = visibility.SnapshotVisibility(self.scope, self.token, directory, invalidate=self.invalidate)
        self.addCleanup(guard.close)
        state = guard.check()
        self.assertEqual(state["visibility"], "verified", state)
        return guard

    def row(self, name):
        path = self.root / name
        return dict(path=name, directory=False, file_id=str(path.stat().st_ino), logical_bytes=path.stat().st_size)

    def test_external_hardlink_acl_historical_total_and_current_row_access(self):
        """Keep the ACL denied across writer close to distinguish detection from restore."""
        import win32api
        import win32file
        import win32security as security

        alias = self.outside / "external-alias.bin"
        os.link(self.root / "shared.bin", alias)
        shared = self.row("shared.bin")
        kept = self.row("kept.bin")
        guard = self.guard()
        row_guard = self.guard()
        with ExitStack() as opened:
            token = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
            opened.callback(token.Close)
            sid = security.GetTokenInformation(token, security.TokenUser)[0]
            restore = win32file.CreateFile(str(alias), 0x60000, 7, None, 3, 0x02200000, None)
            opened.callback(restore.Close)
            writer = win32file.CreateFile(str(alias), 0x60000, 7, None, 3, 0x02200000, None)

            def close_writer():
                nonlocal writer
                if writer is not None:
                    handle, writer = writer, None
                    handle.Close()

            opened.callback(close_writer)
            previous = security.GetSecurityInfo(restore, security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
            protected = previous.GetSecurityDescriptorControl()[0] & 0x1000
            flag = security.PROTECTED_DACL_SECURITY_INFORMATION if protected else security.UNPROTECTED_DACL_SECURITY_INFORMATION
            opened.callback(security.SetSecurityInfo, restore, security.SE_FILE_OBJECT,
                            security.DACL_SECURITY_INFORMATION | flag,
                            None, None, previous.GetSecurityDescriptorDacl(), None)
            acl = security.ACL()
            acl.AddAccessDeniedAceEx(security.ACL_REVISION, 0, 0x100080, sid)
            acl.AddAccessAllowedAceEx(security.ACL_REVISION, 0, 0x1F01FF, sid)
            security.SetSecurityInfo(writer, security.SE_FILE_OBJECT,
                                     security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                     None, None, acl, None)
            with self.assertRaises(OSError) as denied_open, visibility.filesystem_errors():
                visibility._current_metadata(self.root / "shared.bin", False)
            self.assertEqual(denied_open.exception.winerror, 5)
            ticket = guard.begin()
            page = guard.revalidate_rows(dict(items=[kept], total=2, next_offset=1))
            if guard.end(ticket):
                self.assertEqual(page["items"], [kept])
                self.assertEqual(page["total"], 2)  # May include the historical off-page entry.
            else:
                self.assertEqual(guard.check()["reason"], "security_changed")

            denied_page = row_guard.revalidate_rows(dict(items=[shared], total=1, next_offset=None))
            self.assertEqual(denied_page["items"], [])
            self.assertIn("shared.bin", self.hidden)
            self.assertEqual(row_guard.check()["reason"], "security_changed")
            close_writer()
            self.assertEqual(guard.check()["reason"], "security_changed")
            self.assertEqual(guard.check()["visibility"], "partial")
            ticket = guard.begin()
            self.assertEqual(guard.revalidate_rows(dict(items=[kept]))["items"], [kept])
            self.assertTrue(guard.end(ticket))
            self.assertEqual(guard.revalidate_rows(dict(items=[shared]))["items"], [])
        # Restoration cannot make the aggregate trustworthy again.
        self.assertEqual(guard.check()["reason"], "security_changed")
        self.assertEqual(row_guard.revalidate_rows(dict(items=[shared]))["items"], [])

    def test_root_security_fingerprint_catches_a_change_not_reported_by_its_own_watch(self):
        from native_snapshot_windows import denied

        empty = self.root / "empty"
        empty.mkdir()
        guard = self.guard("empty")
        own_root_signal = visibility._Signal(empty, 0x100)
        self.addCleanup(own_root_signal.close)
        ticket = guard.begin()
        # Directory is empty, so no child inheritance events can obscure the
        # documented exclusion of the watched directory itself.
        with denied(empty, 0x02) as evidence:
            self.assertTrue(evidence["matches"], evidence)
            self.assertFalse(own_root_signal.poll())
            # Isolate the independent fingerprint safeguard from the real
            # volume watcher (which also sees this directory as its descendant).
            with patch.object(guard.security, "poll", return_value=False):
                self.assertFalse(guard.end(ticket))
                self.assertEqual(guard.check()["reason"], "binding_changed")

    def test_data_write_and_archive_attribute_leave_read_authority_and_historical_bytes(self):
        import win32file

        path = self.root / "kept.bin"
        win32file.SetFileAttributes(str(path), 0x80)
        original = self.row("kept.bin")
        guard = self.guard()
        ticket = guard.begin()
        with path.open("ab", buffering=0) as stream:
            stream.write(b"more")
            os.fsync(stream.fileno())
        state = guard.check()
        self.assertFalse(state["fresh"])
        self.assertEqual(state["visibility"], "verified", state)
        self.assertEqual(self.hidden, [])
        self.assertFalse(guard.end(ticket))  # The first observed freshness change altered this response.
        ticket = guard.begin()
        page = guard.revalidate_rows(dict(items=[original], total=1, next_offset=None))
        self.assertEqual(page["items"], [original])
        self.assertTrue(guard.end(ticket))

    def test_ordinary_external_churn_and_unknown_scoped_creations_do_not_revoke_authority(self):
        import win32file

        guard = self.guard()
        # Inherited security descriptors are not an explicit DACL modification.
        # This exercises the volume signal on a real filesystem, not a mocked
        # assumption that all ordinary create/write/delete activity is harmless.
        for index in range(32):
            folder = self.outside / f"ordinary-{index:03}"
            folder.mkdir()
            path = folder / "new.bin"
            path.write_bytes(b"ordinary inherited ACL")
            with path.open("ab", buffering=0) as stream:
                stream.write(b" appended")
                os.fsync(stream.fileno())
            renamed = folder / "renamed.bin"
            path.rename(renamed)
            renamed.unlink()
            folder.rmdir()
            # A new in-scope name only makes this historical snapshot stale.
            # It is never inserted into the old native result by the guard.
            added = self.root / f"new-{index:03}.bin"
            added.write_bytes(b"new scoped file")
            win32file.SetFileAttributes(str(added), 0x20)
            state = guard.check()
            self.assertEqual(state["visibility"], "verified", state)
            self.assertFalse(guard.security.poll(), "ordinary churn triggered volume SECURITY")
        self.assertFalse(guard.check()["fresh"])
        self.assertEqual(self.hidden, [])
        self.assertTrue(guard.end(guard.begin()))

    def test_pending_namespace_completion_hides_known_node_before_publication(self):
        guard = self.guard()
        ticket = guard.begin()
        (self.root / "kept.bin").rename(self.root / "renamed.bin")
        self.assertTrue(guard.names.pending())
        self.assertFalse(guard.end(ticket))
        self.assertEqual(self.hidden, ["kept.bin"])
        state = guard.check()
        self.assertEqual(state["visibility"], "partial", state)
        self.assertIn("shared.bin", self.known)
        self.assertNotIn("renamed.bin", self.known)  # No ongoing index maintenance.

    def test_unknown_scoped_create_delete_during_native_scan_records_conservative_coverage_loss(self):
        from marvin.system.native_file_snapshot import NativeFileSnapshot

        # Keep one real native worker busy long enough to pause an incomplete
        # traversal. A completed three-file fixture cannot expose late batches.
        work = self.root / "work"
        work.mkdir()
        for number in range(64):
            folder = work / f"directory-{number:03}"
            folder.mkdir()
            for item in range(64):
                (folder / f"file-{item:03}.bin").write_bytes(b"x")
        for parent, expected in (("branch", "partial"), (".", "unverified")):
            with self.subTest(parent=parent):
                guard = self.guard()  # Watch before native open.
                snapshot = NativeFileSnapshot(self.scope, self.token, workers=1,
                                              memory_limit_bytes=32 * 1024**2, requested=False)
                self.addCleanup(snapshot.close)
                hidden = []

                def invalidate(relative):
                    try:
                        node, _ = snapshot.resolve(relative)
                    except FileNotFoundError:
                        return False
                    snapshot.hide(node)
                    hidden.append(relative)
                    return True

                guard.invalidate = invalidate
                try:
                    deadline = time.monotonic() + 5
                    while True:
                        try:
                            snapshot.resolve("branch")
                            break
                        except FileNotFoundError:
                            self.assertLess(time.monotonic(), deadline, "native root page did not arrive")
                            time.sleep(.001)
                    snapshot.pause()
                    status = snapshot.status()
                    self.assertIn(status["state"], {"running", "paused"},
                                  "fixture did not exercise an incomplete native scan")
                    ticket = guard.begin()
                    transient = (self.root if parent == "." else self.root / parent) / "new-unknown.bin"
                    transient.write_bytes(b"ordinary transient file")
                    transient.unlink()
                    self.assertFalse(guard.end(ticket))
                    state = guard.check()
                    self.assertEqual(state["visibility"], expected, state)
                    self.assertEqual(hidden, [parent])
                    self.assertFalse(guard.security.poll(), "ordinary churn triggered volume SECURITY")
                    snapshot.resume()
                    deadline = time.monotonic() + 10
                    while snapshot.status()["state"] in {"running", "paused"}:
                        self.assertLess(time.monotonic(), deadline, "native traversal did not finish")
                        time.sleep(.005)
                    with self.assertRaises(FileNotFoundError):
                        snapshot.resolve(parent)  # A late callback must not resurrect it.
                    print("snapshot_visibility_scope_churn=" + json.dumps({
                        "location": "root" if parent == "." else "known_child",
                        "visibility": state["visibility"], "reason": state["reason"],
                        "excluded": snapshot.status()["visibility_excluded"],
                        "acceptance": "coverage_loss_requires_physical_disk_assessment",
                    }, sort_keys=True))
                finally:
                    guard.close()
                    snapshot.close()

    def test_reparse_replacement_excludes_known_branch_and_never_opens_target_contents(self):
        (self.outside / "private-target.bin").write_bytes(b"must never be listed")
        guard = self.guard()
        ticket = guard.begin()
        branch = self.root / "branch"
        branch.rmdir()
        made = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(branch), str(self.outside)],
                              capture_output=True, text=True, check=False)
        self.assertEqual(made.returncode, 0, "could not construct the disposable directory junction")
        try:
            self.assertFalse(guard.end(ticket))
            self.assertIn("branch", self.hidden)
            self.assertIn("kept.bin", self.known)
            self.assertNotIn("private-target.bin", self.known)
            self.assertEqual(guard.check()["visibility"], "partial")
        finally:
            branch.rmdir()  # Remove the link itself, never recursively visit its target.

    def test_namespace_buffer_overflow_and_closed_watch_never_certify_old_aggregates(self):
        original_watch = visibility.DirectoryWatch

        def small_buffer(path, *, mask, buffer_size):
            return original_watch(path, mask=mask, buffer_size=64)

        with patch.object(visibility, "DirectoryWatch", side_effect=small_buffer):
            guard = self.guard()
        ticket = guard.begin()
        # The consumer deliberately does not drain while the native buffer fills.
        for index in range(300):
            (self.root / "branch" / f"created-{index:04}-long-enough-name.bin").touch()
        self.assertFalse(guard.end(ticket))
        self.assertEqual(guard.check()["visibility"], "unverified")
        self.assertEqual(guard.check()["reason"], "evidence_unavailable")
        self.assertEqual(guard.failure["cause"], "watch_gap")
        self.assertEqual(self.hidden, [])
        guard.close()
        second = self.guard()
        ticket = second.begin()
        second.names.close()
        self.assertFalse(second.end(ticket))
        self.assertEqual(second.check()["visibility"], "unverified")
        self.assertEqual(second.failure["cause"], "watch_lost")


if __name__ == "__main__":
    unittest.main()

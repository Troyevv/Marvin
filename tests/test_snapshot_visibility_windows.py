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

    def acl_writer_cleanup_probe(self, alias):
        """Close the modifying FileObject while an independent handle can restore.

        Both handles are opened before denial; no duplicated handle shares the
        writer's FileObject. This diagnostic runs after the publication boundary.
        """
        import win32api
        import win32file
        import win32security as security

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
            watch = visibility._Signal(visibility.volume_guid(self.root), 0x100)
            opened.callback(watch.close)

            def observe():
                try:
                    with visibility.filesystem_errors():
                        visibility._current_metadata(self.root / "shared.bin", False)
                except OSError as exc:
                    error = getattr(exc, "winerror", None)
                else:
                    error = 0
                return dict(metadata_error=error, security_signal=watch.poll())

            facts = dict(before=watch.poll())
            acl = security.ACL()
            acl.AddAccessDeniedAceEx(security.ACL_REVISION, 0, 0x100080, sid)
            acl.AddAccessAllowedAceEx(security.ACL_REVISION, 0, 0x1F01FF, sid)
            security.SetSecurityInfo(writer, security.SE_FILE_OBJECT,
                                     security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                     None, None, acl, None)
            facts["writer_open"] = observe()
            close_writer()
            facts["writer_closed_before_restore"] = observe()
            return facts

    def test_acl_via_external_hardlink_blocks_immediate_publication_and_cannot_rearm_old_proof(self):
        from native_snapshot_windows import denied

        alias = self.outside / "external-alias.bin"
        os.link(self.root / "shared.bin", alias)
        diagnostics = {}
        # Distinguish a basic volume-GUID notification failure from interaction
        # with the guard's other handles. No ReadDirectoryChangesW/guard exists
        # during this standalone control and no wait or sleep is introduced.
        standalone = visibility._Signal(visibility.volume_guid(self.root), 0x100)
        self.addCleanup(standalone.close)
        diagnostics["standalone_before"] = standalone.poll()
        with denied(alias, 0x100080) as evidence:
            self.assertTrue(evidence["matches"], evidence)
            diagnostics["standalone_writer_open"] = standalone.poll()
        diagnostics["standalone_restored_and_closed"] = standalone.poll()
        standalone.close()
        guard = self.guard()
        controls = {}
        for name, path in (("volume_dos", Path(self.root.anchor)),
                           ("volume_guid", guard.binding.volume),
                           ("scope", self.root), ("alias_parent", self.outside)):
            signal = controls[name] = visibility._Signal(path, 0x100)
            self.addCleanup(signal.close)

        def signals():
            return dict(guard_volume=guard.security.poll(),
                        **{name: signal.poll() for name, signal in controls.items()})

        diagnostics["before"] = signals()
        # A different visible row models a ranking that does not include the
        # revoked contributor. Only the volume-wide security signal can protect
        # the old aggregate here; checking the ranking alone is insufficient.
        ticket = guard.begin()
        page = guard.revalidate_rows(dict(items=[self.row("kept.bin")], total=1, next_offset=None))
        self.assertEqual(len(page["items"]), 1)
        try:
            with denied(alias, 0x100080) as evidence:
                self.assertTrue(evidence["matches"], evidence)
                with self.assertRaises(OSError) as denied_open:
                    with visibility.filesystem_errors():
                        visibility._current_metadata(self.root / "shared.bin", False)
                # Check the original publication boundary before any diagnostic
                # polling. A later notification must never turn this into a pass.
                immediate = guard.end(ticket)
                diagnostics["metadata_error"] = getattr(denied_open.exception, "winerror", None)
                diagnostics["publication_allowed"] = immediate
                diagnostics["writer_open"] = signals()
                diagnostics["writer_open_state"] = guard.check()
                self.assertEqual(diagnostics["metadata_error"], 5, diagnostics)
                self.assertFalse(immediate, diagnostics)
                self.assertEqual(guard.check()["visibility"], "unverified")
                self.assertEqual(guard.check()["reason"], "security_changed")
        finally:
            # The fixture restored its ACL and closed its retained WRITE_DAC
            # handle. Label both actions: this alone cannot prove which one
            # produced a notification. These are synthetic paths, no names leak.
            diagnostics["restored_and_closed"] = signals()
            diagnostics["restored_and_closed_state"] = guard.check()
            try:
                diagnostics["cleanup_probe"] = self.acl_writer_cleanup_probe(alias)
            except Exception as exc:
                diagnostics["cleanup_probe"] = dict(error=type(exc).__name__, winerror=getattr(exc, "winerror", None))
            print("snapshot_visibility_acl=" + json.dumps(diagnostics, sort_keys=True))
        probe = diagnostics["cleanup_probe"]
        self.assertNotIn("error", probe, probe)
        self.assertFalse(probe["before"], probe)
        for phase in ("writer_open", "writer_closed_before_restore"):
            self.assertEqual(probe[phase]["metadata_error"], 5, probe)
        self.assertIsNone(guard.begin())
        self.assertEqual(self.hidden, [])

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
        self.assertEqual(self.hidden, [])
        guard.close()
        second = self.guard()
        ticket = second.begin()
        second.names.close()
        self.assertFalse(second.end(ticket))
        self.assertEqual(second.check()["visibility"], "unverified")


if __name__ == "__main__":
    unittest.main()

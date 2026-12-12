from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from marvin.system.file_scope import FileScope
from marvin.system import snapshot_visibility as visibility


class Signal:
    def __init__(self):
        self.changed = False
        self.closed = False

    def poll(self):
        if self.closed:
            raise OSError("fixture handle lost")
        return self.changed

    def close(self):
        self.closed = True


class Names(Signal):
    def __init__(self):
        super().__init__()
        self.notices = []
        self.after_poll = None

    def poll(self):
        super().poll()
        notices, self.notices = self.notices, []
        if self.after_poll:
            self.after_poll()
        return notices

    def pending(self):
        super().poll()
        return bool(self.notices)


class SnapshotVisibilityTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "scope"
        self.root.mkdir()
        (self.root / "folder").mkdir()
        (self.root / "folder" / "one.bin").write_bytes(b"one")
        (self.root / "two.bin").write_bytes(b"two")
        self.scope = FileScope(base / "profile")
        self.token = self.scope.select(self.root)
        self.binding = visibility._Binding(self.root, self.root, "volume", (7, 100), (7, 100), (7, 10),
                                           (1, 2, 3), 1, frozenset(), b"scope SD", b"volume SD")
        self.capture = self.enterContext(patch.object(visibility, "_capture_binding", return_value=self.binding))
        self.security, self.attributes, self.data = Signal(), Signal(), Signal()
        self.names = Names()
        self.enterContext(patch.object(visibility, "_Signal", side_effect=[self.security, self.attributes, self.data]))
        self.native_names = visibility._Names
        self.enterContext(patch.object(visibility, "_Names", return_value=self.names))
        self.known = {".", "folder", "folder\\one.bin", "two.bin"}
        self.hidden = []

        def hide(relative):
            if relative not in self.known:
                return False
            self.hidden.append(relative)
            self.known = {p for p in self.known if p != relative and not p.startswith(relative + "\\")}
            return True

        self.guard = visibility.SnapshotVisibility(self.scope, self.token, invalidate=hide)
        self.addCleanup(self.guard.close)

    def row(self, relative, *, directory=False):
        path = self.root.joinpath(*relative.split("\\"))
        return dict(path=relative, file_id=str(path.stat().st_ino), directory=directory,
                    logical_bytes=0 if directory else path.stat().st_size)

    def current_metadata(self, path, directory):
        info = path.stat()
        return (7, info.st_ino), info.st_size, path.is_dir()

    def test_data_writes_and_volume_attributes_only_stale_historical_values(self):
        ticket = self.guard.begin()
        self.data.changed = True
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["visibility"], "verified")
        self.assertFalse(self.guard.check()["fresh"])
        second = self.guard.begin()
        self.attributes.changed = True
        self.assertTrue(self.guard.end(second))
        self.assertEqual(self.hidden, [])

    def test_external_security_change_invalidates_ticket_and_permanently_restricts_aggregates(self):
        ticket = self.guard.begin()
        self.security.changed = True
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["reason"], "security_changed")
        self.security.changed = False
        state = self.guard.check()
        self.assertEqual((state["visibility"], state["fresh"]), ("partial", False))
        self.assertTrue(self.guard.end(self.guard.begin()))
        self.assertEqual(self.hidden, [])
        self.names.notices = [(2, "folder")]
        self.assertEqual(self.guard.check()["reason"], "security_changed")
        self.assertEqual(self.hidden, ["folder"])
        self.capture.return_value = replace(self.binding, root_security=b"revoked")
        self.assertIsNone(self.guard.begin())
        self.assertEqual(self.guard.check()["reason"], "binding_changed")

    def test_security_after_stale_still_invalidates_publication_and_drains_names(self):
        self.data.changed = True
        ticket = self.guard.begin()
        self.security.changed = True
        self.names.notices = [(2, "folder")]
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.hidden, ["folder"])
        self.assertEqual(self.guard.check()["reason"], "security_changed")
        self.assertTrue(self.guard.end(self.guard.begin()))
        self.assertEqual(self.guard.failure, None)
        self.names.close()
        self.assertIsNone(self.guard.begin())
        self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")

    def test_final_publication_state_reports_post_retry_freshness_and_visibility(self):
        ticket = self.guard.begin()
        self.names.notices = [(2, "folder")]
        self.assertIsNone(self.guard.publication_state(ticket))
        retry = self.guard.begin()
        state = self.guard.publication_state(retry)
        self.assertFalse(state["fresh"])
        self.assertEqual(state["visibility"], "partial")
        self.assertEqual(state["reason"], "namespace_changed")
        self.assertIsNone(self.guard.publication_state(None))
        self.assertIsNone(self.guard.publication_state(visibility._Publication(object(), retry.generation)))

    def test_known_namespace_subtree_is_removed_once_and_siblings_survive(self):
        ticket = self.guard.begin()
        self.names.notices = [(4, "folder"), (4, "folder"), (2, "folder\\one.bin"), (5, "moved")]
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.hidden, ["folder"])
        self.assertEqual(self.known, {".", "two.bin"})
        self.assertEqual(self.guard.check()["visibility"], "partial")
        self.assertTrue(self.guard.end(self.guard.begin()))

    def test_unknown_addition_is_stale_but_unknown_deletion_hides_known_parent(self):
        self.names.notices = [(1, "new.bin"), (5, "new-folder")]
        self.assertEqual(self.guard.check()["visibility"], "verified")
        self.assertEqual(self.hidden, [])
        self.names.notices = [(2, "folder\\LONGNA~1.BIN")]
        self.assertEqual(self.guard.check()["visibility"], "partial")
        self.assertEqual(self.hidden, ["folder"])

    def test_archive_attribute_keeps_node_but_reparse_or_policy_failure_hides_it(self):
        self.names.notices = [(3, "folder")]
        with patch.object(visibility, "_current_metadata", side_effect=self.current_metadata):
            self.assertEqual(self.guard.check()["visibility"], "verified")
        self.assertEqual(self.hidden, [])
        self.names.notices = [(3, "folder")]
        with patch.object(visibility, "_current_metadata", side_effect=ValueError("reparse")):
            self.assertEqual(self.guard.check()["visibility"], "partial")
        self.assertEqual(self.hidden, ["folder"])

    def test_initially_denied_unknown_branch_does_not_block_accessible_totals(self):
        self.names.notices = [(3, "not-in-snapshot")]
        with patch.object(visibility, "_current_metadata", side_effect=PermissionError("initial denial")):
            self.assertEqual(self.guard.check()["visibility"], "verified")
        self.assertEqual(self.hidden, [])

    def test_pending_kernel_names_block_publication_until_bounded_drain(self):
        ticket = self.guard.begin()
        self.names.after_poll = lambda: self.names.notices.append((2, "folder"))
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["reason"], "namespace_pending")
        self.names.after_poll = None
        self.assertEqual(self.guard.check()["visibility"], "partial")
        self.assertTrue(self.guard.end(self.guard.begin()))

    def test_security_event_during_blocking_attribute_check_is_caught_before_release(self):
        ticket = self.guard.begin()
        self.names.notices = [(3, "folder")]

        def change_during_check(path, directory):
            self.security.changed = True
            return self.current_metadata(path, directory)

        with patch.object(visibility, "_current_metadata", side_effect=change_during_check):
            self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["reason"], "security_changed")

    def test_root_sd_principal_policy_volume_and_grant_changes_invalidate(self):
        for field, value in (("root_security", b"changed"), ("volume_security", b"changed"),
                             ("principal", (4, 5, 6)), ("permission", 2), ("volume", "new-volume"),
                             ("root_identity", (7, 999)), ("policy", frozenset({"new-private"}))):
            with self.subTest(field=field):
                # A fresh guard state represents a separate independent snapshot.
                self.guard.visibility = "verified"
                self.guard.reason = None
                self.capture.return_value = replace(self.binding, **{field: value})
                self.assertIsNone(self.guard.begin())
                self.assertEqual(self.guard.check()["reason"], "binding_changed")
        self.capture.return_value = self.binding
        self.assertIsNone(self.guard.begin())

    def drain(self, size):
        # Exercise the actual bounded drain on every OS. Only the kernel
        # completion queue is synthetic and permanently signalled.
        names = self.native_names.__new__(self.native_names)
        names.watch = Mock()
        event = Mock(WAIT_TIMEOUT=258, WAIT_OBJECT_0=0)
        event.WaitForSingleObject.return_value = 0
        files = Mock()
        files.GetOverlappedResult.return_value = size
        files.FILE_NOTIFY_INFORMATION.return_value = [(1, "private-name")]
        with patch.dict(sys.modules, win32event=event, win32file=files), patch.object(self.guard, "names", names):
            self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")
        return names.watch.arm.call_count

    def test_watch_gap_is_latched_before_close(self):
        self.assertEqual(self.drain(0), 0)
        self.guard.close()
        self.assertEqual(self.guard.failure["cause"], "watch_gap")
        self.assertEqual(self.guard.failure["api"], "GetOverlappedResult")

    def test_watch_batch_budget_is_distinct_from_gap_and_pending(self):
        self.assertEqual(self.drain(64), visibility._MAX_PAGES)
        self.assertEqual(self.guard.failure["cause"], "watch_budget")
        self.assertNotIn("private-name", str(self.guard.failure))

    def test_binding_failure_only_captures_numeric_error(self):
        error = OSError("private-secret")
        error.winerror = 5
        self.capture.side_effect = error
        self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")
        self.assertEqual(self.guard.failure["cause"], "binding_error")
        self.assertEqual(self.guard.failure["winerror"], 5)
        self.assertNotIn("private-secret", str(self.guard.failure))

    def test_invalid_notice_path_fails_closed_without_private_errors(self):
        self.names.notices = [(2, "..\\outside")]
        self.assertEqual(self.guard.check()["visibility"], "unverified")
        self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")
        self.assertNotIn("outside", str(self.guard.check()))
        self.assertEqual(self.guard.failure["cause"], "invalid_notice")

    def test_lost_watch_fails_closed(self):
        ticket = self.guard.begin()
        self.data.close()
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")
        self.assertEqual(self.guard.failure["cause"], "watch_lost")

    def test_native_callback_failure_fails_closed_without_private_errors(self):
        self.guard.invalidate = lambda _: (_ for _ in ()).throw(RuntimeError("private fixture path"))
        self.names.notices = [(2, "folder")]
        state = self.guard.check()
        self.assertEqual(state["visibility"], "unverified")
        self.assertEqual(state["reason"], "evidence_unavailable")
        self.assertNotIn("private", str(state))
        self.assertEqual(self.guard.failure["cause"], "native_invalidation")
        self.assertNotIn("private", str(self.guard.failure))

    def test_partial_arm_failure_releases_already_opened_notifications(self):
        security, attributes = Signal(), Signal()
        with patch.object(visibility, "_Signal", side_effect=[security, attributes]), \
                patch.object(visibility, "_Names", side_effect=OSError("fixture arm failure")):
            guard = visibility.SnapshotVisibility(self.scope, self.token)
        self.addCleanup(guard.close)
        self.assertEqual(guard.check()["reason"], "watch_unavailable")
        self.assertTrue(security.closed)
        self.assertTrue(attributes.closed)

    def test_excluded_private_namespace_does_not_hide_its_accessible_parent(self):
        self.guard.binding = replace(self.binding, policy=frozenset({self.root / "private"}))
        self.capture.return_value = self.guard.binding
        self.names.notices = [(2, "private\\secret.bin"), (4, "private")]
        state = self.guard.check()
        self.assertEqual(state["visibility"], "verified")
        self.assertEqual(self.hidden, [])

    def test_hidden_prefix_memory_is_bounded(self):
        self.names.notices = [(2, "folder")]
        with patch.object(visibility, "_MAX_HIDDEN_BYTES", 1):
            state = self.guard.check()
        self.assertEqual(state["visibility"], "unverified")
        self.assertEqual(state["reason"], "invalidation_budget")
        self.assertEqual(self.guard.hidden, set())

    def test_fresh_rows_check_identity_and_do_not_replace_historical_sizes(self):
        row = self.row("two.bin")
        (self.root / "two.bin").write_bytes(b"changed size")
        with patch.object(visibility, "_current_metadata", side_effect=self.current_metadata):
            ticket = self.guard.begin()
            page = self.guard.revalidate_rows(dict(items=[row], total=1, next_offset=None, revision=1))
        self.assertEqual(page["items"], [row])
        self.assertEqual(page["items"][0]["logical_bytes"], 3)
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.hidden, [])

    def test_denied_ancestor_hides_whole_contributing_subtree_and_invalidates_page_totals(self):
        rows = [self.row("folder\\one.bin"), self.row("two.bin")]

        def metadata(path, directory):
            if path == self.root / "folder":
                raise PermissionError("private path must never appear in result")
            return self.current_metadata(path, directory)

        with patch.object(visibility, "_current_metadata", side_effect=metadata):
            ticket = self.guard.begin()
            page = self.guard.revalidate_rows(dict(items=rows, total=2, next_offset=2, revision=1))
        self.assertEqual(page["items"], [rows[1]])
        self.assertIsNone(page["total"])
        self.assertIsNone(page["next_offset"])
        self.assertEqual(self.hidden, ["folder"])
        self.assertFalse(self.guard.end(ticket))

    def test_changed_identity_is_withheld_even_without_a_consumed_notice(self):
        row = self.row("two.bin")
        row["file_id"] = "99999"
        with patch.object(visibility, "_current_metadata", side_effect=self.current_metadata):
            page = self.guard.revalidate_rows(dict(items=[row], total=1, next_offset=None))
        self.assertEqual(page["items"], [])
        self.assertEqual(self.hidden, ["two.bin"])

    def test_already_hidden_row_cannot_revoke_surviving_siblings_during_retry(self):
        row = self.row("folder\\one.bin")
        self.names.notices = [(2, "folder")]
        self.guard.check()
        with patch.object(visibility, "_pin", side_effect=AssertionError("must not reopen hidden name")):
            page = self.guard.revalidate_rows(dict(items=[row], total=1, next_offset=None))
        self.assertEqual(page["items"], [])
        self.assertIsNone(page["total"])
        self.assertEqual(self.guard.check()["visibility"], "partial")

    def test_malformed_or_out_of_scope_page_never_reaches_path_open(self):
        with patch.object(visibility, "_current_metadata") as opened:
            for relative in ("..\\other", "C:\\outside", "\\outside", "a/b", "a:stream"):
                with self.subTest(relative=relative), self.assertRaises(ValueError):
                    self.guard.revalidate_rows(dict(items=[dict(path=relative)]))
            with self.assertRaises(ValueError):
                self.guard.revalidate_rows(dict(items=[{}] * 257))
            with self.assertRaises(ValueError):
                self.guard.revalidate_rows(dict(items=[None]))
            with self.assertRaises(ValueError):
                self.guard.revalidate_rows(None)
            opened.assert_not_called()

    def test_closed_guard_cannot_publish_and_releases_all_handles(self):
        ticket = self.guard.begin()
        self.guard.close()
        self.guard.close()
        self.assertFalse(self.guard.end(ticket))
        self.assertTrue(all(w.closed for w in (self.security, self.attributes, self.names, self.data)))
        self.assertEqual(self.guard.revalidate_rows(dict(items=[self.row("two.bin")])),
                         dict(items=[], total=None, next_offset=None, revision=None))


if __name__ == "__main__":
    unittest.main()

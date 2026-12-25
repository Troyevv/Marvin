from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_external_security_change_permanently_revokes_generation(self):
        ticket = self.guard.begin()
        self.security.changed = True
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["reason"], "security_changed")
        self.security.changed = False  # A new/quiet watch cannot repair old authority.
        self.assertIsNone(self.guard.begin())
        self.assertEqual(self.hidden, [])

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

    def test_invalid_notice_path_fails_closed_without_private_errors(self):
        self.names.notices = [(2, "..\\outside")]
        self.assertEqual(self.guard.check()["visibility"], "unverified")
        self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")
        self.assertNotIn("outside", str(self.guard.check()))

    def test_lost_watch_fails_closed(self):
        ticket = self.guard.begin()
        self.data.close()
        self.assertFalse(self.guard.end(ticket))
        self.assertEqual(self.guard.check()["reason"], "evidence_unavailable")

    def test_native_callback_failure_fails_closed_without_private_errors(self):
        self.guard.invalidate = lambda _: (_ for _ in ()).throw(RuntimeError("private fixture path"))
        self.names.notices = [(2, "folder")]
        state = self.guard.check()
        self.assertEqual(state["visibility"], "unverified")
        self.assertEqual(state["reason"], "evidence_unavailable")
        self.assertNotIn("private", str(state))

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

    def test_empty_directory_added_during_historical_scan_only_marks_stale(self):
        self.guard.prepare_historical()
        (self.root / "new").mkdir()
        self.names.notices = [(1, "new")]
        result = self.guard.check()
        self.assertFalse(result["fresh"])
        self.assertEqual(result["visibility"], "verified", result)
        (self.root / "new" / "unverified").mkdir()
        self.names.notices = [(5, "new")]
        self.assertEqual(self.guard.check()["visibility"], "unverified")

    def test_historical_write_and_vanished_temp_parent_keep_ticket_but_report_stale(self):
        self.guard.prepare_historical()
        ticket = self.guard.begin()
        self.data.changed = True
        self.names.notices = [(1, r"vanished\temporary.txt")]
        state = self.guard.publication_state(ticket)
        self.assertFalse(state["fresh"])
        self.assertEqual(state["visibility"], "verified")

    def test_new_populated_temp_tree_checks_nested_profile_markers(self):
        self.guard.prepare_historical()
        child = self.root / "created" / "child"
        child.mkdir(parents=True)
        (child / "temp").touch()
        self.names.notices = [(1, "created")]
        self.assertEqual(self.guard.check()["visibility"], "verified")
        (child / "core.sqlite").touch()
        (child / "settings.json").touch()
        self.names.notices = [(1, "created")]
        self.assertEqual(self.guard.check()["visibility"], "unverified")

    def test_historical_acl_event_after_prior_staleness_rejects_ticket_without_hiding_totals(self):
        self.guard.prepare_historical()
        self.data.changed = True
        self.security.rearm = lambda: setattr(self.security, "changed", False)
        for _ in range(2):
            ticket = self.guard.begin()
            self.assertIsNotNone(ticket)
            self.security.changed = True
            self.assertIsNone(self.guard.publication_state(ticket))
            self.assertEqual(self.guard.check()["visibility"], "verified")
        self.assertTrue(self.guard.end(self.guard.begin()))

    def test_private_create_then_replace_coalesces_before_identity_check(self):
        from unittest.mock import Mock

        path = self.root.parent / "profile"
        # A second change has already happened while the first notification
        # was latched. FindNext can therefore signal immediately on rearm.
        old, new = Signal(), Signal()
        old.changed = True
        old.rearm = lambda: None
        self.guard.private_watches = [old]
        self.guard.private = {path: (7, 50)}
        self.guard.policy_generation = self.scope.private_roots.generation
        self.guard.private_reader = Mock()
        self.guard.private_reader.status.return_value = {"state": "completed"}
        with patch.object(self.guard, "_private_binding", return_value=self.guard.private), \
                patch.object(visibility, "_Signal", return_value=new):
            self.assertFalse(self.guard._policy_changed())
            self.assertTrue(old.closed)
            self.assertFalse(new.closed)
            self.guard.private_reader.verify_private.assert_called_once_with(path)

    def test_restored_private_policy_does_not_resurrect_generation(self):
        self.guard.prepare_historical()
        ticket = self.guard.begin()
        outside = self.root.parent / "private"
        self.scope.private_roots.add(outside)
        self.scope.private_roots.discard(outside)
        self.assertFalse(self.guard.end(ticket))
        self.assertIsNone(self.guard.begin())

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

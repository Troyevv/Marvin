"""Bounded ordinary-user candidate retention and stale-page invalidation."""

import os
import unittest
from unittest.mock import patch

from marvin.system import directory_analytics as a


def record(name, fid, directory=False, size=7):
    return (name, str(fid), directory, 0 if directory else size, None, 0, None, "other", False)


class CandidateRetention(unittest.TestCase):
    def setUp(self):
        self.ram = a.DirectoryAnalytics()

    def add(self, ticket, folder, rows, seq=0, eof=True, epoch=1, token="scope"):
        self.ram.observe(token, epoch, ticket, folder, rows, eof, sequence=seq, folder_fid=str(ticket))

    def test_partial_pages_can_be_observed_before_eof_and_duplicates_are_idempotent(self):
        self.add(7, "books", [record("first", 1)], eof=False)
        self.add(7, "books", [record("first", 1)], eof=False)
        branch, = self.ram.evidence("scope", 1)
        self.assertFalse(branch.folders[0].complete)
        self.add(7, "books", [record("second", 2)], seq=1)
        self.add(7, "books", [record("stale", 3)], seq=2)
        branch, = self.ram.evidence("scope", 1)
        self.assertEqual(len(branch.folders[0].members), 2)
        self.assertTrue(branch.folders[0].complete)
        self.add(8, "books", [record("current", 5)], epoch=2)
        self.add(6, "books", [record("old-grant", 3)], epoch=1)
        self.assertEqual(self.ram.evidence("scope", 1), ())
        self.assertEqual([r["path"] for r in self.ram.candidates("scope", 2)], [os.path.join("books","current")])

    def test_revoked_subtree_fences_inflight_pages_and_keeps_independent_tree(self):
        branch = os.path.join("games", "logs")
        self.add(1, "games", [record("logs", 2, True),record("notes", 3)])
        self.add(2, branch, [record("old", 4)], eof=False)
        self.add(3, "photos", [record("photo", 6)])
        self.ram.discard_folder("scope",1,branch,10)
        self.add(2, branch, [record("late", 7)], seq=1)
        self.add(9, os.path.join(branch, "nested"), [record("late2", 8)])
        branches = {b.path: b for b in self.ram.evidence("scope",1)}
        self.assertEqual(len(branches["games"].folders),1)
        self.assertFalse(branches["games"].folders[0].complete)
        self.assertTrue(branches["photos"].folders[0].complete)
        self.assertNotIn("late", repr(branches))
        self.add(11,branch,[record("renewed",9)])
        self.assertIn("renewed", repr(self.ram.evidence("scope",1)))
        self.ram.discard_folder("scope",1,".",12)
        self.add(12,branch,[record("replayed",9)])
        self.assertEqual(self.ram.evidence("scope",1), ())

    def test_ram_is_bounded_by_scope_directory_and_member_counts(self):
        with (patch.object(a,"MAX_SCOPES",2), patch.object(a,"MAX_DIRECTORIES",4),
              patch.object(a,"MAX_MEMBERS",8),patch.object(a,"MAX_DIRECTORY_MEMBERS",3)):
            for token in ("old", "first", "second"):
                for i in range(10):
                    self.add(i+1, f"dir-{i}", [record(str(j), 100+j, size=i+j) for j in range(12)], token=token)
            self.assertEqual(self.ram.evidence("old",1), ())
            for token in ("first","second"):
                scope = self.ram._scope(token,1)
                self.assertLessEqual(len(scope.folders),4)
                self.assertLessEqual(sum(len(d.members) for d in scope.folders.values()),8)
                self.assertEqual(scope.members, sum(len(d.members) for d in scope.folders.values()))
                self.assertTrue(all(not folder.complete for b in self.ram.evidence(token,1) for folder in b.folders))
                self.assertLessEqual(len(self.ram.candidates(token,1)),32)

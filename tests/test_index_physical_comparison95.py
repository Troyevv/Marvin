"""Acceptance scoring for observations taken on the owner's physical disk."""
import unittest

from index_physical_comparison95 import summarize


def observation(pair, app, useful, walk, durable="", coverage="matched"):
    return dict(pair=str(pair), app=app, coverage=coverage, useful=str(useful),
                walk=str(walk), durable=str(durable))


class PhysicalComparisonTests(unittest.TestCase):
    def test_limit_applies_to_both_medians_and_reports_persistence_separately(self):
        rows = [r for pair, base, candidate in [(1, 10, 8), (2, 20, 25), (3, 30, 70)]
                for r in (observation(pair, "windirstat", base, 100),
                          observation(pair, "marvin", candidate, 126, 150 + pair))]
        score = summarize(rows)
        self.assertEqual(score["complete_pairs"], 3)
        self.assertEqual(score["milestones"]["useful"]["ratio"], 1.25)
        self.assertTrue(score["milestones"]["useful"]["within_limit"])
        self.assertEqual(score["milestones"]["walk"]["ratio"], 1.26)
        self.assertEqual(score["result"], "over_limit")
        self.assertEqual(score["marvin_durable_median_s"], 152)

    def test_missing_or_different_scope_cannot_produce_a_passing_result(self):
        rows = [observation(1, "windirstat", 5, 6), observation(1, "marvin", 4, 5, 9),
                observation(2, "windirstat", 5, 6),
                observation(3, "windirstat", 5, 6), observation(3, "marvin", 4, 5, 9, "different"),
                observation(4, "windirstat", 5, 6), observation(4, "marvin", 3, 4)]
        self.assertEqual(summarize(rows)["result"], "incomplete")
        self.assertEqual(summarize(rows)["incomplete_pairs"], ["2", "3", "4"])

    def test_duplicate_invalid_and_impossible_observations_are_rejected(self):
        sample = observation(1, "marvin", 1, 2, 3)
        for rows in ([sample, sample], [observation(1, "marvin", 1, 4, 2)],
                     [observation(1, "marvin", "nan", 2, 3)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                summarize(rows)

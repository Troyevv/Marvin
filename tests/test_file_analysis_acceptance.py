import unittest

from file_analysis_acceptance import summarize


def observations():
    rows = []
    for pair in range(3):
        for app in ("marvin", "windirstat"):
            rows.append(dict(pair=str(pair + 1), app=app, version="candidate-sha" if app == "marvin" else "2.2.2",
                             scope="C:\\", token="ordinary", cache="warm", coverage="matched",
                             order=str(1 if (app == "marvin") == (pair % 2 == 0) else 2),
                             files="100000", directories="1000", logical_bytes="9000000", allocated_bytes="10000000",
                             allocation_model="unique", useful_s="1.25" if app == "marvin" else "1",
                             walk_s="6.25" if app == "marvin" else "5", publication_s="6.3",
                             peak_private_bytes="300000000", cpu_s="4", process_read_bytes="10000",
                             device_active_percent="25", drilldown_ms="2"))
    return rows


class AcceptanceScore(unittest.TestCase):
    def test_three_real_complete_pairs_use_the_inclusive_ratio_boundary(self):
        result = summarize(observations())
        self.assertEqual(result["result"], "within_limit")
        self.assertEqual(result["milestones"]["walk_s"]["ratio"], 1.25)

    def test_slow_candidate_is_not_hidden_by_full_publication_time(self):
        rows = observations()
        for row in rows:
            if row["app"] == "marvin":
                row.update(walk_s="8", publication_s="8.1")
        self.assertEqual(summarize(rows)["result"], "over_limit")

    def test_missing_resource_and_different_counts_remain_incomplete(self):
        for key, value in (("files", "99999"), ("device_active_percent", ""), ("cache", "cold"),
                           ("version", "2.2.1"), ("coverage", "different")):
            with self.subTest(key=key):
                rows = observations()
                rows[1][key] = value
                self.assertEqual(summarize(rows)["result"], "incomplete")

    def test_one_pair_and_biased_order_cannot_pass(self):
        self.assertEqual(summarize(observations()[:2])["result"], "incomplete")
        rows = observations()
        for row in rows:
            row["order"] = "1" if row["app"] == "marvin" else "2"
        self.assertEqual(summarize(rows)["result"], "incomplete")

    def test_invalid_numbers_and_impossible_publication_are_rejected(self):
        for key, value in (("walk_s", "nan"), ("useful_s", "-1"), ("publication_s", "0.1"), ("device_active_percent", "101")):
            rows = observations()
            rows[0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize(rows)

    def test_unknown_physical_size_is_explicit_not_zero(self):
        rows = observations()
        for row in rows:
            row.update(allocation_model="unknown", allocated_bytes="")
        self.assertEqual(summarize(rows)["result"], "within_limit")
        rows[0]["allocated_bytes"] = "0"
        self.assertEqual(summarize(rows)["result"], "incomplete")

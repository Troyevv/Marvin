import unittest
from unittest.mock import patch

from timing import measure


class TimingTests(unittest.TestCase):
    def test_partial_rerun_counts_only_the_jobs_that_executed(self):
        def stamp(second):
            return f"2026-12-04T06:00:{second:02d}Z"

        def job(identifier, name, created, start, end, result="success"):
            return dict(id=identifier, name=name, conclusion=result, created_at=stamp(created),
                        started_at=stamp(start), completed_at=stamp(end))

        first = [job(1, "scope", 0, 1, 5), job(2, "worker", 6, 7, 17, "failure"),
                 job(3, "PR gate", 18, 19, 20, "failure")]
        second = [job(4, "scope", 30, 1, 5), job(5, "worker", 30, 32, 40),
                  job(6, "PR gate", 41, 42, 44)]
        run = dict(run_attempt=2, head_sha="revision", event="pull_request",
                   conclusion="success", created_at=stamp(0))
        with patch("timing.api", return_value=run), patch("timing.pages", side_effect=[first, second]):
            report = measure("owner/repo", 123, stamp(0))
        self.assertEqual(report["runner_seconds"], 25)
        self.assertEqual(report["push_to_gate_s"], 44)
        self.assertEqual([j["job"] for j in report["jobs"]],
                         ["scope", "worker", "PR gate", "worker", "PR gate"])


class TimingSeriesTests(unittest.TestCase):
    def test_historical_full_runs_exceed_the_budget_even_without_reattempts(self):
        import csv
        from pathlib import Path
        from timing_series import report

        with Path(__file__).with_name("pr-102.csv").open(encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual([int(r["number"]) for r in rows], list(range(485, 515)))
        series = report(rows)
        self.assertEqual(sum(v["results"].get("cancelled", 0) for v in series.values()), 4)
        self.assertFalse(series["docs"]["exceeds_budget"])
        self.assertIsNone(series["UI"]["exceeds_budget"])
        wide = series["full"]
        self.assertEqual(wide["reruns"], 3)
        self.assertTrue(wide["exceeds_budget"])
        self.assertGreater(wide["first_gate_from_push_s"]["p50"], 600)
        self.assertGreater(wide["final_gate_from_push_s"]["p95"], 900)
        self.assertEqual(wide["updater_wait_s"]["p50"], 2)
        self.assertEqual(wide["updater_exec_s"]["p50"], 1678)

    def test_thresholds_and_unverified_start(self):
        from timing_series import report

        row = dict(profile="test", run="1", attempts="1", result="success", runner_s="42",
                   push="2026-12-06T00:00:00Z", created="2026-12-06T00:00:20Z",
                   first_gate="2026-12-06T00:10:00Z", gate="2026-12-06T00:10:00Z", updater_result="")
        slow = dict(row, run="3", gate="2026-12-06T00:15:00Z", attempts="2")
        rows = [row, dict(row, run="2"), slow]
        self.assertFalse(report(rows)["test"]["exceeds_budget"])
        self.assertTrue(report([*rows[:2], dict(slow, gate="2026-12-06T00:15:01Z")])["test"]["exceeds_budget"])
        partial = report([row, dict(slow, push="")])["test"]
        self.assertIsNone(partial["exceeds_budget"])
        self.assertEqual(partial["final_gate_from_push_s"]["n"], 1)
        self.assertEqual(partial["final_gate_from_creation_s"]["n"], 2)
        with self.assertRaises(ValueError):
            report([row, row])
        with self.assertRaises(ValueError):
            report([dict(row, gate=row["created"])])


class FirstAttemptTests(unittest.TestCase):
    def test_partial_rerun_does_not_change_rate(self):
        from first_attempt import sample, summarize
        start = "2026-12-14T01:00:00Z"
        run = dict(created_at=start, id=1, run_attempt=2, conclusion="success")
        gate = dict(name="PR gate", conclusion="failure", runner_id=1, created_at=start,
                    started_at="2026-12-14T01:00:03Z", completed_at="2026-12-14T01:00:15Z")
        failed = sample(run, [gate])
        self.assertEqual(failed["queue_s"], 3)
        self.assertEqual(failed["runner_minutes"], 0.2)
        cancelled = sample(dict(run, id=2), [dict(gate, conclusion="cancelled")], "superseded")
        report = summarize([failed, cancelled])
        self.assertEqual((report["successes"], report["attempts"]), (0, 1))
        self.assertEqual(report["exclusions"], {2: "superseded"})
        with self.assertRaises(ValueError):
            summarize([failed, failed])

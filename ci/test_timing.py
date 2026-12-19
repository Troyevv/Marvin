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
        with patch("timing.api", return_value=run), patch("timing.pages", side_effect=[first, second]):
            self.assertIsNone(measure("owner/repo", 123)["push_to_gate_s"])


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

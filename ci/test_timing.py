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

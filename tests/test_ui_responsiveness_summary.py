"""Evidence aggregation must not confuse the Windows venv redirector with runtime."""
import json
from pathlib import Path
import tempfile
import unittest

from ui_responsiveness_summary import distribution, summarize


class NativeEvidenceSummaryTests(unittest.TestCase):
    def test_percentile_uses_nearest_rank(self):
        self.assertIsNone(distribution([]))
        self.assertEqual(distribution(range(1, 21)), {"n": 20, "p50": 10.5, "p95": 19, "max": 20})

    def test_runtime_is_attributed_from_bootstrap_not_redirector(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for theme in ("marvin", "covas"):
            (root / f"{theme}-ui.jsonl").write_text(json.dumps({
                "kind": "constructed", "pid": 300, "ms": 20,
            }) + "\n", encoding="utf-8")
            (root / f"{theme}-runtime.log").write_text("INFO Runtime started pid=200 port=12345\n", encoding="utf-8")
            samples = [{"pid": pid, "at": at, "cpu": cpu, "rss": mib * 2**20, "threads": 4}
                       for at, cpu in ((0, 0), (30, 3))
                       for pid, mib in ((100, 4), (200, 200), (300, 320))]
            (root / f"{theme}-resources.json").write_text(json.dumps({
                "exit": 0, "samples": samples,
            }), encoding="utf-8")
        result = summarize(root)
        for output in result.values():
            self.assertEqual(output["processes"]["runtime"]["rss_mib"]["p50"], 200)
            self.assertEqual(output["processes"]["ui"]["rss_mib"]["p50"], 320)
            self.assertEqual(output["processes"]["runtime"]["tail_30s_cpu_one_core_percent"], 10)
            self.assertEqual(output["exit"], 0)


if __name__ == "__main__":
    unittest.main()

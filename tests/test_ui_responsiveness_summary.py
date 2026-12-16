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
                "kind": "constructed", "pid": 300, "ms": 20, "at": 10.5,
            }) + "\n" + json.dumps({"kind": "walk_begin", "at": 11.5}) + "\n", encoding="utf-8")
            (root / f"{theme}-runtime.log").write_text("INFO Runtime started pid=200 port=12345\n", encoding="utf-8")
            samples = [{"pid": pid, "at": at, "cpu": cpu, "rss": mib * 2**20, "threads": 4}
                       for at, cpu in ((0, 0), (30, 3))
                       for pid, mib in ((100, 4), (200, 200), (300, 320))]
            (root / f"{theme}-resources.json").write_text(json.dumps({
                "exit": 0, "samples": samples, "started": 10,
            }), encoding="utf-8")
        result = summarize(root)
        for output in result.values():
            self.assertEqual(output["processes"]["runtime"]["rss_mib"]["p50"], 200)
            self.assertEqual(output["processes"]["ui"]["rss_mib"]["p50"], 320)
            self.assertEqual(output["processes"]["runtime"]["tail_30s_cpu_one_core_percent"], 10)
            self.assertEqual(output["exit"], 0)
            self.assertEqual(output["process_to_panel_ms"], 500)
            self.assertEqual(output["process_to_initial_status_ready_ms"], 1500)
            self.assertEqual(output["gpu_collection"], "not_collected")


    def test_gpu_missing_samples_and_collector_failure_remain_explicit(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for theme in ("marvin", "covas"):
            (root / f"{theme}-ui.jsonl").write_text(
                json.dumps({"kind": "constructed", "pid": 300, "ms": 20}) + "\n" +
                json.dumps({"kind": "tail_begin", "state": "hidden"}), encoding="utf-8")
            (root / f"{theme}-runtime.log").write_text("Runtime started pid=200 port=12345", encoding="utf-8")
            samples = [{"pid": pid, "at": at, "cpu": at / 10, "rss": 2**20, "threads": 4}
                       for pid in (100, 200, 300) for at in (0, 30)]
            (root / f"{theme}-resources.json").write_text(json.dumps({
                "exit": 0, "samples": samples, "gpu_exit": 1, "tail_state": "hidden"}), encoding="utf-8")
            rows = [{"timestamp": f"2026-12-16T00:00:{at:02d}+00:00", "pid": 300,
                     "engine_sum_percent": None, "engine_max_percent": None,
                     "dedicated_bytes": 5 * 2**20, "shared_bytes": None} for at in (1, 40)]
            rows += [{"counter_warning_count": 2}, {"error": "collector stopped early"}]
            (root / f"{theme}-gpu.jsonl").write_text(
                "\n".join(json.dumps(row) for row in rows), encoding="utf-8")
        for output in summarize(root).values():
            ui = output["processes"]["ui"]
            self.assertEqual(output["exit"], 0)
            self.assertEqual(output["gpu_exit"], 1)
            self.assertEqual(output["gpu_collection"], "incomplete")
            self.assertEqual(output["gpu_errors"], ["collector stopped early"])
            self.assertEqual(output["tail_begin"], ["hidden"])
            self.assertIsNone(ui["gpu"]["engine_sum_percent"])
            self.assertIsNone(ui["gpu"]["shared_mib"])
            self.assertEqual(ui["gpu"]["dedicated_mib"]["p50"], 5)
            self.assertEqual(ui["tail_30s_gpu"]["dedicated_mib"]["n"], 1)
            self.assertNotIn("gpu", output["processes"]["runtime"])
        # Exit zero alone is insufficient: interrupted collectors may have no
        # final record. Counter warnings with valid samples remain explicit.
        for theme in ("marvin", "covas"):
            resource = root / f"{theme}-resources.json"
            saved = json.loads(resource.read_text(encoding="utf-8"))
            saved["gpu_exit"] = 0
            resource.write_text(json.dumps(saved), encoding="utf-8")
            gpu_file = root / f"{theme}-gpu.jsonl"
            gpu_file.write_text(json.dumps({"counter_warning_count": 3}), encoding="utf-8")
        self.assertTrue(all(row["gpu_collection"] == "incomplete" for row in summarize(root).values()))
        for theme in ("marvin", "covas"):
            (root / f"{theme}-gpu.jsonl").write_text(
                json.dumps({"completed": True, "sample_sets": 2, "counter_warning_count": 3}), encoding="utf-8")
        for output in summarize(root).values():
            self.assertEqual(output["gpu_collection"], "complete")
            self.assertEqual(output["gpu_counter_warning_count"], 3)
            self.assertNotIn("gpu", output["processes"]["ui"])


if __name__ == "__main__":
    unittest.main()

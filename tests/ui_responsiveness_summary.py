"""Summarize native probe evidence without publishing local profiles or machine data."""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import statistics


def distribution(values):
    values = sorted(values)
    if not values:
        return None
    return {"n": len(values), "p50": round(statistics.median(values), 3),
            "p95": round(values[max(0, math.ceil(len(values) * .95) - 1)], 3),
            "max": round(values[-1], 3)}


def summarize(directory):
    result = {}
    for theme in ("marvin", "covas"):
        rows = [json.loads(line) for line in (directory / f"{theme}-ui.jsonl").read_text().splitlines()]
        output = {kind: distribution([row["ms"] for row in rows if row["kind"] == kind])
                  for kind in ("constructed", "heartbeat", "navigation_handler", "tab_handler",
                               "navigation_frame", "navigation_ready", "navigation_ready_frame")}
        output["walk"] = [row for row in rows if row["kind"] in {"walk_complete", "walk_failed"}]
        output["walk"] = [{k: v for k, v in row.items() if k != "at"} for row in output["walk"]]
        output["requests_queue_ms"] = distribution([row["queue_ms"] for row in rows if row["kind"] == "request"])
        output["requests_work_ms"] = distribution([row["work_ms"] for row in rows if row["kind"] == "request"])
        output["pages"] = {}
        for row in rows:
            if row["kind"] in {"navigation_handler", "navigation_ready", "navigation_ready_frame"}:
                output["pages"].setdefault(row["screen"], {}).setdefault(row["kind"], []).append(round(row["ms"], 3))
        resources = json.loads((directory / f"{theme}-resources.json").read_text())
        samples = resources["samples"]
        # Includes process bootstrap, UI construction and the real opening path.
        # The ready marker is observed at 200 ms polling granularity; it is not
        # a hardware-input latency or a cold OS-cache measurement.
        for marker, label in (("constructed", "process_to_panel_ms"),
                              ("walk_begin", "process_to_initial_status_ready_ms")):
            event = next((row for row in rows if row["kind"] == marker and "at" in row), None)
            output[label] = (round((event["at"] - resources["started"]) * 1000, 3)
                             if event is not None and "started" in resources else None)
        ui_pid = next(row["pid"] for row in rows if row["kind"] == "constructed")
        # Windows venv python.exe is a small redirector process, not runtime.
        # Use the production bootstrap's PID rather than the Popen wrapper PID.
        runtime_log = (directory / f"{theme}-runtime.log").read_text(encoding="utf-8", errors="replace")
        runtime_pid = int(re.search(r"Runtime started pid=(\d+)", runtime_log).group(1))
        output["exit"] = resources["exit"]
        output["tail_state"] = resources.get("tail_state", "visible")
        output["tail_begin"] = [row["state"] for row in rows if row["kind"] == "tail_begin"]
        gpu_file = directory / f"{theme}-gpu.jsonl"
        gpu_rows = ([json.loads(line) for line in gpu_file.read_text(encoding="utf-8").splitlines()]
                    if gpu_file.exists() else [])
        output["gpu_exit"] = resources.get("gpu_exit")
        output["gpu_errors"] = [row["error"] for row in gpu_rows if "error" in row]
        output["gpu_counter_warning_count"] = sum(row.get("counter_warning_count", 0) for row in gpu_rows)
        output["gpu_timed_out"] = resources.get("gpu_timed_out", False)
        output["gpu_collection"] = ("not_collected" if output["gpu_exit"] is None else
                                    "complete" if output["gpu_exit"] == 0 and not output["gpu_errors"]
                                    and not output["gpu_timed_out"]
                                    and any(row.get("completed") for row in gpu_rows) else "incomplete")
        # Per-process counters are cumulative. Normalize against all logical
        # processors only when a CPU count is explicitly supplied by the caller.
        output["processes"] = {}
        for name, pid in (("runtime", runtime_pid), ("ui", ui_pid)):
            own = [sample for sample in samples if sample["pid"] == pid]
            tail = [sample for sample in own if sample["at"] >= own[-1]["at"] - 30]
            elapsed = tail[-1]["at"] - tail[0]["at"]
            output["processes"][name] = {
                "rss_mib": distribution([sample["rss"] / 2**20 for sample in own]),
                "tail_30s_cpu_one_core_percent": round(100 * (tail[-1]["cpu"] - tail[0]["cpu"]) / elapsed, 3),
                "tail_30s_rss_start_mib": round(tail[0]["rss"] / 2**20, 3),
                "tail_30s_rss_end_mib": round(tail[-1]["rss"] / 2**20, 3),
                "threads_max": max(sample["threads"] for sample in own),
            }
            gpu_own = [row for row in gpu_rows if row.get("pid") == pid]
            if gpu_own:
                end = datetime.fromisoformat(gpu_own[-1]["timestamp"]).timestamp()
                gpu_tail = [row for row in gpu_own
                            if datetime.fromisoformat(row["timestamp"]).timestamp() >= end - 30]
                for label, group in (("gpu", gpu_own), ("tail_30s_gpu", gpu_tail)):
                    output["processes"][name][label] = {
                        key.replace("_bytes", "_mib"): distribution(
                            [row[key] / scale for row in group if row.get(key) is not None])
                        for key, scale in (("engine_sum_percent", 1), ("engine_max_percent", 1),
                                           ("dedicated_bytes", 2**20), ("shared_bytes", 2**20))}
        result[theme] = output
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.directory), ensure_ascii=False, indent=2))

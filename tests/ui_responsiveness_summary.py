"""Summarize native probe evidence without publishing local profiles or machine data."""
import argparse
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
        ui_pid = next(row["pid"] for row in rows if row["kind"] == "constructed")
        # Windows venv python.exe is a small redirector process, not runtime.
        # Use the production bootstrap's PID rather than the Popen wrapper PID.
        runtime_log = (directory / f"{theme}-runtime.log").read_text(encoding="utf-8", errors="replace")
        runtime_pid = int(re.search(r"Runtime started pid=(\d+)", runtime_log).group(1))
        output["exit"] = resources["exit"]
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
        result[theme] = output
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.directory), ensure_ascii=False, indent=2))

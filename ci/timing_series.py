"""Summarize saved PR CI timestamps. No network access or effect on PR gate."""
import argparse
from collections import Counter
import csv
import json
import math
from statistics import median

from timing import seconds


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return dict(n=len(ordered), p50=median(ordered), p95=ordered[math.ceil(.95 * len(ordered)) - 1])


def summarize(rows):
    """Use one final result per run. Never mix workflow creation with verified push."""
    counts = Counter(row["result"] for row in rows)
    successful = [row for row in rows if row["result"] == "success"]
    verified = [row for row in successful if row["push"]]
    push = distribution(seconds(row["push"], row["gate"]) for row in verified)
    return dict(
        runs=len(rows), results=dict(counts), reruns=sum(int(row["attempts"]) - 1 for row in rows),
        runner_seconds=sum(int(row["runner_s"]) for row in rows),
        first_gate_from_push_s=distribution(seconds(row["push"], row["first_gate"]) for row in verified),
        final_gate_from_push_s=push,
        final_gate_from_creation_s=distribution(seconds(row["created"], row["gate"]) for row in successful),
        updater_wait_s=distribution(int(row["updater_wait_s"]) for row in rows
                                    if row["updater_result"] == "success"),
        updater_exec_s=distribution(int(row["updater_s"]) for row in rows
                                    if row["updater_result"] == "success"),
        missing_push=len(successful) - len(verified),
        exceeds_budget=None if len(verified) != len(successful) or not push else push["p50"] > 600 or push["p95"] > 900,
    )


def report(rows):
    rows = list(rows)
    if not rows or len({row["run"] for row in rows}) != len(rows):
        raise ValueError("Expected one row per PR CI run")
    for row in rows:
        if row["result"] not in {"success", "failure", "cancelled"}:
            raise ValueError(f"Unexpected result for run {row['run']}")
        if row["result"] != "cancelled":
            times = [row["push"], row["created"], row["first_gate"], row["gate"]]
            if not all(times[1:]) or any(a and seconds(a, b) < 0 for a, b in zip(times, times[1:])):
                raise ValueError(f"Invalid chronology for run {row['run']}")
    return {profile: summarize([row for row in rows if row["profile"] == profile])
            for profile in sorted({row["profile"] for row in rows})}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file")
    args = parser.parse_args()
    with open(args.csv_file, encoding="utf-8", newline="") as source:
        print(json.dumps(report(csv.DictReader(source)), indent=2))

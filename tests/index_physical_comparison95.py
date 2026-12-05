"""Score paired owner-observed timings. Each input file describes one comparable scope."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median

MILESTONES = ("useful", "walk")
REFERENCE = "windirstat"
CANDIDATE = "marvin"
LIMIT = 1.25


def seconds(row, field):
    value = row[field].strip()
    if not value:
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be a positive elapsed time in seconds")
    return number


def summarize(rows):
    pairs = {}
    for row in rows:
        pair = row["pair"].strip()
        app = row["app"].strip()
        coverage = row["coverage"].strip()
        if not pair or app not in (REFERENCE, CANDIDATE) or coverage not in ("matched", "different"):
            raise ValueError("specify a pair, marvin/windirstat and matched/different coverage")
        observations = pairs.setdefault(pair, {})
        if app in observations:
            raise ValueError(f"duplicate observation for {pair}/{app}")
        observed = {m: seconds(row, m) for m in MILESTONES}
        observed["durable"] = seconds(row, "durable")
        if app == REFERENCE and observed["durable"] is not None:
            raise ValueError("durable time applies only to Marvin")
        if (app == CANDIDATE and observed["walk"] and observed["durable"]
                and observed["durable"] < observed["walk"]):
            raise ValueError("durable index completed before its own traversal")
        observations[app] = observed | {"coverage": coverage}
    if not pairs:
        raise ValueError("no measurements")

    incomplete = []
    measurements = []
    for pair, observations in pairs.items():
        if (len(observations) != 2 or any(obs["coverage"] != "matched" for obs in observations.values())
                or any(obs[m] is None for obs in observations.values() for m in MILESTONES)
                or observations[CANDIDATE]["durable"] is None):
            incomplete.append(pair)
        else:
            measurements.append(observations)

    timings = {}
    for milestone in MILESTONES:
        if measurements:
            baseline = median(pair[REFERENCE][milestone] for pair in measurements)
            candidate = median(pair[CANDIDATE][milestone] for pair in measurements)
            timings[milestone] = dict(windirstat_s=baseline, marvin_s=candidate,
                                      ratio=candidate / baseline, within_limit=candidate <= LIMIT * baseline)
    durable = median(pair[CANDIDATE]["durable"] for pair in measurements) if measurements else None
    result = "incomplete" if incomplete else "within_limit" if all(m["within_limit"] for m in timings.values()) else "over_limit"
    return dict(result=result, limit=LIMIT, complete_pairs=len(measurements), incomplete_pairs=incomplete,
                milestones=timings, marvin_durable_median_s=durable)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="pair,app,coverage,useful,walk,durable")
    args = parser.parse_args()
    with args.csv.open(newline="", encoding="utf-8-sig") as source:
        report = summarize(csv.DictReader(source))
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["result"] == "within_limit" else 1)

"""Score compact, owner-observed paired timings; never launch or invent either scan.

CSV columns and the measurement protocol are in
docs/integration/file-analysis-acceptance.md. A score is not final user acceptance.
"""

import argparse
import csv
import json
import math
from pathlib import Path, PureWindowsPath
from statistics import median


APPS = ("marvin", "windirstat")
LIMIT = 1.25
TIMES = ("useful_s", "walk_s", "publication_s")
COUNTS = ("files", "directories", "logical_bytes", "allocated_bytes")
RESOURCES = ("peak_private_bytes", "cpu_s", "process_read_bytes", "device_active_percent", "drilldown_ms")
COLUMNS = ("pair", "app", "version", "scope", "token", "cache", "order", "coverage", *COUNTS,
           "allocation_model", *TIMES, *RESOURCES)


def number(row, field, *, integer=False, positive=False):
    text = row.get(field, "").strip()
    if not text:
        return None
    try:
        value = int(text) if integer else float(text)
    except ValueError as exc:
        raise ValueError(f"{field}: expected a number") from exc
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"{field}: invalid measurement")
    return value


def summarize(rows):
    pairs = {}
    for row in rows:
        pair, app = row.get("pair", "").strip(), row.get("app", "").strip()
        if not pair or app not in APPS:
            raise ValueError("each observation needs a pair and marvin/windirstat app")
        observations = pairs.setdefault(pair, {})
        if app in observations:
            raise ValueError(f"duplicate observation: {pair}/{app}")
        metadata = {key: row.get(key, "").strip() for key in ("version", "scope", "token", "cache", "coverage", "allocation_model")}
        observation = metadata | {key: number(row, key, positive=True) for key in TIMES}
        observation.update({key: number(row, key, integer=True) for key in COUNTS})
        observation.update({key: number(row, key, positive=key in {"peak_private_bytes", "drilldown_ms"}) for key in RESOURCES})
        observation["order"] = number(row, "order", integer=True, positive=True)
        if observation["order"] not in (None, 1, 2):
            raise ValueError("order must be 1 or 2 within the pair")
        if observation["device_active_percent"] is not None and observation["device_active_percent"] > 100:
            raise ValueError("device_active_percent is 100 minus device idle percentage, not summed queue busy time")
        if observation["publication_s"] is not None and any(
            observation[key] is not None and observation[key] > observation["publication_s"] for key in ("useful_s", "walk_s")
        ):
            raise ValueError("full publication precedes an observed milestone")
        observations[app] = observation
    if not pairs:
        raise ValueError("no measurements")

    incomplete, measurements, first_apps = {}, [], []
    for pair, observations in pairs.items():
        reasons = []
        if set(observations) != set(APPS):
            incomplete[pair] = ["missing paired application"]
            continue
        marvin, reference = (observations[app] for app in APPS)
        for app, observation in observations.items():
            scope = PureWindowsPath(observation["scope"])
            if not scope.is_absolute() or not scope.drive or scope.drive.startswith("\\"):
                reasons.append(f"{app}: missing ordinary local scope")
            if not observation["version"] or (app == "windirstat" and observation["version"] != "2.2.2"):
                reasons.append(f"{app}: exact version is required (reference must be 2.2.2)")
            if observation["token"] != "ordinary" or observation["cache"] not in {"warm", "cold"} or observation["coverage"] != "matched":
                reasons.append(f"{app}: rights/cache/coverage are not verified")
            required = (*TIMES, *RESOURCES, "files", "directories", "logical_bytes", "order")
            if any(observation[key] is None for key in required):
                reasons.append(f"{app}: missing timing/count/resource observation")
            if observation["files"] == 0 or observation["directories"] == 0:
                reasons.append(f"{app}: no nonempty filesystem coverage")
            if observation["allocation_model"] not in {"per_entry", "unique", "unknown"}:
                reasons.append(f"{app}: missing allocation model")
            if observation["allocation_model"] != "unknown" and observation["allocated_bytes"] is None:
                reasons.append(f"{app}: known physical size has no measurement")
            if observation["allocation_model"] == "unknown" and observation["allocated_bytes"] is not None:
                reasons.append(f"{app}: unknown allocation cannot contain a measured total")
        if (PureWindowsPath(marvin["scope"]) != PureWindowsPath(reference["scope"])
                or marvin["cache"] != reference["cache"] or marvin["allocation_model"] != reference["allocation_model"]):
            reasons.append("scope/cache/allocation model differ")
        if any(marvin[key] != reference[key] for key in COUNTS):
            reasons.append("coverage or size totals differ; timings cannot establish comparable coverage")
        if {marvin["order"], reference["order"]} != {1, 2}:
            reasons.append("pair order is not recorded")
        if reasons:
            incomplete[pair] = reasons
        else:
            measurements.append(observations)
            first_apps.append(next(app for app in APPS if observations[app]["order"] == 1))

    requirements = []
    if not 3 <= len(pairs) <= 5:
        requirements.append("record three to five paired runs")
    if any(left == right for left, right in zip(first_apps, first_apps[1:])):
        requirements.append("alternate the application that runs first")
    conditions = {(record["marvin"]["scope"].casefold(), record["marvin"]["cache"],
                   record["marvin"]["version"], record["marvin"]["allocation_model"]) for record in measurements}
    if len(conditions) > 1:
        requirements.append("one score must use one scope, cache regime, build and size model")
    timings = {}
    for milestone in TIMES:
        if measurements:
            baseline = median(pair["windirstat"][milestone] for pair in measurements)
            candidate = median(pair["marvin"][milestone] for pair in measurements)
            timings[milestone] = dict(windirstat_s=baseline, marvin_s=candidate, ratio=candidate / baseline,
                                      within_limit=candidate <= LIMIT * baseline)
    result = "incomplete" if incomplete or requirements else "within_limit" if all(
        timings[key]["within_limit"] for key in ("useful_s", "walk_s")
    ) else "over_limit"
    return dict(result=result, limit=LIMIT, complete_pairs=len(measurements), incomplete_pairs=incomplete,
                requirements=requirements, milestones=timings,
                resources={app: {key: median(pair[app][key] for pair in measurements) for key in RESOURCES}
                           for app in APPS} if measurements else {},
                observation_source="owner supplied measurements and coverage attestation",
                final_acceptance="owner on physical PC through PR Testing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    with args.csv.open(newline="", encoding="utf-8-sig") as source:
        report = summarize(csv.DictReader(source))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(0 if report["result"] == "within_limit" else 1)

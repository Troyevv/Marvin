"""Measure first attempts from GitHub Actions, never dispatch or rerun a workflow."""
import argparse
from collections import Counter
import json

from timing import api, pages, seconds
from math import ceil
from statistics import median


def distribution(values):
    ordered = sorted(values)
    if ordered:
        return dict(n=len(ordered), p50=median(ordered), p95=ordered[ceil(.95 * len(ordered)) - 1])


def sample(run, jobs, cancellation=None, cache=None):
    rows = {j["name"].removeprefix("regression / "): j for j in jobs if j["conclusion"] != "skipped"}
    if any(not j["completed_at"] for j in rows.values()):
        raise ValueError(f"Unfinished run {run['id']}")
    release = "prepare" in rows
    gate = "Acceptance gate" if release else "PR gate"
    cache_states = [step["name"].split("=")[-1] for job in rows.values()
                    for step in job.get("steps", []) if step["name"].startswith("uv cache=")]
    elapsed = wait = 0
    for name, job in rows.items():
        if not job["runner_id"] or not job["started_at"]:
            continue
        deps = []
        if name != "prepare":
            deps.append("prepare")
        if name not in ("scope", "build / package", "prepare"):
            deps.append("scope")
        if name.startswith("portable /"):
            deps.append("package / package")
        if name == gate:
            deps.extend(n for n in rows if n not in (gate, "publish", "build / package"))
        if name == "publish":
            deps.extend([gate, "build / package"])
        ready = max([job["created_at"]] + [rows[n]["completed_at"] for n in deps if n in rows])
        wait += max(0, seconds(ready, job["started_at"]))
        elapsed += max(0, seconds(job["started_at"], job["completed_at"]))
    if cancellation and not any(j["conclusion"] == "cancelled" for j in rows.values()):
        raise ValueError("Cancellation reason requires a cancelled job")
    if cancellation not in (None, "manual", "superseded"):
        raise ValueError("Unsupported cancellation reason")
    success = gate in rows and all(j["conclusion"] == "success" for j in rows.values())
    ready = max((rows[n]["completed_at"] for n in (gate, "build / package") if n in rows), default=None)
    profile = ("full" if "policy-compatibility" in rows else "server" if "server" in rows else
               "selective" if "scope" in rows and len(rows) > 2 else "docs" if gate in rows else "prepare")
    return dict(id=run["id"], kind="release" if release else "PR", created=run["created_at"],
                profile=profile, success=success, cancellation=cancellation, reruns=run["run_attempt"]-1,
                gate_s=seconds(run["created_at"], rows[gate]["completed_at"]) if gate in rows else None,
                ready_s=seconds(run["created_at"], ready) if release and success else None,
                runner_minutes=round(elapsed/60, 2), queue_s=wait, cache=cache or ",".join(sorted(cache_states)) or "unknown")


def summarize(rows):
    if not rows or len(set(r["id"] for r in rows)) != len(rows):
        raise ValueError("Expected distinct run IDs")
    counted = [r for r in rows if not r["cancellation"]]
    return dict(period=[min(r["created"] for r in rows), max(r["created"] for r in rows)],
                successes=sum(r["success"] for r in counted), attempts=len(counted),
                exclusions={r["id"]: r["cancellation"] for r in rows if r["cancellation"]},
                reruns=sum(r["reruns"] for r in rows), profiles=Counter(r["profile"] for r in rows),
                cache=Counter(r["cache"] for r in rows),
                **{key: distribution(r[key] for r in counted if r[key] is not None)
                   for key in ("gate_s", "ready_s", "runner_minutes", "queue_s")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo")
    parser.add_argument("ids", nargs="+", type=int)
    parser.add_argument("--manual", nargs="*", type=int, default=[])
    parser.add_argument("--superseded", nargs="*", type=int, default=[])
    args = parser.parse_args()
    samples = []
    for identifier in args.ids:
        run = api(args.repo, f"actions/runs/{identifier}")
        jobs = pages(args.repo, f"actions/runs/{identifier}/attempts/1/jobs", "jobs")
        reason = "manual" if identifier in args.manual else "superseded" if identifier in args.superseded else None
        samples.append(sample(run, jobs, reason))
    print(json.dumps({kind: summarize([r for r in samples if r["kind"] == kind])
                      for kind in sorted({r["kind"] for r in samples})}, indent=2))

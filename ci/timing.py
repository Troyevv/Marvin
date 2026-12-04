"""Measure GitHub-hosted CI. Usage: python ci/timing.py OWNER/REPO RUN_ID"""
import argparse
from datetime import datetime
import json
import subprocess


def api(repo, path):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}"]))


def pages(repo, path, key):
    rows = []
    for page in range(1, 1000):
        response = api(repo, f"{path}?per_page=100&page={page}")
        batch = response[key]
        rows.extend(batch)
        if len(batch) < 100:
            return rows
    raise ValueError("Incomplete GitHub pagination")


def seconds(start, end):
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def measure(repo, run_id, push=None):
    run = api(repo, f"actions/runs/{run_id}")
    rows = []
    finished = {}
    seen = set()
    executions = set()
    for attempt in range(1, run["run_attempt"] + 1):
        for j in pages(repo, f"actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs"):
            if j["id"] in seen or j["conclusion"] == "skipped":
                continue
            seen.add(j["id"])
            if not j["completed_at"]:
                raise ValueError(f"{j['name']} is still {j['status']}")
            # Partial reruns can give an inherited result a new job ID while
            # keeping its original runner and full execution interval.
            interval = (j["name"], j["started_at"], j["completed_at"])
            if interval in executions and j["created_at"] > j["completed_at"]:
                continue
            executions.add(interval)
            finished[j["name"]] = j["completed_at"]
            rows.append((attempt, j))
    # Older timing replays used the same name as PRs. New replays publish a
    # distinct context so they cannot authorize merging a matching PR head.
    gate_name = "Acceptance gate" if "Acceptance gate" in finished else "PR gate"
    result = []
    for attempt, j in rows:
        # Dependencies for the PR CI DAG. The shared portable build precedes ARM.
        earlier = {other["name"]: other["completed_at"] for a, other in rows
                   if a <= attempt and other["completed_at"] <= j["started_at"]}
        ready = j["created_at"]
        if j["name"] != "scope" and "scope" in earlier:
            ready = max(ready, earlier["scope"])
        if j["name"] == "portable / windows11" and "portable / package" in earlier:
            ready = max(ready, earlier["portable / package"])
        if j["name"] == gate_name and earlier:
            ready = max(ready, max(earlier.values()))
        result.append(dict(job=j["name"], attempt=attempt, result=j["conclusion"],
                           wait_s=max(0, seconds(ready, j["started_at"])),
                           exec_s=max(0, seconds(j["started_at"], j["completed_at"]))))
    if gate_name not in finished:
        raise ValueError("No completed gate")
    end = finished[gate_name]
    return dict(run=run_id, sha=run["head_sha"], event=run["event"], result=run["conclusion"],
                created=run["created_at"], gate=end,
                event_to_gate_s=seconds(run["created_at"], end),
                push_to_gate_s=seconds(push, end) if push else None,
                runner_seconds=sum(row["exec_s"] for row in result), jobs=result)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("repo")
    args.add_argument("run_id", type=int)
    args.add_argument("--push", help="Verified timestamp for the matching ref and head SHA")
    options = args.parse_args()
    print(json.dumps(measure(options.repo, options.run_id, options.push), indent=2))

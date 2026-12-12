"""Join the advisory plan with observed Actions jobs before PR gate finishes."""
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen

from timing import seconds


def observations():
    run = os.environ["GITHUB_RUN_ID"]
    repo = os.environ["GITHUB_REPOSITORY"]
    endpoint = f"https://api.github.com/repos/{repo}/actions/runs/{run}/jobs?filter=all&per_page=100"
    rows = []
    for page in range(1, 100):
        request = Request(f"{endpoint}&page={page}", headers={
            "Authorization": "Bearer " + os.environ["GH_TOKEN"]})
        with urlopen(request, timeout=10) as response:
            data = json.load(response)
        rows.extend(data["jobs"])
        if len(rows) == data["total_count"] and len({j["id"] for j in rows}) == len(rows):
            return rows
        if not data["jobs"]:
            break
    raise ValueError("Incomplete Actions job list")


def observe(report, rows):
    # The reporting job itself has not finished. No inferred gate time.
    expected = set(report["current"]["jobs"]) - {"PR gate"}
    seen, found, unexpected = set(), set(), set()
    executions = []
    for j in sorted(rows, key=lambda x: (x["run_attempt"], x["id"])):
        name = j["name"]
        if name == "PR gate":
            continue
        if name not in expected:
            if j["conclusion"] != "skipped":
                unexpected.add(name)
            continue
        start, end = j["started_at"], j["completed_at"]
        # Partial reruns may inherit a completed interval with a different job ID.
        key = (name, start, end)
        if end and key in seen and j["created_at"] > end:
            continue
        seen.add(key)
        found.add(name)
        duration = None
        if j["conclusion"] == "skipped" or (j["conclusion"] == "cancelled" and not j["runner_id"]):
            duration = 0
        elif j["conclusion"] and start and end and j["runner_id"] and end >= start:
            duration = seconds(start, end)
        executions.append(dict(id=j["id"], attempt=j["run_attempt"], name=name,
                               result=j["conclusion"], started_at=start, completed_at=end,
                               runner_seconds=duration,
                               runner_minutes=None if duration is None else round(duration / 60, 4)))
    missing = expected - found
    excluded = [e for e in executions if e["name"] in report["excluded"]]
    complete = not (missing or unexpected) and all(e["runner_seconds"] is not None for e in executions)
    # Only compare the two latest prerequisites if no failure, rerun or new job
    # would require modelling a different schedule. Keep the gate delay fixed.
    delta = None
    if (complete and len(executions) == len(expected) and set(report["proposed"]) <= found | {"PR gate"}
            and all(e["result"] == "success" for e in executions)):
        ends = {e["name"]: e["completed_at"] for e in executions}
        delta = seconds(max(t for name, t in ends.items() if name in report["proposed"]), max(ends.values()))
    return dict(complete=complete, missing=sorted(missing), unexpected=sorted(unexpected),
                excluded_non_success=[e["id"] for e in excluded if e["result"] != "success"],
                executions=executions, excluded_jobs=excluded, critical_path_delta_s=delta,
                runner_seconds=sum(e["runner_seconds"] for e in executions) if complete else None,
                excluded_runner_seconds=sum(e["runner_seconds"] for e in excluded) if complete else None)


def main(source, target):
    report = json.loads(Path(source).read_text(encoding="utf8"))
    if (report["merge"] != os.environ["GITHUB_SHA"] or
            report["current"]["scope"] != json.loads(os.environ["ACTIVE_PLAN"])):
        raise ValueError("Shadow report does not match the tested tree and live plan")
    report.update(run_id=int(os.environ["GITHUB_RUN_ID"]), attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]),
                  pr=int(os.environ["PR_NUMBER"]))
    try:
        report["observed"] = observe(report, observations())
    except (OSError, TypeError, ValueError, KeyError) as exc:
        report["observed"] = dict(complete=False, error=type(exc).__name__, critical_path_delta_s=None)
    Path(target).write_text(json.dumps(report, indent=2), encoding="utf8")
    if not report["observed"]["complete"]:
        print("::warning::Incomplete PR shadow evidence. Exclude this run from timing estimates.")


if __name__ == "__main__":
    main(*sys.argv[1:])

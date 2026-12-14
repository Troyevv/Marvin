"""Read-only proof for automatic Stable. The release never consumes PR artifacts."""
from datetime import datetime
import re
import subprocess

from pr_base import git

WORKFLOW = ".github/workflows/runtime.yml"
CONTROL = (".github", "ci", "packaging", "src/marvin/__init__.py",
           "src/marvin/release_notes.py", ".gitattributes")
SHA = r"[0-9a-f]{40}"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def successful(row):
    return row["status"] == "completed" and row["conclusion"] == "success"


def unique(rows, label):
    require(len(rows) == 1, f"expected one {label}, found {len(rows)}")
    return rows[0]


def verify(repo, pr, files, revision, api):
    head = pr["head"]["sha"]
    number = pr["number"]
    require(repo == "Troyevv/Marvin" == pr["base"]["repo"]["full_name"] == pr["head"]["repo"]["full_name"]
            and pr["merged"] is True and pr["base"]["ref"] == "main"
            and pr["merge_commit_sha"] == revision and re.fullmatch(SHA, head), "unexpected PR source")
    for row in files:
        for path in (row["filename"], row.get("previous_filename", "")):
            require(not any(path == p or path.startswith(p + "/") for p in CONTROL), "PR changes gate controls")

    actions = f"repos/{repo}/actions"
    workflow = api(f"{actions}/workflows/runtime.yml")
    require(workflow["path"] == WORKFLOW, "unexpected workflow path")
    data = api(f"{actions}/workflows/{workflow['id']}/runs?event=pull_request&head_sha={head}&per_page=100")
    require(data["total_count"] == 1, "missing or ambiguous PR run")
    run = unique(data["workflow_runs"], "PR run")
    require(successful(run) and run["event"] == "pull_request" and run["path"] == WORKFLOW
            and run["workflow_id"] == workflow["id"] and run["head_sha"] == head
            and run["repository"]["full_name"] == run["head_repository"]["full_name"] == repo
            and run["head_branch"] == pr["head"]["ref"], "untrusted or unsuccessful PR run")
    # GitHub can clear pull_requests after merge/branch deletion. The trusted
    # step below always binds the event number and head, even in that case.
    if run["pull_requests"] != []:
        link = unique(run["pull_requests"], "PR association")
        require(link["number"] == number and link["head"]["sha"] == head
                and link["base"]["ref"] == "main", "different PR association")

    run_id, attempt = run["id"], run["run_attempt"]
    jobs = api(f"{actions}/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    require(jobs["total_count"] == len(jobs["jobs"]), "incomplete job list")
    gate = unique([j for j in jobs["jobs"] if j["name"] == "PR gate"], "PR gate")
    require(successful(gate) and gate["run_id"] == run_id and gate["run_attempt"] == attempt
            and gate["head_sha"] == head, "failed or unrelated gate")
    step = unique([s for s in gate["steps"] if s["name"].startswith("Full PR ")], "full profile step")
    match = re.fullmatch(rf"Full PR {number} {head} ({SHA}) ({SHA}) run {run_id}/{attempt}", step["name"])
    require(match and successful(step), "invalid or skipped full profile step")
    timestamp = datetime.fromisoformat
    require(timestamp(run["run_started_at"]) <= timestamp(gate["started_at"]) <= timestamp(step["started_at"])
            <= timestamp(step["completed_at"]) <= timestamp(gate["completed_at"])
            <= timestamp(run["updated_at"]) < timestamp(pr["merged_at"]), "unconfirmed pre-merge gate")

    merge, tree = match.groups()
    commit = api(f"repos/{repo}/git/commits/{merge}")
    base, second = [parent["sha"] for parent in commit["parents"]]
    require(commit["sha"] == merge and second == head and re.fullmatch(SHA, base)
            and base in git("rev-list", "--first-parent", revision + "^1").splitlines(),
            "unconfirmed merge parents")
    require(commit["tree"]["sha"] == tree == git("rev-parse", revision + "^{tree}"), "different Git tree")
    require(not git("diff", "--no-renames", "--name-only", base, revision, "--", *CONTROL),
            "gate controls differ from trusted main")
    return f"PR #{number} run {run_id}/{attempt} merge={merge} tree={tree}"


def select_mode(repo, pr, files, revision, api, *, automatic):
    if not automatic:
        print("Release mode=full: manual or historical release")
        return "full"
    try:
        proof = verify(repo, pr, files, revision, api)
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        reason = str(error).partition("\n")[0]
        print(f"Release mode=full: {type(error).__name__} {reason}")
        return "full"
    print(f"Release mode=package: {proof}")
    return "package"

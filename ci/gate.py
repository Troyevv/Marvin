"""Verify every expected job is present, including intentionally skipped profiles."""
import json
import os
from pathlib import Path
from pr_base import git

def expected_jobs(plan):
    visuals = set(plan["visuals"])
    return {
        "scope": True, "server": plan["server"], "updater": plan["updater"], "runtime": plan["code"], "policy-compatibility": plan["full"],
        "first-opening": "shared" in visuals, "dpi": "shared" in visuals, "response-windows": "dot" in visuals,
        "external-overlay": "dot" in visuals, "desktop": "desktop" in visuals, "cockpit": plan["cockpit"],
        "portable": plan["system"] or plan["frame"], "package": plan["package"],
    }

def verify(needs):
    if needs["scope"]["result"] != "success":
        raise ValueError("Scope calculation did not succeed")
    plan = json.loads(needs["scope"]["outputs"]["plan"])
    expected = expected_jobs(plan)
    if expected.keys() != needs.keys():
        raise ValueError(f"Unexpected job set: {expected.keys() ^ needs.keys()}")
    for job, selected in expected.items():
        required = "success" if selected else "skipped"
        actual = needs[job]["result"]
        if actual != required:
            raise ValueError(f"{job}: expected {required}, got {actual}")


def check_tree(revision, tree, base, event):
    checked = git("rev-parse", revision + "^{tree}")
    print(f"base={base} merge={revision} tree={checked}", flush=True)
    if checked != tree:
        raise ValueError(f"Stale Git tree: expected {tree}, observed {checked}")
    if "pull_request" in event:
        pr = event["pull_request"]
        ref = f"refs/pull/{pr['number']}"
        expected = {"refs/heads/" + pr["base"]["ref"]: base, ref + "/head": pr["head"]["sha"],
                    ref + "/merge": revision}
    elif "merge_group" in event:
        group = event["merge_group"]
        expected = {group["base_ref"]: base, group["head_ref"]: revision}
    else:
        return
    for ref in expected:
        git("check-ref-format", ref)
    rows = git("ls-remote", "--refs", "origin", *expected).splitlines()
    actual = {ref: sha for sha, ref in (line.split() for line in rows)}
    if actual != expected:
        raise ValueError(f"Stale candidate: expected {expected}, observed {actual}")


def full_profile(scope):
    from pr_scope import plan
    return (json.loads(scope["plan"]) == plan([])
            and json.loads(scope["clients"]) == ["0.0.13", "0.0.21"])


if __name__ == "__main__":
    needs = json.loads(os.environ["NEEDS"])
    verify(needs)
    if needs["package"]["result"] == "success":
        import re
        package = needs["package"]["outputs"]
        if not (re.fullmatch("[1-9][0-9]*", package["artifact"])
                and re.fullmatch("[0-9a-f]{64}", package["fingerprint"])):
            raise ValueError("Missing or invalid candidate ID or SHA-256")
    scope = needs["scope"]["outputs"]
    check_tree(os.environ["REVISION"], scope["tree"], scope["base"],
               json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()))
    if os.environ["GITHUB_EVENT_NAME"] == "pull_request" and full_profile(scope):
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("full=true", file=output)

"""Verify every expected job is present, including intentionally skipped profiles."""
import json
import os

def expected_jobs(plan, release_build=False):
    visuals = set(plan["visuals"])
    return {
        "scope": True, "server": plan["server"], "updater": plan["updater"], "runtime": plan["code"], "policy-compatibility": plan["full"],
        "first-opening": "shared" in visuals, "response-windows": "dot" in visuals,
        "external-overlay": "dot" in visuals, "desktop": "desktop" in visuals, "cockpit": plan["cockpit"],
        "portable": plan["system"] or plan["frame"], "package": plan["package"] and not release_build,
    }

def verify(needs, release_build=False):
    if needs["scope"]["result"] != "success":
        raise ValueError("Scope calculation did not succeed")
    plan = json.loads(needs["scope"]["outputs"]["plan"])
    expected = expected_jobs(plan, release_build)
    if expected.keys() != needs.keys():
        raise ValueError(f"Unexpected job set: {expected.keys() ^ needs.keys()}")
    for job, selected in expected.items():
        required = "success" if selected else "skipped"
        actual = needs[job]["result"]
        if actual != required:
            raise ValueError(f"{job}: expected {required}, got {actual}")

if __name__ == "__main__":
    verify(json.loads(os.environ["NEEDS"]), os.environ["RELEASE_BUILD"].lower() == "true")

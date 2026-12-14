"""Advisory PR impact analysis. No output from this module controls a job."""
import json
import posixpath
import re
import subprocess
import tomllib

from gate import expected_jobs
from pr_scope import CONSUMERS, DOMAIN_TESTS, consumers_of, plan

SERVER_PROJECT = "packaging/server/pyproject.toml"
# Reviewed inputs for two experiments, deliberately not globs.
HUD = {
    "src/marvin/edgpt/" + name + ".py"
    for name in ("flight_state", "live", "live_cards", "panel", "player_labels")
} | {
    "src/marvin/ui/flight.py", "src/marvin/ui/flight_state.py", "src/marvin/ui/gameplay.py",
    "src/marvin/ui/qml/FlightHud.qml", "tests/covas_visual.py", "tests/test_edgpt_cockpit.py",
    "tests/test_flight_host.py", "tests/test_flight_state.py",
}
HTTP = {
    SERVER_PROJECT, "src/marvin/server/__main__.py", "src/marvin/server/providers.py",
    "src/marvin/server/runtime.py", "src/marvin/server/transport.py",
    "tests/server/test_headless.py", "tests/server/test_transport.py",
}
REFERENCES = {
    "docs/edgpt-research/TELEMETRY_COVERAGE.md", "docs/integration/HUD-A.md",
    "docs/integration/Marvin-Server/P1-plan.md",
    *("docs/integration/hud-a/" + name + ".png"
      for name in ("marvin", "marvin-compact", "covas", "covas-compact")),
}
FULL = plan([])
CHILDREN = {
    "updater": ["updater / installed"], "cockpit": ["cockpit / flight"],
    "package": ["package / package"],
    "desktop": ["desktop / native", "desktop / interface (covas)", "desktop / interface (marvin)"],
}


def jobs(scope):
    """Expand the gate's logical jobs into the names returned by the Actions jobs API."""
    clients = ["0.0.21"]
    if scope["wire"] or scope["ui"]:
        clients.append("0.0.13")
    groups = dict(CHILDREN,
                  runtime=[f"runtime ({os_name}-latest, {v})" for os_name in ("ubuntu", "windows")
                           for v in clients],
                  portable=["portable / package"] + (["portable / windows11"] if scope["frame"] else []))
    return sorted(["PR gate"] + [job for group, required in expected_jobs(scope).items()
                                 if required for job in groups.get(group, [group])])


def blob(revision, name):
    return subprocess.check_output(["git", "show", f"{revision}:{name}"], stderr=subprocess.PIPE)


# A veto only. A clean text diff never qualifies an otherwise unknown path.
BOUNDARY = re.compile(
    rb"(?i)\b(updates|updater|pr_testing|contracts?|descriptor|migrations?|subscription|"
    rb"create\s+table|drop\s+table|alter\s+table)\b"
)


def touches_boundary(base, head, sources):
    patch = subprocess.check_output(["git", "diff", "--no-ext-diff", "--no-textconv", "-U0",
                                     base, head, "--", *sorted(sources)], stderr=subprocess.PIPE)
    return any(line.startswith(b"Binary files ") or
               (line.startswith((b"+", b"-")) and BOUNDARY.search(line))
               for line in patch.splitlines())


def wheel(project, directory):
    target = project["tool"]["hatch"]["build"]["targets"]["wheel"]
    paths = [*target.get("packages", []), *target.get("force-include", {})]
    return {posixpath.normpath(posixpath.join(directory, p)) for p in paths}


def http_only(before, after):
    # Reject every other semantic change, including build hooks, wheel membership,
    # removed dependencies, changed pins, markers and new dependency sources.
    prev = before["project"].pop("dependencies")
    new = after["project"].pop("dependencies")
    return (before == after and isinstance(prev, list)
            and new == prev + ["starlette>=0.27", "uvicorn>=0.31.1,<1"])


def assess(base, head, changes, protected):
    """Classify a closed list of candidate surfaces. Everything else stays broad."""
    reasons, owners, areas = set(), set(), set()
    inputs = {"root": set(), "server": set()}
    paths = set(changes)
    if not paths:
        reasons.add("empty-diff")
    if set(changes.values()) - {"M", "A"}:
        reasons.add("deletion-rename-or-type-change")
    if any(p == f or p.startswith(f + "/") for p in paths for f in protected):
        reasons.add("protected-input")
    if paths & HUD:
        owners.add("edgpt")
    if paths & HTTP:
        owners.add("server")
    for domain, names in DOMAIN_TESTS.items():
        if any(f"tests/{name}.py" in paths for name in names):
            owners.add(domain)
    for p in paths:
        parts = p.split("/")
        if parts[:2] == ["src", "marvin"] and len(parts) >= 4:
            areas.add(parts[2])
            if parts[2] in CONSUMERS:
                owners.add(parts[2])
        elif parts[0] in {"ci", ".github"}:
            areas.add("ci")
        else:
            areas.add(parts[0])
        if p in REFERENCES:
            owners.add("server" if "Marvin-Server" in p else "edgpt")
    unknown = paths - HUD - HTTP - REFERENCES - {"changes/edgpt/hud-a.json"}
    if unknown:
        reasons.add("unreviewed-or-shared")
    try:
        # The reviewed transport tests deliberately corrupt tables to check denial.
        # Apply the product SQL veto only to the exact reviewed product sources.
        sources = {p for p in paths & (HUD | HTTP) if p.startswith("src/marvin/")}
        if not reasons and sources and touches_boundary(base, head, sources):
            reasons.add("contract-or-installed-state")
        projects = []
        for rev in (base, head):
            server = tomllib.loads(blob(rev, SERVER_PROJECT).decode())
            projects.append(server)
            root = tomllib.loads(blob(rev, "pyproject.toml").decode())
            for label, sources in (("root", wheel(root, "")), ("server", wheel(server, "packaging/server"))):
                for p in paths:
                    if any(p == src or p.startswith(src + "/") for src in sources):
                        inputs[label].add(p)
                        if not p.startswith("src/marvin/") or (label == "server" and p not in HTTP):
                            reasons.add("unexpected-wheel-input")
        if SERVER_PROJECT in paths and not http_only(*projects):
            reasons.add("server-build-or-dependencies")
        note = "changes/edgpt/hud-a.json"
        if note in paths:
            data = json.loads(blob(head, note))
            if data["component"] != "edgpt" or set(data["flags"]) - {"restart"}:
                reasons.add("release-contract")
            owners.add("edgpt")
    except (KeyError, TypeError, ValueError, AttributeError, subprocess.CalledProcessError):
        reasons.add("metadata-error")
    if len(owners) > 1:
        reasons.add("multiple-domains")
    affected = consumers_of(owners)
    edges = set()
    for source in affected:
        edges.update((source, target) for target in CONSUMERS[source])
    return dict(owners=sorted(owners), areas=sorted(areas), affected=sorted(affected | areas),
                dependencies=[list(e) for e in sorted(edges)], reasons=sorted(reasons),
                unreviewed=sorted(unknown), wheel_inputs={k: sorted(v) for k, v in inputs.items()})


def compare(base, head, changes, protected, current, assessment=None):
    impact = assessment or assess(base, head, changes, protected)
    actual = set(jobs(current))
    proposed = set(jobs(FULL))
    profile = "full"
    if not impact["reasons"]:
        if actual != proposed:
            # Never drop another check from an already selective live route.
            proposed = actual.copy()
            profile = "unchanged"
        elif impact["owners"] == ["edgpt"] and "tests/covas_visual.py" in changes:
            profile = "edgpt-hud"
            proposed -= {"server", "updater / installed"}
        elif impact["owners"] == ["server"] and SERVER_PROJECT in changes:
            profile = "server-http"
            proposed -= {"first-opening", "dpi", "response-windows", "external-overlay",
                         "portable / package", "portable / windows11", "updater / installed",
                         "cockpit / flight", *CHILDREN["desktop"]}
    return dict(schema=1, base=base, merge=head, changes=changes, **impact, profile=profile,
                current=dict(scope=current, jobs=sorted(actual)), proposed=sorted(proposed),
                excluded=sorted(actual - proposed), added=sorted(proposed - actual))

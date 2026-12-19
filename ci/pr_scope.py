"""Plan required jobs from the complete Git diff. Unknown inputs get full acceptance."""
import json
import os
import posixpath
from pathlib import Path, PurePosixPath
import re
import subprocess
import tomllib
from urllib.parse import unquote, urlsplit

UI_DOMAINS = {"gaming", "steam", "media", "edgpt", "system", "desktop", "dot", "codex"}
DOMAINS = UI_DOMAINS | {"server"}
# Consumers of data, events and provider contracts in the current monolith.
CONSUMERS = {
    "steam": {"dot", "media", "gaming"}, "gaming": set(),
    "media": set(),
    "server": set(),
    "edgpt": {"dot"}, "system": {"dot"}, "desktop": {"codex", "dot"},
    "codex": {"dot", "desktop"}, "dot": {"codex"},
}
UI_TESTS = {"test_gaming_ui", "test_steam", "test_steam_stabilization", "test_steam_performance_data", "test_steam_user_experience", "test_media_ui", "test_dot_ui", "test_dot_companion", "test_overlay_geometry",
            "test_desktop_visual_geometry", "test_control_center", "test_startup_landing",
            "test_flight_host", "test_flight_input", "test_flight_hotkey_settings"}
DOMAIN_TESTS = {
    "gaming": {"test_gaming", "test_gaming_ui"},
    "steam": {"test_steam", "test_steam_stabilization", "test_steam_performance_data", "test_steam_user_experience"},
    "media": {"test_media", "test_media_ui"},
    "server": set(),  # Discovered in tests/server against the separate Linux wheel.
    "edgpt": {"test_edgpt", "test_edgpt_queries", "test_edgpt_engineering", "test_edgpt_continuity", "test_game_projections", "test_edgpt_cockpit",
              "test_edgpt_session_events", "test_edgpt_stations", "test_edgpt_atlas", "test_edgpt_library", "test_edgpt_science", "test_edgpt_surface", "test_edgpt_expedition", "test_flight_state", "test_flight_host", "test_flight_input",
              "test_flight_hotkey_settings"},
    "system": {"test_system_commands", "test_system_diagnostics", "test_system_files", "test_system_lifecycle", "test_system_scan_cost",
               "test_file_analytics", "test_native_file_snapshot", "test_native_directory_scan",
               "test_snapshot_visibility", "test_snapshot_visibility_windows", "test_file_analytics_migration",
               "test_volume_history", "test_file_analysis_acceptance", "test_file_analysis_security"},
    "desktop": {"test_desktop_capture", "test_desktop_visual_geometry"},
    "dot": {"test_dot", "test_dot_runtime", "test_dot_ui", "test_dot_companion",
            "test_dot_dev_profiles", "test_dot_lifecycle", "test_dot_local_monitor",
            "test_dot_channel_registration", "test_dot_permission_contention", "test_dot_file_analysis",
            "test_discoveries", "test_proactive"},
    "codex": {"test_codex", "test_codex_route_wire"},
}

# Reviewed documentation inputs used outside the documentation tree.
# Wheel force-includes are added from both Git trees in changed().
RUNTIME_DOCS = {"docs/integration/Marvin-Gaming/tools-v1.json", "docs/design/media/approved", "docs/design/r1.4/identity/approved", "docs/design/r1.4/Marvin_Control_Center.html"}
ENGINEERING_COMPARISON_INPUTS = {
    f"docs/design/edgpt-flight/implementation/engineering-assistant/testing/{theme}-before.png"
    for theme in ("marvin", "covas")
}
DOCUMENT_MEDIA = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".ico", ".svg", ".pdf", ".mp4", ".webm"}
DESIGN_EXPORTS = {".zip", ".html", ".css", ".json", ".csv", ".txt"}
UPDATE_UI = {"Main.qml", "SettingsPage.qml", "UpdateCard.qml", "ReleaseHistory.qml"}

def document(name, protected=()):
    p = PurePosixPath(name)
    if any(name == entry or name.startswith(entry + "/") for entry in (*RUNTIME_DOCS, *protected)):
        return False
    if name in {"README.md", "DEVELOPMENT.md", "ROADMAP.md", "AGENTS.md", "design-qa.md"}:
        return True
    if p.parts[:1] != ("docs",):
        return False
    return (p.suffix.lower() in DOCUMENT_MEDIA | {".md"}
            or (p.parts[:2] == ("docs", "design") and p.suffix.lower() in DESIGN_EXPORTS))

def consumers_of(domains):
    selected = domains.copy()
    while True:
        consumers = selected.union(*(CONSUMERS[d] for d in selected))
        if selected == consumers:
            break
        selected = consumers
    return selected

def plan(paths, protected=()):
    full = not paths
    packaging = False
    updater = False
    domains = set()
    visuals = set()
    shared_ui = cockpit = wire = False
    for name in paths:
        path = PurePosixPath(name)
        if name in ENGINEERING_COMPARISON_INPUTS:
            domains.add("edgpt")
            cockpit = True
            continue
        if document(name, protected):
            continue
        # Author-owned fragments are validated on Linux for every PR.
        if path.parts[:1] == ("changes",) and len(path.parts) == 3 and path.suffix == ".json":
            continue
        if (name == "src/marvin/ui/panel.py" or path.name in UPDATE_UI
                or path.parts[:3] == ("src", "marvin", "updates")):
            updater = True
        if name in {"src/marvin/codex/setup.py", "src/marvin/codex/installation.py"}:
            full = True
        if name in {"tests/native_snapshot_windows.py", "tests/file_analysis_acceptance.py",
                    "tests/system_volume_acceptance.py", "tests/installed_system_cost.py"}:
            domains.add("system")
            continue
        if name in {"packaging/windows-release.py", "packaging/windows-bundle.ps1",
                    "packaging/windows-package.ps1", "packaging/windows-acceptance.ps1",
                    "packaging/windows-smoke.py", "tests/test_windows_release.py"}:
            packaging = True
            continue
        if path.parts[:2] == ("src", "marvin") and len(path.parts) >= 4:
            domain = path.parts[2]
            if domain in DOMAINS:
                domains.add(domain)
                wire |= path.stem in {"tools", "events", "subscriptions", "transport"}
                cockpit |= domain == "edgpt" and (
                    path.stem in {"live", "live_cards", "tracking", "player_labels", "page_views", "flight_state",
                                  "galaxy", "guidance", "stations", "spansh"}
                    or "locales" in path.parts or "engineering" in path.parts
                )
                if (path.stem in {"contracts", "descriptor", "file_scope", "app_server", "proxy",
                                  "callback_route", "delegation", "subscription", "targets"}
                        or "schema" in path.stem or path.suffix == ".sql"
                        or any("migrat" in part for part in path.parts)):
                    full = True
                continue
            if domain == "ui":
                pages = {"GamingPage.qml": "gaming", "MediaPage.qml": "media", "GameplayPage.qml": "edgpt", "EdSources.qml": "edgpt",
                         "DesktopPage.qml": "desktop", "CodexPage.qml": "codex",
                         "DotDiscoveries.qml": "dot", "DotRequests.qml": "dot"}
                if path.parent == PurePosixPath("src/marvin/ui/qml") and path.name in pages:
                    surface = pages[path.name]
                    domains.add(surface)
                    visuals.add(surface)
                else:
                    shared_ui = True
                    domains.update(UI_DOMAINS)
                continue
        if path.parent == PurePosixPath("tests/server") and path.match("test_*.py"):
            domains.add("server")
            continue
        if path.parent == PurePosixPath("tests") and path.suffix == ".py":
            owners = {d for d, files in DOMAIN_TESTS.items() if path.stem in files}
            if owners:
                domains.update(owners)
                if path.stem in UI_TESTS:
                    visuals.update(owners)
                cockpit |= path.stem in {"test_edgpt_cockpit", "test_flight_host", "test_flight_input",
                                        "test_flight_hotkey_settings"}
                continue
        full = True
    if full or packaging:
        domains.update(DOMAINS)
    selected = consumers_of(domains)
    if shared_ui or full:
        visuals.update(UI_DOMAINS)
        visuals.add("shared")
    code = bool(domains) or full
    return dict(code=code, updater=updater or full or packaging, full=full or packaging, ui=bool(visuals), visuals=sorted(visuals),
                frame=packaging or "shared" in visuals,
                wire=wire or full or packaging, cockpit=cockpit or "edgpt" in visuals,
                server="server" in selected, system="system" in domains, package=full or packaging, domains=sorted(selected))

def required_plan(paths, protected=()):
    # A shipped module (including Server) gets the same coverage as main.
    # Retain selective routes for test-only changes and documentation.
    if any(name.startswith(("src/", "native/", "packaging/", "assets/", "resources/", "migrations/"))
           or name in {"pyproject.toml", "uv.lock", "LICENSE"} for name in paths):
        return plan([])
    route = plan(paths, protected)
    if route["system"] or route["frame"]:
        route["package"] = True
    return route


def changed(base, head, changes=None):
    # Comparing base tree to the tested merge tree excludes base-only changes.
    # No rename detection: moving a file includes both the old and new names.
    raw = subprocess.check_output(["git", "diff", "--raw", "--no-renames", "-z", base, head, "--"])
    fields = raw.split(b"\0")[:-1]
    paths, protected = [], set()
    for entry, filename in zip(fields[::2], fields[1::2], strict=True):
        name = os.fsdecode(filename)
        paths.append(name)
        if changes is not None:
            changes[name] = entry.split()[-1].decode('ascii')
        old_mode, new_mode = entry.lstrip(b":").split()[:2]
        if {old_mode, new_mode} - {b"000000", b"100644"}:
            protected.add(name)
    for revision in (base, head):
        project = tomllib.loads(subprocess.check_output(
            ["git", "show", f"{revision}:pyproject.toml"], text=True, encoding="utf-8"))
        targets = project.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {})
        protected.update(targets.get("wheel", {}).get("force-include", {}))
    return paths, protected

def check_documents(paths, revision):
    # The tree contains even files omitted by sparse checkout. Compare blob IDs
    # for empty media without downloading the reference videos and design ZIPs.
    tree = subprocess.check_output(["git", "ls-tree", "-rtz", "--full-tree", revision])
    objects = {}
    symlinks = set()
    for entry in tree.split(b"\0")[:-1]:
        meta, name = entry.split(b"\t", 1)
        mode, _, oid = meta.split()
        name = os.fsdecode(name)
        objects[name] = oid
        if mode == b"120000":
            symlinks.add(name)
    empty = subprocess.check_output(["git", "hash-object", "--stdin"], input=b"").strip()
    for name in paths:
        path = Path(name)
        if not document(name) or name not in objects:
            continue
        if path.suffix.lower() != ".md":
            if objects[name] == empty:
                raise ValueError(f"{name}: empty documentation asset")
            continue
        content = subprocess.check_output(["git", "cat-file", "blob", objects[name]]).decode("utf-8-sig")
        if not content.strip():
            raise ValueError(f"{name}: empty document")
        # Markdown destinations outside code fences, including relative source links.
        in_fence = None
        for line in content.splitlines():
            match = re.match(r"^\s*(`{3,}|~{3,})", line)
            if match:
                marker = match[1]
                if in_fence is None:
                    in_fence = marker
                elif marker.startswith(in_fence):
                    in_fence = None
                continue
            if in_fence:
                continue
            for target in re.findall(r"\]\((<[^>]+>|[^()\s]+)\)", line):
                url = urlsplit(target.strip("<>"))
                if url.scheme or url.netloc or not url.path or url.path.startswith("/"):
                    continue
                destination = posixpath.normpath(posixpath.join(path.parent.as_posix(), unquote(url.path)))
                if any(destination == link or destination.startswith(link + "/") for link in symlinks):
                    resolved = subprocess.check_output(
                        ["git", "cat-file", "--batch-check=%(objecttype)", "--follow-symlinks"],
                        input=os.fsencode(f"{revision}:{destination}\n"))
                    if resolved.strip() in {b"blob", b"tree", b"commit"}:
                        continue
                    raise ValueError(f"{name}: broken local link {target}")
                if destination != "." and destination not in objects:
                    raise ValueError(f"{name}: missing local link {target}")

if __name__ == "__main__":
    base = os.environ.get("BASE_SHA")
    revision = os.environ.get("DIFF_HEAD") or "HEAD"
    changes = {}
    paths, protected = changed(base, revision, changes) if base else ([], set())
    if os.getenv("PR_SHADOW_FILE") and os.getenv("GITHUB_EVENT_NAME") == "pull_request":
        from concurrent.futures import ThreadPoolExecutor
        import shadow

        revision = os.environ["GITHUB_SHA"]
        parents = subprocess.check_output(["git", "show", "-s", "--format=%H %P", "HEAD"],
                                          text=True).split()
        # Only the existing plan and clients below are exported to workflow conditions.
        with ThreadPoolExecutor(max_workers=1) as pool:
            candidate = pool.submit(shadow.assess, base, revision, changes, protected)
            result = required_plan(paths, protected)
            impact = candidate.result()
            if parents != [revision, base, os.environ["PR_SHADOW_HEAD"]]:
                # A stale event base cannot justify a narrower profile.
                impact["reasons"].append("unverified-merge-parents")
            report = shadow.compare(base, revision, changes, protected, result, impact)
            Path(os.environ["PR_SHADOW_FILE"]).write_text(json.dumps(report), encoding="utf8")
    else:
        result = required_plan(paths, protected)
    if os.getenv("LEGACY_REVISION", "").lower() == "true":
        result["updater"] = Path("packaging/windows-update-test.ps1").is_file()
        result["server"] = Path("packaging/server/pyproject.toml").is_file()
        # Features introduced after this released revision cannot be exercised on it.
        for key, workflow in (("cockpit", "edgpt-cockpit"), ("system", "system-diagnostics")):
            result[key] = Path(f".github/workflows/{workflow}.yml").is_file()
    if not result["code"]:
        check_documents(paths, revision)
    print(json.dumps(result))
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("plan=" + json.dumps(result, separators=(",", ":")), file=out)
        clients = ["0.0.13", "0.0.21"] if result["wire"] or result["ui"] else ["0.0.21"]
        print("clients=" + json.dumps(clients), file=out)

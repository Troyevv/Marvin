"""Run full discovery, the impacted modules, or only version-dependent wire contracts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pr_scope import DOMAIN_TESTS

TESTS = Path.cwd() / "tests"
sys.path.insert(0, str(TESTS))
WIRE = [
    "test_bootstrap.BootstrapTest.test_forward_tools_list",
    "test_bootstrap.BootstrapTest.test_saved_proxy_used_by_launcher",
    "test_bootstrap.BootstrapTest.test_wire_routes",
    "test_probe.WireTest.test_successful_forwarded_call_has_distinct_evidence",
    "test_probe.WireTest.test_tunnel_forwards_approved_png_in_both_formats",
    "test_dot.DotTests.test_official_client_forwards_catalog_and_subscription",
    "test_profile_relaunch.ProfileRelaunchTests",
]
COMMON = {"test_modular_core", "test_policy_versions", "test_operations", "test_rich_response",
          "test_native_approval", "test_r18_integration", "test_probe", "test_control_center",
          "test_observations", "test_policy_crash", "test_runtime",
          "test_windows_updates", "test_release_history", "test_onboarding"}

# Windows owns unknown/new desktop tests and all native integration cases.
# Cross-platform suites run once. Linux also exercises its own transport boundary.
LINUX = {"test_" + name for name in (
    "edgpt_atlas edgpt_cockpit edgpt_continuity edgpt_engineering edgpt_expedition edgpt_library "
    "edgpt_queries edgpt_science edgpt_stations edgpt_surface game_projections flight_state "
    "steam_performance_data steam_user_experience modular_core observations rich_response "
    "release_history policy_versions discoveries module_controls dot_channel_registration "
    "dot_local_monitor server_policy_compatibility").split()}
BOTH = {"test_gateway_listener", "test_ipc_wait", "test_codex_route_wire", "test_tunnel_client"}


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def ordinary_analysis_case(test_id):
    if test_id == "test_proactive.ProactiveTests.test_file_plan_and_dot_proposal_share_the_local_queue":
        return True
    module = test_id.split(".")[0]
    if os.getenv("LEGACY_REVISION", "").lower() == "true" and (
        module.startswith("test_index_") or module in {"test_system_index", "test_system_index_status"}
    ):
        # Historical release recovery uses the historical tests, not a second
        # current product pipeline. Preserve its original ordinary-token gate.
        return test_id != "test_system_index_status.IndexStatusTests.test_elevated_index_refusal_keeps_the_public_reason_and_hides_analytics"
    return module in {
        "test_system_commands", "test_system_files", "test_file_analytics", "test_system_scan_cost", "test_native_file_snapshot", "test_native_directory_scan",
        "test_snapshot_visibility", "test_snapshot_visibility_windows", "test_file_analytics_migration", "test_volume_history",
        "test_file_analysis_security", "test_bootstrap", "test_dev_profiles", "test_r18_integration",
        "test_tunnel_client", "test_profile_relaunch", "test_pr_testing", "test_system_lifecycle",
        "test_native_approval", "test_policy_crash", "test_dot_runtime", "test_pr_launch", "test_pr_preparation", "test_probe", "test_dot",
        "test_backend_storage_isolation", "test_gaming", "test_gaming_platform", "test_gaming_x4", "test_gaming_stellaris", "test_system_diagnostics", "test_overlay_geometry", "test_dot_ui",
    }


def ordinary_batches(selected):
    # Discovery groups cases by module. Split near the midpoint without
    # repeating module fixtures or reordering tests.
    boundaries = [i for i in range(1, len(selected))
                  if selected[i - 1].partition(".")[0] != selected[i].partition(".")[0]]
    if not boundaries:
        return [selected]
    mid = min(boundaries, key=lambda i: abs(2 * i - len(selected)))
    return [selected[:mid], selected[mid:]]


def run_ordinary_cases(selected):
    with tempfile.TemporaryDirectory() as directory:
        selection = Path(directory, "cases.txt")
        selection.write_text("\n".join(selected), encoding="utf8")
        script = Path(__file__).resolve()
        arguments = ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script.with_name("analysis-test-account.ps1")),
                     "-Python", sys.executable, "-Suite", str(script), "-Selection", str(selection)]
        return subprocess.run(arguments).returncode


def preflight_native_analysis():
    """Require the actual source-package DLL before ordinary integration tests."""
    from marvin.system import native_directory_scan as reader, native_file_snapshot as snapshot

    reader.require_ordinary_token()
    image = Path(reader.__file__).with_name("MarvinDirectoryScan.dll").resolve(strict=True)
    library = snapshot._snapshot_library()  # Resolves all exports and verifies ABI 2.
    print("NATIVE_ANALYSIS_RUNTIME " + json.dumps({
        "path": str(image), "reader_abi": library.marvin_scan_abi(),
        "snapshot_abi": library.marvin_snapshot_abi(), "permission_context": "ordinary user",
    }), flush=True)
    os.environ["MARVIN_REQUIRE_STANDARD_DIAGNOSTICS"] = "1"


if __name__ == "__main__":
    mode = sys.argv[1]
    loader = unittest.defaultTestLoader
    ordinary_result = 0
    ordinary_count = 0
    if mode == "legacy-wire":
        suite = loader.loadTestsFromNames(WIRE)
    elif mode == "events":
        suite = loader.loadTestsFromName(WIRE[5])
    elif mode == "selected-analysis":
        import ctypes
        if os.name != "nt" or ctypes.windll.shell32.IsUserAnAdmin():
            raise SystemExit("File analysis integration requires an ordinary Windows test account")
        if (os.getenv("LEGACY_REVISION", "").lower() != "true"
                or (Path.cwd() / "src/marvin/system/native_file_snapshot.py").is_file()):
            preflight_native_analysis()
        names = Path(sys.argv[2]).read_text(encoding="utf8").splitlines()
        suite = loader.loadTestsFromNames(names)
        if not names or [case.id() for case in cases(suite)] != names:
            raise SystemExit("Could not load the exact selected analysis cases")
    elif mode == "runtime":
        plan = json.loads(os.environ["PR_PLAN"])
        if plan["full"]:
            files = {path.stem for path in TESTS.glob("test_*.py")}
        else:
            files = COMMON.union(*(DOMAIN_TESTS[d] for d in plan["domains"]))
        if "dot" in plan["visuals"]:
            files -= {"test_dot_ui", "test_overlay_geometry"}
        if "media" in plan["visuals"]:
            files.discard("test_media_ui")  # Native UI job owns this suite.
        if os.getenv("LEGACY_REVISION", "").lower() == "true":
            files = {name for name in files if (TESTS / (name + ".py")).is_file()}
        if os.name != "nt":
            files &= LINUX | BOTH
            suite = loader.loadTestsFromNames(sorted(files) + WIRE)
        else:
            if "ubuntu-latest" in plan.get("platforms", []):
                files -= LINUX
            suite = loader.loadTestsFromNames(sorted(files))
        if os.name == "nt":
            import ctypes
            if ctypes.windll.shell32.IsUserAnAdmin():
                ordinary, runner = [], unittest.TestSuite()
                for case in cases(suite):
                    if ordinary_analysis_case(case.id()):
                        ordinary.append(case.id())
                    else:
                        runner.addTest(case)
                if ordinary:
                    ordinary_count = len(ordinary)
                    batches = ordinary_batches(ordinary) if plan["full"] else [ordinary]
                    for batch in batches:
                        print(f"Ordinary Windows: {len(batch)} tests, {batch[0]} .. {batch[-1]}", flush=True)
                        code = run_ordinary_cases(batch)
                        ordinary_result = ordinary_result or code
                    suite = runner
    else:
        raise ValueError(mode)
    result = unittest.TextTestRunner(verbosity=2, durations=10).run(suite)
    unavailable = {"requires official tunnel-client", "official Codex and OpenSSL",
                   "official Codex CLI 0.173.0", "online official release download"}
    if os.name == "nt":
        unavailable.add("disposable Windows runner")
    missed = [(case.id(), reason) for case, reason in result.skipped
              if mode in {"events", "legacy-wire"} or reason in unavailable]
    print("CI_SUITE_RESULT " + json.dumps({
        "mode": mode, "ordinary_tests": ordinary_count, "ordinary_exit_code": ordinary_result,
        "main_tests": result.testsRun, "main_success": result.wasSuccessful(),
        "mandatory_skips": len(missed),
    }), flush=True)
    if missed:
        raise SystemExit(f"Mandatory scenarios skipped: {missed}")
    sys.exit(bool(ordinary_result) or not result.wasSuccessful() or result.testsRun + ordinary_count == 0)

"""Run full discovery, the impacted modules, or only version-dependent wire contracts."""
import json
import os
from pathlib import Path
import sys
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

# These suites need Windows/Qt, but neither a staged MSI nor an official client.
# On a broad Windows run they share the existing policy runner.
WINDOWS_SHARD = {"test_system_diagnostics", "test_overlay_geometry", "test_dot_ui"}


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


if __name__ == "__main__":
    mode = sys.argv[1]
    loader = unittest.defaultTestLoader
    if mode == "legacy-wire":
        suite = loader.loadTestsFromNames(WIRE)
    elif mode == "windows-shard":
        names = WINDOWS_SHARD
        if os.getenv("LEGACY_REVISION", "").lower() == "true":
            names = {name for name in names if (TESTS / (name + ".py")).is_file()}
        suite = loader.loadTestsFromNames(sorted(names))
    elif mode == "events":
        suite = loader.loadTestsFromName(WIRE[5])
    elif mode == "runtime":
        plan = json.loads(os.environ["PR_PLAN"])
        if plan["full"] or "shared" in plan["visuals"]:
            suite = loader.discover(str(TESTS))
            if plan["full"] and os.name == "nt":
                suite = unittest.TestSuite(case for case in cases(suite)
                                           if case.id().split(".")[0] not in WINDOWS_SHARD)
        else:
            files = COMMON.union(*(DOMAIN_TESTS[d] for d in plan["domains"]))
            suite = loader.loadTestsFromNames(sorted(files))
    else:
        raise ValueError(mode)
    result = unittest.TextTestRunner(verbosity=2, durations=10).run(suite)
    unavailable = {"requires official tunnel-client", "official Codex and OpenSSL",
                   "official Codex CLI 0.173.0", "online official release download"}
    if os.name == "nt":
        unavailable.add("disposable Windows runner")
    missed = [(case.id(), reason) for case, reason in result.skipped
              if mode in {"events", "legacy-wire"} or reason in unavailable]
    if missed:
        raise SystemExit(f"Mandatory scenarios skipped: {missed}")
    sys.exit(not result.wasSuccessful() or result.testsRun == 0)

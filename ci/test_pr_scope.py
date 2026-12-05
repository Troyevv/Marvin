import json
import unittest

from gate import verify
from pr_scope import DOMAIN_TESTS, plan
from suite import ordinary_index_case


class RoutingTests(unittest.TestCase):
    def test_ordinary_index_uses_the_system_runtime_and_packaged_acceptance(self):
        for module in ("test_index_directory_pipeline", "test_directory_analytics", "test_native_directory_scan",
                       "test_index_activity", "test_index_storage95", "test_index_worker_recovery95", "test_index_snapshot_visibility"):
            with self.subTest(module=module):
                self.assertIn(module, DOMAIN_TESTS["system"])
                self.assertTrue(plan([f"tests/{module}.py"])["system"])
        workload = plan(["tests/index_ordinary_windows.py"])
        self.assertTrue(workload["system"])
        self.assertFalse(workload["full"])

    def test_index_and_scoped_growth_run_with_ordinary_user_in_windows_runtime(self):
        for name in ("test_index_preliminary", "test_index_worker_recovery95", "test_system_index_status",
                     "test_index_directory_pipeline", "test_index_snapshot_visibility"):
            self.assertTrue(ordinary_index_case(f"{name}.Tests.test_case"))
        self.assertTrue(ordinary_index_case(
            "test_proactive.ProactiveTests.test_folder_growth_requires_original_scope_through_delivery_and_research"))
        self.assertFalse(ordinary_index_case("test_proactive.ProactiveTests.test_measurement_hysteresis_reordering_and_quiet_hours"))
        self.assertFalse(ordinary_index_case(
            "test_system_index_status.IndexStatusTests.test_elevated_index_refusal_keeps_the_public_reason_and_hides_analytics"))
        self.assertFalse(ordinary_index_case("test_windows_updates.Tests.test_case"))

    def test_only_text_can_skip_windows(self):
        for files in (["ROADMAP.md", "docs/integration/Onboarding.md"], ["AGENTS.md"], ["README.md", "DEVELOPMENT.md"],
                      ["docs/design/r4.3.3/catalog.png", "docs/design/r4.3.3/edgpt-pilot/measurements.zip"],
                      ["docs/design/r1.4/README.md", "docs/design/sample.svg"],
                      ["docs/design/r1.4/report.json", "docs/design/prototype.html"]):
            self.assertFalse(plan(files)["code"])
        for path in ("docs/design/r1.4/identity/approved/marvin-icon.svg", "docs/integration/system-tools.json",
                     "docs/design/r1.4/Marvin_Control_Center.html", "docs/check.py", "future-module/file"):
            self.assertTrue(plan(["README.md", path])["full"])
        self.assertTrue(plan(["docs/example.png"], {"docs/example.png"})["full"])
        self.assertTrue(plan(["docs/img/a.svg"], {"docs/img"})["full"])
        self.assertTrue(plan(["docs/example.png", "src/marvin/runtime.py"])["updater"])
        self.assertTrue(plan(["src/marvin/ui/qml/UpdateCard.qml"])["updater"])
        self.assertFalse(plan(["src/marvin/ui/qml/DotRequests.qml"])["updater"])
        self.assertTrue(plan([])["full"])
        self.assertTrue(plan(["src/marvin/system/files.py", "docs/moved.md"])["system"])

    def test_system_changes_include_index_recovery_and_presentation(self):
        for suite in ("test_system_index_status", "test_index_storage95", "test_index_worker_recovery95"):
            self.assertIn(suite, DOMAIN_TESTS["system"])
            selected = plan([f"tests/{suite}.py"])
            self.assertTrue(selected["system"])
            self.assertFalse(selected["full"])

    def test_module_consumers_and_risk_expansion(self):
        route = plan(["src/marvin/edgpt/collector.py"])
        self.assertEqual(set(route["domains"]), {"edgpt", "dot", "codex", "desktop"})
        self.assertFalse(route["ui"])
        self.assertTrue(plan(["src/marvin/edgpt/live.py"])["cockpit"])
        self.assertTrue(plan(["src/marvin/ui/qml/ConnectionPage.qml"])["ui"])
        package = plan(["packaging/windows-release.py"])
        self.assertTrue(package["full"] and package["package"] and package["frame"])
        self.assertEqual(package["visuals"], [])
        page = plan(["src/marvin/ui/qml/CodexPage.qml"])
        self.assertEqual(page["visuals"], ["codex"])
        self.assertFalse(page["cockpit"])
        for path in ("src/marvin/edgpt/schema.py", "src/marvin/core/jobs.py",
                     "src/marvin/mcp/gateway.py", "ci/suite.py", "uv.lock", "packaging/windows-package.ps1"):
            self.assertTrue(plan([path])["full"])

    def test_missing_failed_cancelled_or_unexpected_results_block(self):
        route = plan(["src/marvin/system/files.py"])
        needs = {j: {"result": "skipped"} for j in ("policy-compatibility", "first-opening",
                 "response-windows", "external-overlay", "desktop", "cockpit", "package", "updater")}
        needs.update(runtime={"result": "success"}, portable={"result": "success"},
                     scope={"result": "success", "outputs": {"plan": json.dumps(route)}})
        verify(needs)
        for job, result in (("scope", "failure"), ("runtime", "failure"), ("portable", "cancelled"),
                            ("runtime", "skipped"), ("package", "success")):
            with self.subTest(job=job, result=result), self.assertRaises(ValueError):
                verify(needs | {job: {"result": result}})
        with self.assertRaisesRegex(ValueError, "updater"):
            update_route = route | {"updater": True}
            verify(needs | {"scope": {"result": "success", "outputs": {"plan": json.dumps(update_route)}}})
        del needs["portable"]
        with self.assertRaises(ValueError):
            verify(needs)

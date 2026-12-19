import json
import unittest

from gate import verify
from pr_scope import DOMAIN_TESTS, document, plan, required_plan
from suite import ordinary_analysis_case


class RoutingTests(unittest.TestCase):
    def test_gaming_inherits_steam_and_has_visual_coverage(self):
        self.assertFalse(document("docs/integration/Marvin-Gaming/tools-v1.json"))
        self.assertIn("gaming", plan(["src/marvin/steam/activity.py"])["domains"])
        self.assertIn("gaming", plan(["tests/test_gaming_ui.py"])["visuals"])
        self.assertIn("gaming", plan(["src/marvin/ui/qml/GamingPage.qml"])["visuals"])

    def test_steam_routes_to_dot_and_shared_contracts(self):
        for path in ("src/marvin/steam/module.py", "tests/test_steam.py", "tests/test_steam_stabilization.py", "tests/test_steam_performance_data.py", "tests/test_steam_user_experience.py"):
            self.assertTrue({"steam", "dot", "media"} <= set(plan([path])["domains"]))
            self.assertEqual(required_plan([path])["package"], path.startswith("src/"))
        self.assertIn("steam", required_plan(["src/marvin/ui/qml/SteamPage.qml"])["visuals"])
        self.assertIn("steam", plan(["tests/test_steam.py"])["visuals"])

    def test_media_is_local_and_has_visual_coverage(self):
        self.assertEqual(plan(["src/marvin/media/history.py"])["domains"], ["media"])
        self.assertEqual(plan(["src/marvin/ui/qml/MediaPage.qml"])["visuals"], ["media"])
        self.assertIn("test_media_ui", DOMAIN_TESTS["media"])

    def test_shipped_changes_share_release_coverage(self):
        for path in ["src/marvin/server/runtime.py", "src/marvin/ui/qml/DotRequests.qml",
                     "packaging/windows-release.py", "src/marvin/edgpt/live.py"]:
            self.assertEqual(required_plan([path]), required_plan([]))
        self.assertFalse(required_plan(["docs/guide.md"])["code"])
        self.assertTrue(required_plan(["tests/test_system_files.py"])["package"])

    def test_analysis_uses_system_runtime_and_packaged_acceptance(self):
        for module in ("test_system_files", "test_file_analytics", "test_native_file_snapshot", "test_native_directory_scan",
                       "test_snapshot_visibility", "test_snapshot_visibility_windows", "test_file_analytics_migration", "test_volume_history", "test_file_analysis_security"):
            with self.subTest(module=module):
                self.assertIn(module, DOMAIN_TESTS["system"])
                self.assertTrue(plan([f"tests/{module}.py"])["system"])
                self.assertTrue(ordinary_analysis_case(f"{module}.Tests.test_case"))
        for script in ("native_snapshot_windows", "file_analysis_acceptance", "system_volume_acceptance", "installed_system_cost"):
            workload = plan([f"tests/{script}.py"])
            self.assertTrue(workload["system"])
            self.assertFalse(workload["full"])
        self.assertFalse(ordinary_analysis_case("test_windows_updates.Tests.test_case"))
        self.assertFalse(ordinary_analysis_case("test_proactive.ProactiveTests.test_measurement_hysteresis_reordering_and_quiet_hours"))
        self.assertTrue(ordinary_analysis_case("test_proactive.ProactiveTests.test_file_plan_and_dot_proposal_share_the_local_queue"))
        self.assertTrue(ordinary_analysis_case("test_system_files.FileTests.test_qt_panel_reopens_live_manual_scan"))
        self.assertIn("test_dot_file_analysis", DOMAIN_TESTS["dot"])
        dot = plan(["tests/test_dot_file_analysis.py"])
        self.assertIn("dot", dot["domains"])
        self.assertFalse(dot["full"])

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

    def test_engineering_catalogue_routes_to_edgpt_and_native_cockpit(self):
        for path in (
            "src/marvin/edgpt/engineering/catalog.json", "src/marvin/edgpt/engineering/plans.py",
            "docs/design/edgpt-flight/implementation/engineering-assistant/testing/marvin-before.png",
            "docs/design/edgpt-flight/implementation/engineering-assistant/testing/covas-before.png",
        ):
            route = plan([path])
            self.assertIn("edgpt", route["domains"])
            self.assertTrue(route["cockpit"])

    def test_system_changes_include_snapshot_security_and_migration(self):
        for suite in ("test_file_analytics", "test_snapshot_visibility", "test_file_analytics_migration", "test_volume_history"):
            self.assertIn(suite, DOMAIN_TESTS["system"])
            selected = plan([f"tests/{suite}.py"])
            self.assertTrue(selected["system"])
            self.assertFalse(selected["full"])

    def test_module_consumers_and_risk_expansion(self):
        route = plan(["src/marvin/edgpt/collector.py"])
        self.assertEqual(set(route["domains"]), {"edgpt", "dot", "codex", "desktop"})
        self.assertFalse(route["ui"])
        for path in ("stations", "galaxy", "guidance", "spansh"):
            self.assertTrue(plan([f"src/marvin/edgpt/{path}.py"])["cockpit"])
        self.assertEqual(plan(["tests/test_edgpt_stations.py"])["domains"], route["domains"])
        self.assertEqual(plan(["tests/test_edgpt_atlas.py"])["domains"], route["domains"])
        self.assertEqual(plan(["tests/test_edgpt_science.py"])["domains"], route["domains"])
        self.assertEqual(plan(["tests/test_edgpt_surface.py"])["domains"], route["domains"])
        self.assertEqual(plan(["tests/test_edgpt_expedition.py"])["domains"], route["domains"])
        self.assertEqual(plan(["tests/test_edgpt_library.py"])["domains"], route["domains"])
        self.assertTrue(plan(["src/marvin/edgpt/live.py"])["cockpit"])
        self.assertTrue(plan(["src/marvin/edgpt/flight_state.py"])["cockpit"])
        for path in ("src/marvin/ui/flight.py", "src/marvin/ui/qml/FlightCommand.qml",
                     "src/marvin/ui/flight_hotkey.py", "src/marvin/ui/qml/FlightHotkeySetting.qml",
                     "tests/test_flight_host.py", "tests/test_flight_input.py", "tests/test_flight_hotkey_settings.py",
                     "tests/covas_hotkey_windows.py"):
            self.assertTrue(plan([path])["ui"])
            self.assertTrue(plan([path])["cockpit"])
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

    def test_server_wheel_routes_and_gate(self):
        for path in ("src/marvin/server/runtime.py", "tests/server/test_headless.py"):
            route = plan([path])
            self.assertEqual(route["domains"], ["server"])
            self.assertTrue(route["code"] and route["server"])
            self.assertFalse(route["full"] or route["ui"])
        for path in ("src/marvin/core/storage.py", "src/marvin/mcp/access.py", "packaging/server/pyproject.toml",
                     "src/marvin/server/schema.py", ".github/workflows/runtime.yml"):
            route = plan([path])
            self.assertTrue(route["full"] and route["server"])
            self.assertNotIn("server", route["visuals"])
        self.assertFalse(plan(["README.md"])["server"])
        self.assertFalse(plan(["src/marvin/ui/panel.py"])["server"])

    def test_missing_failed_cancelled_or_unexpected_results_block(self):
        route = plan(["src/marvin/system/files.py"])
        needs = {j: {"result": "skipped"} for j in ("server", "policy-compatibility", "first-opening", "dpi",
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
        needs["scope"]["outputs"]["plan"] = json.dumps(route | {"server": True})
        for result in ("failure", "skipped", "cancelled"):
            with self.assertRaisesRegex(ValueError, "server"):
                verify(needs | {"server": {"result": result}})
        needs["server"]["result"] = "success"
        verify(needs)
        del needs["portable"]
        with self.assertRaises(ValueError):
            verify(needs)

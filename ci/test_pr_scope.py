import json
import unittest

from gate import verify, expected_jobs
from pr_scope import DOMAIN_TESTS, plan
from suite import ordinary_analysis_case


class RoutingTests(unittest.TestCase):
    def test_steam_routes_to_dot_and_shared_contracts(self):
        for path in ("src/marvin/steam/module.py", "tests/test_steam.py", "tests/test_steam_stabilization.py", "tests/test_steam_performance_data.py", "tests/test_steam_user_experience.py"):
            self.assertTrue({"steam", "dot", "media"} <= set(plan([path])["domains"]))
            self.assertEqual(plan([path])["package"], path.startswith("src/"))
        self.assertIn("steam", plan(["src/marvin/ui/qml/SteamPage.qml"])["visuals"])
        self.assertIn("steam", plan(["tests/test_steam.py"])["visuals"])

    def test_gaming_runs_in_windows_runtime_and_follows_local_providers(self):
        for path in ("tests/test_steam.py", "tests/test_system_files.py"):
            self.assertIn("gaming", plan([path])["domains"])
        for path in ("tests/test_gaming.py", "tests/test_gaming_platform.py", "tests/test_gaming_x4.py", "tests/test_gaming_stellaris.py", "tests/gaming_measurements.py",
                     "tests/test_gaming_ui.py", "src/marvin/ui/qml/GamingPage.qml"):
            route = plan([path])
            self.assertEqual(route["domains"], ["gaming"])
            self.assertIn("windows-latest", route["platforms"])
            self.assertEqual(route["visuals"], ["gaming"] if path.endswith(("_ui.py", ".qml")) else [])
            self.assertEqual(route["package"], path.startswith("src/"))
            self.assertFalse(route["updater"])
        self.assertEqual(DOMAIN_TESTS["gaming"], {"test_gaming", "test_gaming_ui", "test_gaming_platform", "test_gaming_x4", "test_gaming_stellaris"})
        self.assertTrue(ordinary_analysis_case("test_gaming.GamingWire.test_partial_write_replacement_dedup_and_restart"))
        self.assertTrue(ordinary_analysis_case("test_gaming_platform.LiveWire.test_stream"))
        self.assertTrue(ordinary_analysis_case("test_gaming_stellaris.StellarisWire.test_mcp_operations"))
        for path in ("src/marvin/gaming/descriptor.py", "src/marvin/gaming/x4.json",
                     "docs/integration/Marvin-Gaming/tools-v1.json"):
            self.assertTrue(plan([path])["full"], path)

    def test_media_is_local_and_has_visual_coverage(self):
        self.assertEqual(plan(["src/marvin/media/history.py"])["domains"], ["media"])
        self.assertEqual(plan(["src/marvin/ui/qml/MediaPage.qml"])["visuals"], ["media"])
        self.assertIn("test_media_ui", DOMAIN_TESTS["media"])

    def test_routing_and_physical_jobs(self):
        def jobs(*paths):
            route = plan(paths)
            count = sum(expected_jobs(route).values()) + 1
            return count + max(0, len(route["platforms"]) - 1) + route["system"] + route["frame"]
        self.assertEqual(jobs("docs/guide.md"), 2)
        self.assertEqual(jobs("tests/server/test_headless.py"), 3)
        self.assertTrue(plan(["src/marvin/server/runtime.py"])["package"])
        self.assertEqual(jobs("src/marvin/ui/qml/MediaPage.qml", "tests/test_media_ui.py"), 6)
        for path in ("src/marvin/ui/qml/Main.qml", "src/marvin/core/jobs.py",
                     "packaging/windows-release.py", "src/marvin/server/migrations/v2.py",
                     "src/marvin/steam/new.py", "unknown", ".github/workflows/runtime.yml"):
            self.assertEqual(jobs(path), 11, path)

    def test_xcom_sources_run_gaming_contract_tests(self):
        for path in ("native/xcom2-global-resistance/MarvinGlobalResistance/Src/GRWarRules.uc",
                     "docs/integration/Marvin-Gaming/xcom2-frame-v1.json", "tests/xcom2_native_acceptance.py"):
            self.assertIn("gaming", plan([path])["domains"])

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
        route = plan(["tests/test_edgpt_stations.py"])
        self.assertEqual(set(route["domains"]), {"edgpt", "dot", "codex", "desktop"})
        self.assertTrue(plan(["src/marvin/edgpt/collector.py"])["full"])
        for path in ("src/marvin/ui/flight.py", "src/marvin/ui/qml/FlightCommand.qml",
                     "src/marvin/ui/flight_hotkey.py", "src/marvin/ui/qml/FlightHotkeySetting.qml",
                     "tests/test_flight_host.py", "tests/test_flight_input.py", "tests/test_flight_hotkey_settings.py",
                     "src/marvin/core/flight_feed.py", "src/marvin/edgpt/status_watch.py",
                     "src/marvin/edgpt/surface.py", "src/marvin/edgpt/terminal.py",
                     "src/marvin/ui/terminal.py", "src/marvin/ui/qml/TerminalHud.qml",
                     "src/marvin/ui/qml/TerminalCommand.qml", "tests/terminal_stream.py",
                     "tests/cockpit_windows.py", "tests/covas_hotkey_windows.py"):
            self.assertTrue(plan([path])["ui"])
            self.assertTrue(plan([path])["cockpit"])
        self.assertTrue(plan(["src/marvin/ui/qml/ConnectionPage.qml"])["ui"])
        package = plan(["packaging/windows-release.py"])
        self.assertTrue(package["full"] and package["package"] and package["frame"])
        self.assertIn("shared", package["visuals"])
        page = plan(["src/marvin/ui/qml/CodexPage.qml"])
        self.assertEqual(page["visuals"], ["codex"])
        self.assertFalse(page["cockpit"])
        for path in ("src/marvin/edgpt/schema.py", "src/marvin/core/jobs.py",
                     "src/marvin/mcp/gateway.py", "ci/suite.py", "uv.lock", "packaging/windows-package.ps1"):
            self.assertTrue(plan([path])["full"])

    def test_linux_installer(self):
        for name in ("packaging/server/deploy/kit/wizard.py", "packaging/server/n8n/compose.yaml",
                     ".github/workflows/server-release.yml"):
            self.assertTrue(plan([name])["server"])

    def test_server_wheel_routes_and_gate(self):
        for path in ("src/marvin/server/runtime.py", "tests/server/test_headless.py"):
            route = plan([path])
            self.assertEqual(route["domains"], ["server"])
            self.assertTrue(route["code"] and route["server"])
            self.assertFalse(route["full"] or route["ui"])
        for path in ("src/marvin/core/storage.py", "src/marvin/mcp/access.py", "packaging/server/pyproject.toml",
                     "src/marvin/server/schema.py", "src/marvin/gaming/protocol/stream.py", ".github/workflows/runtime.yml"):
            route = plan([path])
            self.assertTrue(route["full"] and route["server"])
            self.assertNotIn("server", route["visuals"])
        self.assertFalse(plan(["README.md"])["server"])
        self.assertTrue(plan(["src/marvin/ui/panel.py"])["server"])

    def test_missing_failed_cancelled_or_unexpected_results_block(self):
        route = plan(["tests/test_system_files.py"])
        needs = {j: {"result": "success" if required else "skipped"}
                 for j, required in expected_jobs(route).items()}
        needs["scope"]["outputs"] = {"plan": json.dumps(route)}
        verify(needs)
        for job, result in (("scope", "failure"), ("runtime", "failure"), ("portable", "cancelled"),
                            ("runtime", "skipped"), ("package", "skipped")):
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

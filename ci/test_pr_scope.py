import json
import unittest

from gate import verify
from pr_scope import plan


class RoutingTests(unittest.TestCase):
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

    def test_module_consumers_and_risk_expansion(self):
        route = plan(["src/marvin/edgpt/collector.py"])
        self.assertEqual(set(route["domains"]), {"edgpt", "dot", "codex", "desktop"})
        self.assertFalse(route["ui"])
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

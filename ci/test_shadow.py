import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pr_scope
import shadow
import shadow_report


HUD = "src/marvin/ui/qml/FlightHud.qml"
COVAS = "tests/covas_visual.py"
SERVER = "packaging/server/pyproject.toml"
TEST = "tests/server/test_transport.py"
TRANSPORT = "src/marvin/server/transport.py"
BASE = '''[project]
dependencies = ["mcp==1.30.0"]
[tool.hatch.build.targets.wheel.force-include]
"../../src/marvin/server" = "marvin/server"
'''
HTTP = BASE.replace('["mcp==1.30.0"]', '["mcp==1.30.0", "starlette>=0.27", "uvicorn>=0.31.1,<1"]')


class ShadowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.git("init", "-q")
        self.write("pyproject.toml", '[tool.hatch.build.targets.wheel]\npackages=["src/marvin"]')
        self.write(SERVER, BASE)
        self.write(HUD)
        self.write(COVAS)
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def write(self, name, content="initial"):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=CI", "-c", "user.email=ci@example.org", "commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def compare(self):
        head = self.commit()
        changes = {}
        paths, protected = pr_scope.changed(self.base, head, changes)
        active = pr_scope.plan(paths, protected)
        report = shadow.compare(self.base, head, changes, protected, active)
        self.assertEqual(active, pr_scope.plan(paths, protected))
        self.assertEqual(active, report["current"]["scope"])
        return report

    def assertFull(self, report):
        self.assertEqual(report["profile"], "full")
        self.assertEqual(report["excluded"], [])
        self.assertEqual(len(report["proposed"]), 20)

    def test_hud_and_visual_test_preserve_windows_acceptance(self):
        self.write(COVAS, "changed")
        self.write(HUD, "changed")
        self.write("tests/test_edgpt_cockpit.py")
        r = self.compare()
        self.assertEqual(r["excluded"], ["server", "updater / installed"])
        self.assertEqual(len(r["proposed"]), 18)
        self.assertIn("portable / windows11", r["proposed"])
        self.assertIn("cockpit / flight", r["proposed"])
        self.assertIn(["edgpt", "dot"], r["dependencies"])
        self.assertIn(["codex", "desktop"], r["dependencies"])

    def test_server_http_change_is_a_hypothesis_only(self):
        self.write(SERVER, HTTP)
        self.write(TRANSPORT)
        self.write(TEST)
        r = self.compare()
        self.assertEqual(r["profile"], "server-http")
        self.assertTrue(r["current"]["scope"]["updater"])
        self.assertEqual(len(r["excluded"]), 11)
        self.assertTrue({"server", "package / package", "policy-compatibility"} <= set(r["proposed"]))
        self.assertIn(TRANSPORT, r["wheel_inputs"]["server"])
        self.assertIn(TRANSPORT, r["wheel_inputs"]["root"])

    def test_test_fixture_ddl_is_not_a_product_migration(self):
        self.write(SERVER, HTTP)
        self.write(TEST, 'db.execute("ALTER TABLE jobs RENAME TO missing")')
        self.assertEqual(self.compare()["profile"], "server-http")
        self.write(TRANSPORT, 'db.execute("ALTER TABLE jobs RENAME TO missing")')
        self.assertFull(self.compare())

    def test_cli_same_outputs_and_stale_event_base(self):
        self.git("checkout", "-qb", "feature")
        self.write(COVAS, "changed")
        head = self.commit()
        self.git("checkout", "-q", "--detach", self.base)
        self.git("-c", "user.name=CI", "-c", "user.email=ci@example.org", "merge",
                 "--no-ff", "-qm", "tested", head)
        merge = self.git("rev-parse", "HEAD")
        cmd = ["python3", str(Path(pr_scope.__file__).resolve())]
        env = dict(os.environ, GITHUB_EVENT_NAME="pull_request", PR_SHADOW_HEAD=head,
                   BASE_SHA=self.base, DIFF_HEAD="", GITHUB_SHA=merge, LEGACY_REVISION="false")
        def execute(output, shadow_path):
            subprocess.run(cmd, check=True, stdout=subprocess.PIPE,
                           env=dict(env, GITHUB_OUTPUT=output, PR_SHADOW_FILE=shadow_path))
            return Path(output).read_bytes()
        official = execute("plain", "")
        self.assertEqual(execute("both", "report"), official)
        self.assertEqual(json.loads(Path("report").read_text())["profile"], "edgpt-hud")
        env["PR_SHADOW_HEAD"] = self.base
        self.assertEqual(execute("stale", "report"), official)
        self.assertFull(json.loads(Path("report").read_text()))
        env["GITHUB_EVENT_NAME"] = "workflow_call"
        self.assertEqual(execute("release", "unused"), official)
        self.assertFalse(Path("unused").exists())

    def test_server_build_metadata_or_unreviewed_dependency(self):
        for text in [HTTP + '"../../docs/extra.md"="marvin/extra.md"\n',
                     HTTP + '[build-system]\nrequires=["other"]',
                     HTTP.replace("mcp==1.30.0", "mcp==2"), HTTP.replace("uvicorn", "other")]:
            with self.subTest(text=text):
                self.write(SERVER, text)
                self.assertFull(self.compare())

    def test_mixed_modules_and_shared_changes(self):
        self.write(COVAS, "changed")
        for name in [TEST, "src/marvin/system/files.py", "src/marvin/core/jobs.py",
                     "src/marvin/edgpt/schema.py", "src/marvin/edgpt/descriptor.py",
                     "src/marvin/edgpt/migrations/001.sql", "src/marvin/updates/transaction.py",
                     "src/marvin/ui/qml/UpdateCard.qml", "uv.lock", "docs/new.md"]:
            with self.subTest(name=name):
                self.write(name)
                self.assertFull(self.compare())
                Path(name).unlink()

    def test_unknown_inside_known_module_expands_only_shadow(self):
        self.write("src/marvin/server/credentials.py")
        r = self.compare()
        self.assertFalse(r["current"]["scope"]["full"])
        self.assertFull(r)

    def test_rename_between_reviewed_paths_and_delete(self):
        new = "tests/test_flight_host.py"
        Path(COVAS).rename(new)
        r = self.compare()
        self.assertEqual(r["changes"], {COVAS: "D", new: "A"})
        self.assertFull(r)
        Path(new).unlink()
        self.assertFull(self.compare())

    def test_protected_wheel_path_and_unreadable_metadata(self):
        self.write(COVAS, "changed")
        self.write(SERVER, BASE + '"../../tests/covas_visual.py"="marvin/covas.py"\n')
        self.base = self.commit()
        self.write(COVAS, "again")
        self.assertFull(self.compare())
        self.write(SERVER, "[invalid")
        self.assertFull(self.compare())


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.r = dict(current={"jobs": ["scope", "server", "updater / installed", "PR gate"]},
                      proposed=["scope", "server", "PR gate"], excluded=["updater / installed"])
        self.jobs = [self.job(1, "scope", 0, 3), self.job(2, "server", 6, 15),
                     self.job(3, "updater / installed", 4, 21)]

    def job(self, id, name, start, end, result="success", attempt=1):
        def time(s):
            return f"2026-01-01T12:00:{s:02d}Z"
        return dict(id=id, name=name, run_attempt=attempt, conclusion=result, runner_id=5,
                    created_at=time(start), started_at=time(start), completed_at=time(end))

    def test_critical_path_not_sum_and_retries(self):
        obs = shadow_report.observe(self.r, self.jobs)
        self.assertEqual(obs["critical_path_delta_s"], 6)
        self.assertEqual(obs["excluded_runner_seconds"], 17)
        self.jobs[2]["conclusion"] = "failure"
        self.jobs += [dict(self.jobs[1], id=6, created_at="2026-01-01T12:00:25Z", run_attempt=2),
                      self.job(7, "updater / installed", 26, 31, attempt=2)]
        obs = shadow_report.observe(self.r, self.jobs)
        self.assertEqual(obs["excluded_runner_seconds"], 22)
        self.assertEqual(obs["runner_seconds"], 34)
        self.assertIsNone(obs["critical_path_delta_s"])
        self.assertEqual([x["result"] for x in obs["excluded_jobs"]], ["failure", "success"])

    def test_missing_cancelled_or_skipped_is_not_evidence(self):
        for result in ("cancelled", "skipped", None):
            rows = self.jobs[:2] + [dict(self.jobs[-1], conclusion=result, runner_id=0)]
            obs = shadow_report.observe(self.r, rows)
            self.assertEqual(obs["excluded_jobs"][0]["runner_seconds"], 0 if result else None)
            self.assertIsNone(obs["critical_path_delta_s"])
        obs = shadow_report.observe(self.r, self.jobs[:2])
        self.assertEqual(obs["missing"], ["updater / installed"])
        self.assertIsNone(obs["critical_path_delta_s"])

    def test_report_detects_wrong_revision_and_preserves_api_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "in"), Path(folder, "out")
            self.r.update(merge="tested")
            self.r["current"]["scope"] = {"code": True}
            source.write_text(json.dumps(self.r))
            with patch.dict(os.environ, GITHUB_SHA="tested", ACTIVE_PLAN='{"code":true}',
                            GITHUB_RUN_ID="51", GITHUB_RUN_ATTEMPT="1", PR_NUMBER="8"):
                with patch("shadow_report.observations", side_effect=OSError), patch("builtins.print"):
                    shadow_report.main(source, target)
                self.assertFalse(json.loads(target.read_text())["observed"]["complete"])
                with patch.dict(os.environ, GITHUB_SHA="foreign"), self.assertRaises(ValueError):
                    shadow_report.main(source, target)

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import gate
import pr_scope
import release_gate


class ReleaseGate(unittest.TestCase):
    def setUp(self):
        self.repo = "Troyevv/Marvin"
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "user.name", "test")
        self.git("commit", "-qm", "base", "--allow-empty")
        self.base = self.git("rev-parse", "HEAD")
        (self.root / "app").write_text("product")
        self.git("add", "app")
        self.tree = self.git("write-tree")
        self.head = self.git("commit-tree", self.tree, "-p", self.base, "-m", "head")
        self.merge = self.commit("tested", self.head)
        self.revision = self.commit("released", self.head)
        self.enterContext(patch.object(release_gate, "git", self.git))

        source = dict(full_name=self.repo)
        self.pr = dict(number=23, merged=True, merge_commit_sha=self.revision, merged_at="2026-12-01T10:01:00Z",
                       head=dict(sha=self.head, repo=source, ref="feature"), base=dict(ref="main", repo=source))
        success = dict(status="completed", conclusion="success")
        self.run = dict(success, id=42, run_attempt=2, workflow_id=7, event="pull_request",
                        head_sha=self.head, head_branch="feature", repository=source, head_repository=source,
                        path=release_gate.WORKFLOW, pull_requests=[], run_started_at="2026-12-01T09:30:00Z",
                        updated_at="2026-12-01T10:00:30Z")
        self.step = dict(success, name=f"Full PR 23 {self.head} {self.merge} {self.tree} run 42/2",
                         started_at="2026-12-01T10:00:08Z", completed_at="2026-12-01T10:00:09Z")
        self.job = dict(success, name="PR gate", run_id=42, run_attempt=2, head_sha=self.head,
                        started_at="2026-12-01T10:00:00Z", completed_at="2026-12-01T10:00:10Z", steps=[self.step])
        self.commit_data = dict(sha=self.merge, tree=dict(sha=self.tree),
                                parents=[dict(sha=self.base), dict(sha=self.head)])
        self.jobs = dict(total_count=1, jobs=[self.job])
        self.api = {
            "actions/workflows/runtime.yml": dict(id=7, path=release_gate.WORKFLOW),
            f"actions/workflows/7/runs?event=pull_request&head_sha={self.head}&per_page=100":
                dict(total_count=1, workflow_runs=[self.run]),
            "actions/runs/42/attempts/2/jobs?per_page=100": self.jobs,
            f"git/commits/{self.merge}": self.commit_data,
        }

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, message, *extra):
        parents = [arg for sha in (self.base, *extra) for arg in ("-p", sha)]
        return self.git("commit-tree", self.tree, *parents, "-m", message)

    def mode(self, files=(), automatic=True):
        return release_gate.select_mode(self.repo, self.pr, files, self.pr["merge_commit_sha"],
                                        lambda path: self.api[path.removeprefix(f"repos/{self.repo}/")],
                                        automatic=automatic)

    def test_equal_tree_with_distinct_merge_squash_and_rebase_commits(self):
        for revision in (self.revision, self.commit("squash"), self.commit("rebased")):
            self.assertNotEqual(revision, self.merge)
            self.pr["merge_commit_sha"] = revision
            self.assertEqual(self.mode(), "package")
        self.assertEqual(self.mode(automatic=False), "full")

    def test_advanced_base_changes_tree(self):
        self.tree = self.git("rev-parse", self.base + "^{tree}")
        self.pr["merge_commit_sha"] = self.commit("different")
        self.assertEqual(self.mode(), "full")

    def test_untrusted_or_incomplete_evidence(self):
        for row, changes in (
            (self.run, dict(event="workflow_dispatch")), (self.run, dict(workflow_id=8)),
            (self.run, dict(path="other.yml")), (self.run, dict(head_sha=self.merge)),
            (self.run, dict(repository=dict(full_name="another/repo"))),
            (self.run, dict(pull_requests=[dict(number=9)])), (self.run, dict(conclusion="failure")),
            (self.job, dict(name="Acceptance gate")), (self.job, dict(conclusion="failure")),
            (self.job, dict(run_attempt=1)), (self.job, dict(run_id=43)), (self.job, dict(steps=[])),
            (self.jobs, dict(total_count=2, jobs=[self.job, self.job])),
            (self.job, dict(steps=[self.step, self.step])), (self.step, dict(conclusion="skipped")),
            (self.step, dict(name=self.step["name"].replace("42/2", "42/1"))),
            (self.step, dict(name=self.step["name"].replace("PR 23", "PR 24"))),
            (self.step, dict(name=self.step["name"].replace(self.tree, self.base))),
            (self.commit_data, dict(parents=[dict(sha=self.base), dict(sha=self.merge)])),
            (self.pr, dict(merged_at=self.step["completed_at"])),
        ):
            with self.subTest(changes=changes), patch.dict(row, changes):
                self.assertEqual(self.mode(), "full")
        with patch.object(release_gate, "verify", side_effect=RuntimeError("API unavailable")):
            self.assertEqual(self.mode(), "full")

    def test_gate_controls_cannot_attest_themselves(self):
        for path in (release_gate.WORKFLOW, "ci/gate.py", "ci/pr_scope.py", "packaging/check-release-notes.py"):
            self.assertEqual(self.mode([dict(filename="app", previous_filename=path)]), "full")
        (self.root / "ci").mkdir()
        (self.root / "ci/gate.py").touch()
        self.git("add", "ci")
        self.tree = self.git("write-tree")
        self.pr["merge_commit_sha"] = self.commit("modified controls")
        self.commit_data["tree"]["sha"] = self.tree
        self.step["name"] = f"Full PR 23 {self.head} {self.merge} {self.tree} run 42/2"
        self.assertEqual(self.mode(), "full")

    def test_gate_requires_both_platforms_and_installed_checks(self):
        plan = pr_scope.plan([])
        scope = dict(plan=json.dumps(plan))
        self.assertTrue(gate.full_profile(scope))
        self.assertFalse(gate.full_profile(dict(plan=json.dumps(plan | dict(platforms=["windows-latest"])))))
        self.assertFalse(gate.full_profile(scope | dict(plan=json.dumps(plan | dict(system=False)))))
        needs = {job: {"result": "success"} for job in gate.expected_jobs(plan)}
        needs["scope"]["outputs"] = scope
        gate.verify(needs)
        for job in ("package", "portable", "updater"):
            with self.assertRaises(ValueError):
                gate.verify(needs | {job: {"result": "failure"}})

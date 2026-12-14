from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from gate import check_tree
from pr_base import git, tested_base
from pr_scope import changed, plan


class TestedTree(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(root))
        git("init", "-q", "-b", "main", "origin")
        with chdir("origin"):
            git("config", "user.email", "ci@example.invalid")
            git("config", "user.name", "CI")
            git("config", "uploadpack.allowFilter", "true")

            def commit(path, *parents):
                file = Path(path)
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_text("", encoding="utf-8")
                git("add", ".")
                args = [arg for sha in parents for arg in ("-p", sha)]
                return git("commit-tree", git("write-tree"), "-m", path, *args)

            self.old = commit("pyproject.toml")
            self.head = commit("docs/this.md", self.old)
            Path("docs/this.md").unlink()
            other = commit("changes/edgpt/other.json", self.old)
            self.base = commit("src/marvin/edgpt/live.py", self.old, other)
            self.merge = commit("docs/this.md", self.base, self.head)
            # The target can move once more while the job waits in the queue.
            Path("docs/this.md").unlink()
            tip = commit("src/marvin/core/jobs.py", self.base)
            git("update-ref", "refs/heads/main", tip)
            git("update-ref", "refs/heads/tested", self.merge)
        git("clone", "-q", "--no-local", "--filter=blob:none", "--depth=2", "-b", "tested", "origin", "checkout")
        self.enterContext(chdir("checkout"))
        self.pr = {"base": {"ref": "main", "sha": self.old}, "head": {"sha": self.head}}

    def test_gate_rejects_moved_base_or_merge_tree(self):
        event = {"pull_request": dict(self.pr, number=226)}
        tree = git("rev-parse", "HEAD^{tree}")
        git("-C", "../origin", "update-ref", "refs/pull/226/merge", self.merge)
        git("-C", "../origin", "update-ref", "refs/pull/226/head", self.head)
        with self.assertRaisesRegex(ValueError, "Stale candidate"):
            check_tree(self.merge, tree, self.base, event)
        git("-C", "../origin", "update-ref", "refs/heads/main", self.base)
        check_tree(self.merge, tree, self.base, event)
        with self.assertRaisesRegex(ValueError, "Stale Git tree"):
            check_tree(self.merge, git("rev-parse", "HEAD^1^{tree}"), self.base, event)
        git("-C", "../origin", "update-ref", "refs/pull/226/merge", self.head)
        with self.assertRaisesRegex(ValueError, "Stale candidate"):
            check_tree(self.merge, tree, self.base, event)

    def test_neighbor_merged_while_pr_open(self):
        self.assertEqual(git("rev-parse", "--is-shallow-repository"), "true")
        current = dict(self.pr, base={"ref": "main", "sha": self.base})
        self.assertEqual(tested_base(current, self.merge), self.base)
        base = tested_base(self.pr, self.merge)
        self.assertEqual(base, self.base)
        stale, _ = changed(self.old, self.merge)
        self.assertIn("changes/edgpt/other.json", stale)
        self.assertTrue(plan(stale)["cockpit"])
        paths, protected = changed(base, self.merge)
        self.assertEqual(paths, ["docs/this.md"])
        self.assertFalse(plan(paths, protected)["code"])

    def test_wrong_checkout_head_parent_count_or_missing_sha_fails(self):
        with self.assertRaisesRegex(ValueError, "checkout"):
            tested_base(self.pr, self.head)
        with self.assertRaisesRegex(ValueError, "SHA merge"):
            tested_base(self.pr, None)
        with self.assertRaisesRegex(ValueError, "второй родитель"):
            tested_base(dict(self.pr, head={"sha": self.base}), self.merge)
        git("checkout", "-q", "--detach", self.head)
        with self.assertRaisesRegex(ValueError, "два разных родителя"):
            tested_base(self.pr, self.head)

    def test_wrong_base_branch_or_divergent_event_fails(self):
        self.pr["base"]["sha"] = self.head
        with self.assertRaisesRegex(ValueError, "не является предком"):
            tested_base(self.pr, self.merge)
        # A separate target pointing only at the PR head cannot vouch for base.
        git("-C", "../origin", "update-ref", "refs/heads/unrelated", self.head)
        self.pr["base"].update(ref="unrelated", sha=self.old)
        with self.assertRaisesRegex(ValueError, "первый родитель"):
            tested_base(self.pr, self.merge)

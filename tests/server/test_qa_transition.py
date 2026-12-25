"""Release activation and redacted diagnostic exposed to the ordinary MCP principal."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[2] / "packaging/server/deploy"
with patch.object(sys, "path", [str(DEPLOY), str(DEPLOY / "kit"), *sys.path]):
    import administration
    import lifecycle
    import qa_transition as qa


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(qa, 'BASE', self.base))

    def test_report_contains_no_process_data_or_untrusted_names(self):
        path = self.base / "qa-transition.json"
        secret = "EXAMPLE_PRIVATE_PASSWORD"
        for exc, category in ((subprocess.CalledProcessError(1, [secret], secret, secret), "command_failed"),
                              (subprocess.TimeoutExpired([secret], 1, secret, secret), "timeout"),
                              (ValueError(secret), "validation"), (RuntimeError(secret), "internal")):
            progress = qa.Progress()
            progress.step("publish")
            progress.step("start_core")
            self.assertEqual(json.loads(path.read_text())["state"], "running")
            progress.fail(exc)
            progress.fail(ValueError("secondary failure"))
            progress.write("rollback_verified")
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            self.assertNotIn(secret, path.read_text())
            report = json.loads(path.read_text())
            self.assertEqual(report["failure"]["stage"], "start_core")
            self.assertEqual(report["failure"]["reason"], category)
            with self.assertRaises(ValueError):
                progress.step(secret)
            with self.assertRaises(ValueError):
                progress.write(secret)

    def test_rollback_boundaries(self):
        for fault in ("backup", "publish", "start_core", "mobile", "identity", "start_tunnel", "verify_install", None):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as work:
                self.exercise(Path(work), fault)

    def test_inactive_reviewer_stays_stopped(self):
        self.exercise(self.base, None, active=False)

    def exercise(self, folder, fault, active=True):
        core = administration.core
        current = folder / 'current'
        current.symlink_to("old")
        release = folder / 'new'
        release.mkdir()
        (release / "admin").mkdir()
        (release / "admin/marvin-shell.socket").write_bytes(b"socket")
        (folder / "marvin-shell.socket").write_bytes(b"socket")
        (release / 'REVISION').write_text('head')
        for name in (core.SERVER, core.TUNNEL):
            (release / name).write_bytes(b"unit")
        progress = qa.Progress()
        saved = []
        calls = []
        reviews = []
        def check(stage):
            if fault == stage:
                raise ValueError("private message")
        def ctl(verb, name):
            calls.append((verb, name))
            if name == "marvin-review.service":
                self.assertEqual(verb, "restart")
                reviews.append(os.readlink(current))
            if verb == "start" and os.readlink(current) == "new":
                check("start_core" if name == core.SERVER else "start_tunnel")
        def publish(path, *_):
            if path.name == "new":
                check("publish")
            current.unlink()
            current.symlink_to(path.name)
        def identity():
            if os.readlink(current) == "new":
                check("identity")
            return "owner"
        with (patch.multiple(core, CURRENT=current, BASE=folder, UNITS=folder, ctl=ctl, publish=publish,
                             query=lambda *args: "active" if active else "inactive",
                             unit_pair=lambda: [b"unit"] * 2, validate=lambda tree: None,
                             stage=lambda *args: release, access_files=lambda _: "route"),
              patch.object(lifecycle, "backup", lambda: check("backup")),
              patch.object(lifecycle, "verify_install", lambda _: check("verify_install")),
              patch.multiple(administration, running_tunnel=lambda: "route", identity=identity,
                             read=lambda name: "192.168.9.9/24" if name == "mobile-network" else True,
                             shell_slots=lambda *_: None, wait_mobile=lambda _: check("mobile"),
                             save=lambda *args: saved.append(args))):
            def upgrade():
                return administration.upgrade({"digest": "old"}, {"revision": "head", "digest": "new"},
                                              staged=release, progress=progress)
            if fault:
                with self.assertRaises(ValueError):
                    upgrade()
                self.assertEqual(progress.failure["stage"], fault)
                self.assertFalse(saved)
            else:
                self.assertEqual(upgrade()["digest"], "new")
                self.assertEqual(saved[0][0], "installed")
        self.assertEqual(os.readlink(current), "old" if fault else "new")
        self.assertEqual([call for call in calls if call[0] == "start"][-2:],
                         [("start", core.SERVER), ("start", core.TUNNEL)])
        if active:
            self.assertEqual(reviews[-1], "old" if fault else "new")
        else:
            self.assertEqual(reviews, [])

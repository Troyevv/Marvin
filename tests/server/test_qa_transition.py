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

    def test_portal_presence_unit_upgrade_and_rollback(self):
        for fault in (None, "publish", "switch", "reload", "verify_install"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as work:
                self.exercise(Path(work), fault, migrate=True)

    def test_portal_presence_rejects_other_unit_changes(self):
        for change in ("extra", "mode", "tunnel", "edited"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as work:
                self.exercise(Path(work), None, migrate=True, change=change)

    def exercise(self, folder, fault, active=True, migrate=False, change=None):
        core = administration.core
        current = folder / 'current'
        current.symlink_to("old")
        release = folder / 'new'
        release.mkdir()
        (release / "admin").mkdir()
        (release / "admin/marvin-shell.socket").write_bytes(b"socket")
        (folder / "marvin-shell.socket").write_bytes(b"socket")
        (release / 'REVISION').write_text('head')
        server = (DEPLOY / core.SERVER).read_text(encoding="utf-8").encode()
        added = b"RuntimeDirectory=marvin-portal-members\nRuntimeDirectoryMode=0755\n"
        self.assertEqual(server.count(added), 1)
        old = [server.replace(added, b"") if migrate else server, b"tunnel"]
        new = [server, b"tunnel"]
        if change == "extra":
            new[0] += b"PrivateTmp=no\n"
        elif change == "mode":
            new[0] = server.replace(b"0755", b"0777")
        elif change == "tunnel":
            new[1] += b"changed"
        previous = folder / "old"
        previous.mkdir()
        for name, prior, candidate in zip((core.SERVER, core.TUNNEL), old, new, strict=True):
            (release / name).write_bytes(candidate)
            (previous / name).write_bytes(prior)
            (folder / name).write_bytes(prior)
        if change == "edited":
            (previous / core.SERVER).write_bytes(b"original")
        def installed():
            return [(folder / name).read_bytes() for name in (core.SERVER, core.TUNNEL)]
        progress = qa.Progress()
        saved = []
        calls = []
        reviews = []
        def check(stage):
            if fault == stage:
                raise ValueError("private message")
        def ctl(verb, name=None):
            calls.append((verb, name))
            if verb == "daemon-reload" and os.readlink(current) == "new":
                check("reload")
            if name == "marvin-review.service":
                self.assertEqual(verb, "restart")
                reviews.append(os.readlink(current))
            if verb == "start" and os.readlink(current) == "new":
                check("start_core" if name == core.SERVER else "start_tunnel")
        def publish(path, pending, retry, before, after):
            self.assertEqual(installed(), before)
            self.assertEqual(after, new if path.name == "new" else old)
            if path.name == "new":
                check("publish")
            for name, value in zip((core.SERVER, core.TUNNEL), after, strict=True):
                (folder / name).write_bytes(value)
            if fault == "switch":
                pending.symlink_to(path.name)
                check("switch")
            current.unlink()
            current.symlink_to(path.name)
        def identity():
            if os.readlink(current) == "new":
                check("identity")
            return "owner"
        with (patch.multiple(core, CURRENT=current, BASE=folder, UNITS=folder, ctl=ctl, publish=publish,
                             query=lambda *args: "active" if active else "inactive",
                             unit_pair=installed, validate=lambda tree: None,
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
            if change:
                with self.assertRaises(ValueError):
                    upgrade()
                self.assertFalse(calls)
                self.assertFalse(saved)
                return
            if fault:
                with self.assertRaises(ValueError):
                    upgrade()
                self.assertEqual(progress.failure["stage"], "publish" if fault in ("reload", "switch") else fault)
                self.assertFalse(saved)
            else:
                self.assertEqual(upgrade()["digest"], "new")
                self.assertEqual(saved[0][0], "installed")
        self.assertEqual(os.readlink(current), "old" if fault else "new")
        self.assertFalse(os.path.lexists(folder / ".next"))
        self.assertEqual(installed(), old if fault else new)
        reloads = calls.count(("daemon-reload", None))
        expected = {None: 1, "publish": 0, "switch": 1, "reload": 2, "verify_install": 2}
        self.assertEqual(reloads, expected[fault] if migrate else 0)
        self.assertEqual([call for call in calls if call[0] == "start"][-2:],
                         [("start", core.SERVER), ("start", core.TUNNEL)])
        if active:
            self.assertEqual(reviews[-1], "old" if fault else "new")
        else:
            self.assertEqual(reviews, [])

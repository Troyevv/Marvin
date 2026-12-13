import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from marvin.pr_testing import session
from marvin.updates import transaction as tx


class LaunchEnvironment(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(tx, installed=lambda: True, WORK=self.root,
                                         PROFILE=self.root.parent / "installed" / "user",
                                         JOURNAL=self.root / "transaction.json"))
        self.enterContext(patch.dict(os.environ, MARVIN_UPDATE_PROBE="old", MARVIN_UPDATE_RETURN="committed",
                                     CONTROL_PLANE_API_KEY="private", KEEP="ok"))

    def test_pr_window_candidate_and_return_do_not_inherit_the_update(self):
        proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"ready\n"))
        proc.poll.return_value = 0
        with (patch.object(session, "prepare_profile"), patch.object(session, "reopen", return_value=False),
              patch.object(session.subprocess, "Popen", return_value=proc) as start,
              patch.object(session, "WindowsChild") as child):
            session.open_window("light", "panel")
            session.launch_test(self.root, self.root / "profile", 8765)
            session.launch_product(8765)
        self.assertEqual(len(start.call_args_list), 2)
        for env in [child.call_args.args[1], *(call.kwargs.get("env") for call in start.call_args_list)]:
            self.assertIsNotNone(env)
            self.assertEqual(env["KEEP"], "ok")
            for key in ("MARVIN_UPDATE_PROBE", "MARVIN_UPDATE_RETURN", "CONTROL_PLANE_API_KEY"):
                self.assertNotIn(key, env.keys())
        self.assertEqual(os.environ["MARVIN_UPDATE_PROBE"], "old")
        self.assertFalse(tx.JOURNAL.exists())

    def test_old_supervisor_cannot_turn_a_normal_launch_into_a_probe(self):
        from marvin import runtime
        from marvin.updates import admin
        for managed, journal in ((True, False), (False, True)):
            with self.subTest(managed=managed), patch.dict(os.environ, MARVIN_UPDATE_PROBE="old"):
                if journal:
                    tx.write(tx.JOURNAL, dict(phase="probe", nonce="another"))
                profile = tx.PROFILE if managed else self.root.parent / "pr-testing/session-qa/profile"
                with (patch.object(tx, "installed", return_value=managed),
                      patch.object(runtime.sys, "argv", ["Marvin", "--profile", str(profile)]),
                      patch.object(admin, "handoff", return_value=True) as handoff):
                    runtime.main()
                    handoff.assert_called_once()
                    self.assertNotIn("MARVIN_UPDATE_PROBE", os.environ.keys())
                    self.assertEqual(tx.JOURNAL.exists(), journal)

    def test_active_installed_probe_still_requires_nonce_and_phase(self):
        from marvin import runtime
        from marvin.updates import admin
        for nonce, phase in (("bad", "probe"), ("old", "switch")):
            tx.write(tx.JOURNAL, dict(phase=phase, nonce=nonce))
            with (patch.object(runtime.sys, "argv", ["Marvin"]),
                  patch.object(admin, "handoff", return_value=False), patch.object(runtime, "prepare_profile"),
                  self.assertRaisesRegex(ValueError, "Неизвестный сеанс проверки")):
                runtime.main()

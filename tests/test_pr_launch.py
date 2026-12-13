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
        self.assertNotIn("--pr-return", start.call_args.args[0])
        self.assertNotIn("--pr-return", child.call_args.args[0])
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

    def test_return_checks_original_runtime_and_panel_not_just_the_port(self):
        high = ("owner", 1, 2, True, 12288)
        medium = ("owner", 1, 3, False, 8192)
        restricted = ("owner", 1, 2, True, 8192)
        status = dict(pid=30, ui_pid=31, updates={"enabled": True}, mcp="listening")
        with patch.object(session.ipc, "request", return_value=status):
            for original, runtime, panel, ok in (
                    (high, high, high, False), (medium, medium, medium, True),
                    (high, restricted, high, False), (restricted, restricted, restricted, False),
                    (high, high, medium, False), (medium, high, high, False),
                    (high, ("another", *high[1:]), high, False),
                    (high, ("owner", 2, *high[2:]), high, False),
                    (high, ("owner", 1, 1, True, 12288), high, False)):
                with self.subTest(original=original, runtime=runtime, panel=panel), patch.object(
                        session, "_launch_identity", side_effect={30: runtime, 31: panel}.__getitem__):
                    self.assertEqual(session.product_ready(original), ok)
            with patch.object(session, "_launch_identity", side_effect=PermissionError()):
                self.assertFalse(session.product_ready(high))

    def test_mixed_token_stops_before_handoff_and_cannot_relaunch_product(self):
        high = ("owner", 1, 2, True, 12288)
        restricted = ("owner", 1, 2, True, 8192)
        with (patch.object(session, "_launch_identity", return_value=restricted),
              patch.object(session, "local_only"), patch.object(session, "check_profile"),
              patch.object(session.ipc, "request", return_value={"pid": 30, "ui_pid": 31}) as ipc,
              patch.object(session, "launch_product") as launch):
            with self.assertRaises(session.LaunchError):
                session.run_session((Mock(), self.root), None, "panel", Mock())
            ipc.assert_called_once_with(tx.PROFILE, "status")
            with self.assertRaises(session.ReturnError):
                session.restore_product(8765, high)
            launch.assert_not_called()

    def test_admin_before_profile_or_database_only_opens_verified_ordinary_panel(self):
        from marvin import runtime
        from marvin.updates import admin
        os.environ.pop("MARVIN_UPDATE_PROBE")
        high = ("owner", 1, 2, True, 12288)
        with (patch.object(runtime.sys, "argv", ["Marvin"]),
              patch.object(admin, "require_ordinary_token", side_effect=PermissionError),
              patch.object(runtime, "prepare_profile") as prepare, patch.object(runtime, "run") as run,
              patch.object(admin.ipc, "request", return_value={"pid": 42}) as ipc):
            for token in (high, ("owner", 2, 3, False, 8192), ("other", 1, 3, False, 8192),
                          ("owner", 1, 2, True, 8192)):
                with patch.object(session, "_launch_identity", side_effect=[token, high]), self.assertRaises(admin.LaunchDenied):
                    runtime.main()
            with patch.object(session, "_launch_identity", side_effect=[("owner", 1, 3, False, 8192), high]):
                runtime.main()
            ipc.assert_called_with(tx.PROFILE, "open_ui")
            with patch.object(runtime.sys, "argv", ["Marvin", "--stop"]), self.assertRaises(admin.LaunchDenied):
                runtime.main()
            prepare.assert_not_called()
            run.assert_not_called()

    def test_shell_must_be_ordinary_and_in_the_same_logon(self):
        import ctypes
        import sys
        from marvin.updates import admin
        shell = Mock()
        shell.GetWindowThreadProcessId.return_value = (1, 23)
        user = ("owner", 1, 3, False, 8192)
        high = ("owner", 1, 2, True, 12288)
        with patch.dict(sys.modules, win32process=shell), patch.object(ctypes, "windll", create=True):
            for token in (high, ("owner", 2, 3, False, 8192), ("other", 1, 3, False, 8192),
                          ("owner", 1, 2, True, 8192), user):
                with patch.object(session, "_launch_identity", side_effect=[token, high]):
                    self.assertEqual(admin.ordinary_shell(), token == user)

    def test_only_exact_probe_can_adopt_port_and_nonce_once(self):
        from marvin.updates import admin
        state = dict(phase="probe", nonce="a"*32, id="c"*32, port=17895)
        tx.write(tx.JOURNAL, state)
        marker = self.root / state["id"] / "ordinary-probe"
        marker.parent.mkdir()
        args = Mock(headless=False, restore=None, module=None, stop=False, status=False, audit=None, profile=None)
        os.environ.pop("MARVIN_UPDATE_PROBE")
        admin.resume_probe(args)
        self.assertNotIn("MARVIN_UPDATE_PROBE", os.environ)
        marker.write_text("b"*32)
        with self.assertRaises(admin.LaunchDenied):
            admin.resume_probe(args)
        marker.write_text(state["nonce"])
        admin.resume_probe(args)
        self.assertEqual(os.environ.pop("MARVIN_UPDATE_PROBE"), state["nonce"])
        self.assertEqual(args.port, state["port"])
        self.assertFalse(marker.exists())
        admin.resume_probe(args)
        self.assertNotIn("MARVIN_UPDATE_PROBE", os.environ)

    def test_rejected_uac_does_not_run_or_log_an_unhandled_exception(self):
        from marvin import _windows_launcher, runtime
        from marvin.updates.admin import LaunchDenied
        with (patch.dict(os.environ, LOCALAPPDATA=str(self.root)),
              patch.object(_windows_launcher.multiprocessing, "set_executable"),
              patch.object(_windows_launcher, "show_error") as show,
              patch.object(runtime, "main", side_effect=LaunchDenied("UAC"))):
            self.assertEqual(_windows_launcher.launch(), 67)
            show.assert_called_once_with("UAC")
            self.assertEqual((self.root / "Marvin/launcher.log").read_text().strip(), "UAC")

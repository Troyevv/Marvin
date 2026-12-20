"""PRO-01: observe the shipped Qt viewer without starting an update."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from marvin.updates import transaction as tx


class UpdateVisibilityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, MARVIN_QA_PANEL_TRACE=temp.name,
                        QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")

    def viewer_pid(self, child):
        # Windows venv launchers can delegate to another process. Ask the
        # interpreter independently of the trace whose PID we are testing.
        pid = int(child.stdout.readline())
        print(f"Launcher PID {child.pid}, viewer PID {pid}", flush=True)
        return pid

    def events(self, pid):
        path = self.root / f"{pid}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True)
                if line.endswith(b"\n")]

    def test_viewer_exposes_window_and_receives_transient_phases(self):
        script = ("import os, runpy; print(os.getpid(), flush=True); "
                  "runpy.run_module('marvin.updates.progress', run_name='__main__')")
        for theme in ("marvin", "covas"):
            with self.subTest(theme=theme), subprocess.Popen(
                [sys.executable, "-I", "-c", script, theme, "waiting"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env,
            ) as child:
                try:
                    pid = self.viewer_pid(child)
                    deadline = time.monotonic() + 15
                    while child.poll() is None and time.monotonic() < deadline:
                        if any(e["stage"] == "window.first_frame" for e in self.events(pid)):
                            break
                        time.sleep(.05)
                    child.communicate(b"copy\napply\nmigrate\nswitch\nprobe\nrecovery\n", timeout=10)
                finally:
                    if child.poll() is None:
                        child.kill()
                self.assertEqual(child.returncode, 0)
                events = self.events(pid)
                stages = [e["stage"] for e in events]
                for stage in ("viewer.root", "window.exposed", "window.first_frame", "viewer.eof"):
                    self.assertIn(stage, stages)
                self.assertEqual([e["phase"] for e in events if e["stage"] == "viewer.received"],
                                 ["copy", "apply", "migrate", "switch", "probe", "recovery"])
                self.assertTrue(all(e["pid"] == pid and e["monotonic_ns"] > 0 for e in events))
                self.assertNotIn(str(self.root), str(events))

    def test_missing_qml_is_observable(self):
        script = """
import os
print(os.getpid(), flush=True)
from marvin.updates import progress
progress.__file__ = 'missing/viewer/progress.py'
progress.main()
"""
        with subprocess.Popen([sys.executable, "-I", "-c", script, "marvin", "waiting"],
                              env=self.env, cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as child:
            pid = self.viewer_pid(child)
            self.assertEqual(child.wait(timeout=15), 0)
        stages = [e["stage"] for e in self.events(pid)]
        self.assertIn("viewer.no_root", stages)
        self.assertNotIn("window.first_frame", stages)

    def test_trace_unavailable_or_disabled(self):
        for trace in ("", str(self.root / "missing")):
            with self.subTest(trace=trace):
                subprocess.run([sys.executable, "-I", "-m", "marvin.updates.progress", "marvin", "waiting"],
                               env=dict(self.env, MARVIN_QA_PANEL_TRACE=trace),
                               cwd=self.root, input=b"probe\n", timeout=15, check=True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_worker_traces_journal_and_pipe_separately(self):
        import io
        from types import SimpleNamespace
        from marvin.ui import startup_trace

        journal = self.root / "transaction.json"
        tx.write(journal, {"nonce": "private", "phase": "waiting"})
        stream = io.BytesIO()
        output = io.StringIO()
        with (patch.object(startup_trace, "_events", output),
              patch.multiple(tx, JOURNAL=journal, _progress=SimpleNamespace(stdin=stream))):
            tx.record("apply")
            tx.show_phase("migrate")
            self.assertEqual(tx.read(journal)["phase"], "apply")
            self.assertEqual(stream.getvalue(), b"apply\nmigrate\n")
            stream.close()
            tx.record("switch")
            tx.show_phase("recovery")
            self.assertEqual(tx.read(journal)["phase"], "switch")
        self.assertNotIn("private", output.getvalue())
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([(e["stage"], e["phase"]) for e in events], [
            ("worker.journal", "apply"), ("worker.sent", "apply"), ("worker.sent", "migrate"),
            ("worker.journal", "switch"), ("worker.pipe_failed", "switch"),
            ("worker.pipe_failed", "recovery"),
        ])

    def test_viewer_launch_failure_cannot_block_commit_or_expose_paths(self):
        import io
        from marvin.ui import startup_trace

        txn = self.root / ("1" * 32)
        exe = txn / "runner/python/pythonw.exe"
        journal = self.root / "transaction.json"
        tx.write(journal, {"id": txn.name, "phase": "waiting"})
        output = io.StringIO()
        with (patch.object(startup_trace, "_events", output),
              patch.multiple(tx, WORK=self.root, JOURNAL=journal, PROFILE=self.root),
              patch.object(sys, "executable", str(exe)),
              patch.object(tx.subprocess, "Popen", side_effect=OSError("private-path")),
              patch.object(tx, "execute", side_effect=lambda *_: tx.record("commit")),
              patch.object(tx, "finish_commit") as commit):
            tx.worker()
            commit.assert_called_once()
        self.assertNotIn("private-path", output.getvalue())
        self.assertEqual([json.loads(line)["stage"] for line in output.getvalue().splitlines()],
                         ["worker.start", "worker.viewer_failed", "worker.journal",
                          "worker.committed", "worker.exit"])

    def test_replacement_uses_live_milestone_and_same_clock(self):
        from unittest.mock import Mock
        lost = Mock(pid=41)
        options = dict(theme="covas", current="v1", target="v2")
        journal = self.root / "transaction.json"
        tx.write(journal, dict(phase="apply"))
        with (patch.multiple(tx, JOURNAL=journal, _progress=lost, _stage=("migrate", 42.5)),
              patch.object(tx.subprocess, "Popen", return_value=Mock(pid=42)) as launch):
            tx._watch_viewer(lost, options)
            self.assertEqual(launch.call_count, 2)
            args = launch.call_args.args[0]
            self.assertEqual(args[3:6], ["marvin.updates.progress", "covas", "migrate"])
            self.assertEqual(json.loads(args[6]), options)
            self.assertEqual(args[7], "42.5")
            self.assertEqual(tx.read(journal), dict(phase="apply"))

    def test_return_publication_survives_old_viewer_lock_and_missing_notification(self):
        from PySide6.QtCore import QLockFile
        from marvin.updates import panel_receipt
        from marvin.updates.progress import Progress

        path = self.root / "panel-return.json"
        tx.write(path, dict(version="v1", state="deferred"))
        viewer = Progress("marvin", "returning", dict(target="v2", receipt=str(path)))
        lock = QLockFile(str(path.with_suffix(".lock")))
        self.assertTrue(lock.tryLock(0))
        try:
            with patch("marvin.updates.progress.QTimer") as timer:
                panel_receipt.publish(path, dict(version="v2", state="visible"))
                with patch.object(panel_receipt, "read", side_effect=PermissionError(13, "sharing")):
                    viewer.check_return()
                    viewer.check_return()
                timer.singleShot.assert_called_once()
                self.assertFalse(viewer.mayClose())
                timer.singleShot.call_args.args[1]()
                self.assertTrue(viewer.mayClose())
        finally:
            lock.unlock()

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_observer_allows_delete_access_for_atomic_publication(self):
        import win32con
        import win32file
        from marvin.updates import panel_receipt

        path = self.root / "panel-return.json"
        tx.write(path, dict(pid=7876, state="deferred"))
        read = win32file.ReadFile

        def check_sharing(handle, size):
            # Request the exact access denied by a regular open("rb").
            other = win32file.CreateFile(str(path), win32con.DELETE,
                win32con.FILE_SHARE_READ | win32con.FILE_SHARE_DELETE,
                None, win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
            other.Close()
            return read(handle, size)

        with patch.object(win32file, "ReadFile", side_effect=check_sharing) as observer:
            self.assertEqual(panel_receipt.read(path)["state"], "deferred")
            observer.assert_called_once()
        panel_receipt.publish(path, dict(pid=7876, state="visible"))
        self.assertEqual(panel_receipt.read(path)["state"], "visible")

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_return_recovers_from_real_access_denial_without_a_second_notification(self):
        import win32con
        import win32file
        from marvin.updates.progress import Progress

        path = self.root / "panel-return.json"
        viewer = Progress("marvin", "returning", dict(target="v1", receipt=str(path)))
        tx.write(path, dict(version="v1", state="visible"))
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ, 0, None,
                                      win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
        try:
            with self.assertRaises(PermissionError):
                tx.read(path)
            with patch("marvin.updates.progress.QTimer") as timer:
                viewer.check_return()
                timer.singleShot.assert_called_once()
                self.assertFalse(viewer.mayClose())
        finally:
            handle.Close()
        timer.singleShot.call_args.args[1]()
        self.assertTrue(viewer.mayClose())

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_old_reader_holds_receipt_during_deferred_to_visible(self):
        from marvin.updates import panel_receipt

        path = self.root / "panel-return.json"
        tx.write(path, dict(pid=4752, version="v1", state="deferred"))
        with path.open("rb") as old, patch.object(panel_receipt.time, "sleep", side_effect=lambda _: old.close()) as retry:
            panel_receipt.publish(path, dict(pid=4752, version="v1", state="visible"))
            retry.assert_called_once()
        self.assertEqual(panel_receipt.read(path)["state"], "visible")

    def test_permanent_panel_write_denial_is_not_success(self):
        from marvin.updates import panel_receipt

        path = self.root / "panel-return.json"
        error = PermissionError(13, "access denied")
        error.winerror = 5
        with patch.object(tx, "write", side_effect=error) as write, patch.object(panel_receipt.time, "sleep"):
            with self.assertRaises(PermissionError):
                panel_receipt.publish(path, dict(state="visible"))
            self.assertEqual(write.call_count, 5)
        self.assertFalse(path.exists() or path.with_suffix(".lock").exists())

    def test_only_new_matching_receipt_finishes_viewer(self):
        from marvin.updates.progress import Progress

        path = self.root / "panel-return.json"
        tx.write(path, dict(version="v2", state="visible"))
        viewer = Progress("marvin", "returning", dict(target="v2", current="v1", receipt=str(path)))
        viewer.check_return()
        self.assertFalse(viewer.mayClose())
        for version, state in (("v1", "visible"), ("v2", "unknown"), ("v2", "deferred")):
            tx.write(path, dict(version=version, state=state))
            os.utime(path, ns=(viewer.previous + 1000000000,) * 2)
            viewer.check_return()
            self.assertEqual(viewer.mayClose(), state == "deferred")

    def test_viewer_identity_survives_path_aliases_but_not_other_runners(self):
        from unittest.mock import Mock

        txn = self.root / "Марвин QA"
        exe = txn / "runner/python/python.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        process = Mock()
        process.exe.return_value = str(exe)
        process.cmdline.return_value = [str(exe), "-I", "-m", "marvin.updates.progress", "covas", "apply"]
        self.assertTrue(tx._is_viewer_process(process, txn / "runner" / ".."))
        if os.name == "nt":
            import win32api
            short = Path(win32api.GetShortPathName(str(txn)))
            process.exe.return_value = str(short / exe.relative_to(txn))
            self.assertTrue(tx._is_viewer_process(process, txn))
            process.exe.return_value = str(exe)
        decoy = self.root / "other" / exe.relative_to(txn)
        decoy.parent.mkdir(parents=True)
        os.link(exe, decoy)
        process.exe.return_value = str(decoy)
        self.assertFalse(tx._is_viewer_process(process, txn))
        process.exe.return_value = str(exe)
        process.cmdline.return_value = [str(exe), "-I", "-c", "pass", "marvin.updates.progress"]
        self.assertFalse(tx._is_viewer_process(process, txn))

    def test_handoff_stops_at_first_visible_window_or_worker_exit(self):
        from unittest.mock import Mock

        child = Mock()
        with (patch.object(tx, "os", Mock(name="os")) as platform,
              patch.object(tx, "viewer_window", return_value=42) as lookup,
              patch.object(tx.time, "sleep") as sleep):
            platform.name = "nt"
            child.poll.return_value = None
            tx.wait_for_viewer(self.root, child)
            child.poll.return_value = 1
            tx.wait_for_viewer(self.root, child)
            lookup.assert_called_once_with(self.root)
            sleep.assert_not_called()

    def test_busy_reentry_never_dispatches_a_second_worker(self):
        journal = self.root / "transaction.json"
        tx.write(journal, dict(id="a" * 32))
        with (patch.multiple(tx, JOURNAL=journal, WORK=self.root),
              patch.object(tx, "restore_viewer", return_value=True) as restore,
              patch.object(tx, "spawn_worker") as spawn):
            tx.restart_pending()
            restore.assert_called_once_with(self.root / ("a" * 32))
            spawn.assert_not_called()

    def test_background_stop_reply_does_not_erase_handoff(self):
        from concurrent.futures import Future
        from types import SimpleNamespace
        from unittest.mock import Mock
        from marvin.ui.panel import RuntimePanel

        for phase in ("ready", "install"):
            panel = SimpleNamespace(pending={"events": None}, busy="", closed=False,
                                    snapshot={"updates": {"phase": phase}}, dialog={},
                                    changed=Mock(), error=Mock())
            reply = Future()
            reply.set_exception(ValueError("runtime_stopping"))
            RuntimePanel.finish(panel, "events", reply, None)
            self.assertEqual(panel.snapshot, {"updates": {"phase": phase}})
            panel.error.assert_not_called()

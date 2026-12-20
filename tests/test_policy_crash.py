"""Inspect a real Gateway through a hard process stop, restart and durable revocation."""

import faulthandler
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path

import httpx
import psutil


def drive(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None, flight_feed=None):
    faulthandler.enable()
    faulthandler.dump_traceback_later(20)
    from PySide6.QtTest import QSignalSpy, QTest
    from marvin.core.config import atomic_write
    from PySide6.QtWidgets import QApplication
    from marvin.ui.panel import RuntimePanel
    from control_center_capture import click, visual_item

    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty, flight_feed)
    stage = os.environ["MARVIN_POLICY_TEST"]
    try:
        window = panel.window
        window.resize(1200, 820)
        window.go("settings", "", 1)
        # The parent owns the single 28 s deadline across startup and all edits.
        def wait_for(phase, check):
            print(f"policy stage={stage} panel={os.getpid()} phase={phase}", flush=True)
            while True:
                QTest.qWait(25)
                if value := check():
                    return value

        def control(name):
            try:
                # wait_for owns polling; a missing/closed popup must not spend
                # another five seconds inside this predicate.
                item = visual_item(window, name, timeout=0)
            except AssertionError:
                return None
            if item.isEnabled() and item.width() > 0 and item.height() > 0:
                return item

        wait_for("settings", lambda: window.isExposed() and control("grant-read"))

        def select(grant, choice):
            name = "grant-" + grant
            combo = wait_for(name, lambda: control(name))
            activated = QSignalSpy(combo.activated)
            click(window, name, item=combo)
            option = f"{name}-option-{choice}"
            item = wait_for(option, lambda: control(option))
            click(window, option, item=item)
            wait_for(name + "-applied", lambda: activated.count() and
                     combo.property("currentIndex") == choice and
                     bool(access.live[grant].value) == (choice != 0) and
                     bool(access.permanent[grant].value) == (choice == 2) and
                     not control(option))
            assert activated.count() == 1 and activated.at(0) == [choice]

        if stage == "write":
            select("read", 2)
            select("jobs", 1)
            select("system_file_metadata", 2)
        elif stage == "restored":
            # An existing profile with metadata access needs a separate local decision.
            assert visual_item(window, "grant-system_file_metadata").property("currentIndex") == 2
            assert visual_item(window, "grant-system_file_analysis").property("currentIndex") == 0
            assert not access.live["system_file_analysis"].value
            select("system_file_analysis", 2)
            access.require("system_file_analysis")
        elif stage == "revoke":
            assert visual_item(window, "grant-read").property("currentIndex") == 2
            assert visual_item(window, "grant-jobs").property("currentIndex") == 0
            assert visual_item(window, "grant-system_file_analysis").property("currentIndex") == 2
            select("system_file_analysis", 0)
            assert not access.live["system_file_analysis"].value
            select("read", 0)
        elif stage == "final":
            assert visual_item(window, "grant-system_file_analysis").property("currentIndex") == 0
            access.require("system_file_metadata")
        faulthandler.cancel_dump_traceback_later()
        atomic_write(profile / "ready", str(os.getpid()).encode())
        app.exec()
    except BaseException:
        atomic_write(profile / "error", traceback.format_exc().encode())
    finally:
        panel.close()


class PersistentAccessTest(unittest.TestCase):
    def test_crash_restore_session_and_durable_revocation_at_gateway(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
            journal = profile / "synthetic-journal"
            journal.mkdir()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]

            def allowed(name):
                with httpx.Client(trust_env=False) as http:
                    body = http.post(
                        f"http://127.0.0.1:{port}/mcp",
                        headers={"Accept": "application/json, text/event-stream"},
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {"name": name, "arguments": {}},
                        },
                    ).json()["result"]
                if body["isError"]:
                    self.assertEqual(
                        body["structuredContent"]["code"], "permission_denied"
                    )
                return not body["isError"]

            for stage, read, jobs in (
                ("write", True, True),
                ("restored", True, False),
                ("revoke", False, False),
                ("final", False, False),
            ):
                ready = profile / "ready"
                ready.unlink(missing_ok=True)
                trace = profile / f"policy-{stage}.log"
                with trace.open("wb") as log:
                    process = subprocess.Popen(
                        [
                            sys.executable,
                            __file__,
                            "--profile",
                            directory,
                            "--port",
                            str(port),
                        ],
                        env=os.environ
                        | {
                            "MARVIN_POLICY_TEST": stage,
                            "ELITE_JOURNAL_DIR": str(journal),
                            "QT_QPA_PLATFORM": "offscreen",
                            "QT_QUICK_BACKEND": "software",
                        },
                        stderr=subprocess.STDOUT,
                        stdout=log,
                    )
                try:
                    end = time.monotonic() + 28
                    while (
                        time.monotonic() < end
                        and not ready.exists()
                        and not (profile / "error").exists()
                        and process.poll() is None
                    ):
                        time.sleep(0.08)
                    if (profile / "error").exists():
                        self.fail((profile / "error").read_text(encoding="utf-8"))
                    self.assertTrue(ready.exists(), f"{stage}: launcher={process.pid}, exit={process.poll()}")
                    ui = psutil.Process(int(ready.read_text()))
                    self.assertIn(ui, psutil.Process(process.pid).children(recursive=True), stage)
                    self.assertEqual(
                        (allowed("marvin_get_status"), allowed("marvin_list_tasks")),
                        (read, jobs),
                        stage,
                    )
                    self.assertTrue(ui.is_running(), stage)
                except BaseException:
                    report = trace.read_text(encoding="utf-8", errors="replace")[-16384:]
                    print(report, flush=True)
                    if target := os.getenv("MARVIN_TEST_CAPTURE_CONNECTION"):
                        Path(target).mkdir(exist_ok=True, parents=True)
                        (Path(target) / trace.name).write_text(report, encoding="utf-8")
                    raise
                finally:
                    parent = (
                        psutil.Process(process.pid) if process.poll() is None else None
                    )
                    children = parent.children(recursive=True) if parent else []
                    process.kill()
                    process.wait(10)
                    for child in children:
                        try:
                            child.kill()
                        except psutil.NoSuchProcess:
                            pass
                    psutil.wait_procs(children, timeout=2)

    def test_write_error_does_not_grant_access(self):
        from unittest.mock import patch
        from marvin.mcp.access import LocalAccess

        with tempfile.TemporaryDirectory() as directory:
            access = LocalAccess(Path(directory))
            with (
                patch("marvin.mcp.policy.atomic_write", side_effect=OSError("full")),
                self.assertRaises(OSError),
            ):
                access.set_policy("read", "always")
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                access.require("read")
            access.set_policy("read", "always")
            with (
                patch("marvin.mcp.policy.atomic_write", side_effect=OSError("full")),
                self.assertRaises(OSError),
            ):
                access.set_policy("read", "denied")
            access.restore_policy()
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                access.require("read")


if __name__ == "__main__":
    faulthandler.enable()
    faulthandler.dump_traceback_later(20)
    from unittest.mock import patch
    from marvin import runtime

    with patch.object(runtime, "run_panel", drive):
        runtime.main()

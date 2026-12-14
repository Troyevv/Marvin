"""Inspect a real Gateway through a hard process stop, restart and durable revocation."""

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


def drive(channel, access, profile, focus, shutdown, token, opened=None, media_dirty=None):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from marvin.ui.panel import RuntimePanel
    from control_center_capture import click, visual_item

    app = QApplication([])
    panel = RuntimePanel(channel, access, profile, focus, shutdown, token, opened, media_dirty)
    stage = os.environ["MARVIN_POLICY_TEST"]
    try:
        window = panel.window
        window.resize(1200, 820)
        window.go("settings", "", 1)
        QTest.qWait(220)

        def select(grant, choice):
            click(window, "grant-" + grant)
            QTest.qWait(90)
            click(window, f"grant-{grant}-option-{choice}")
            QTest.qWait(90)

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
        (profile / "ready").write_text(str(os.getpid()))
        app.exec()
    except BaseException:
        (profile / "error").write_text(traceback.format_exc())
    finally:
        panel.close()


class PersistentAccessTest(unittest.TestCase):
    def test_crash_restore_session_and_durable_revocation_at_gateway(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory)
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
                        "QT_QPA_PLATFORM": "offscreen",
                        "QT_QUICK_BACKEND": "software",
                    },
                    stderr=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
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
                        self.fail((profile / "error").read_text())
                    self.assertTrue(ready.exists(), stage)
                    self.assertEqual(
                        (allowed("marvin_get_status"), allowed("marvin_list_tasks")),
                        (read, jobs),
                        stage,
                    )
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
    from unittest.mock import patch
    from marvin import runtime

    with patch.object(runtime, "run_panel", drive):
        runtime.main()

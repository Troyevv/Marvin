"""Render both R1.6 pages in production Qt Quick. Synthetic data lives only in this test."""

import os
import subprocess
import sys
import unittest


class BriefingUITest(unittest.TestCase):
    def test_pages_and_startup_policy(self):
        child = subprocess.run(
            [sys.executable, __file__],
            check=False,
            capture_output=True,
            text=True,
            timeout=35,
            env=os.environ
            | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
        )
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertNotIn("TypeError:", child.stderr)
        self.assertNotIn("ReferenceError:", child.stderr)
        self.assertNotIn("Cannot assign", child.stderr)


def exercise():
    import tempfile
    from datetime import UTC, datetime, timedelta
    from pathlib import Path
    from unittest.mock import Mock, patch

    from control_center_capture import visual_item
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from marvin.dot.contracts import Preferences
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    _app = QApplication([])

    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(tmp), Mock(), Mock(), "")
        window = panel.window
        try:
            # Keep actual QML slots and signals; replace only the management IPC.
            def reply(op, fields, callback, **kwargs):
                if op == "dot_panel":
                    callback(panel.dot_data)

            panel.request = reply
            panel.display({"modules": [{"name": "dot", "state": "running"}]})
            panel.dot_data = {
                "preferences": Preferences().model_dump(),
                "events": [],
                "history": [],
                "shown": {},
                "requests": [],
                "enabled": True,
            }
            for profile, width in [("marvin", 1180), ("covas", 510)]:
                panel.preference("assistant", profile)
                window.resize(width, 740)
                window.go("modules", "dot", 0)
                QTest.qWait(60)
                page = visual_item(window, "dotMonitoring")
                assert page
                for tab in range(4):
                    page.setProperty("tab", tab)
                    QTest.qWait(25)
                window.go("overview", "", 0)
                window.afterStartup()
                QTest.qWait(60)
                assert window.property("waitingBriefing")
                assert visual_item(window, "dailyBriefing")
                window.go("overview", "", 0)
                assert not window.property("waitingBriefing")
            panel.dot_data["preferences"]["frequency"] = "new"
            window.afterStartup()
            assert window.property("page") == "overview"
            t = datetime.now(UTC)
            panel.dot_data["report"] = {
                "briefing_id": "fresh",
                "generated_at": t.isoformat(),
                "timezone": "UTC",
                "valid_until": (t + timedelta(hours=1)).isoformat(),
                "cards": [
                    {
                        "category": "system",
                        "title": "Measured",
                        "text": "Plain text <b>check</b>",
                        "observed_at": t.isoformat(),
                        "provenance": "test",
                        "severity": "warning",
                    }
                ],
            }
            panel.dot_data["history"] = [{"id": "fresh", "received": t.isoformat()}]
            window.afterStartup()
            QTest.qWait(60)
            assert window.property("page") == "briefing"
            daily = visual_item(window, "dailyBriefing")
            assert daily and not daily.property("stale")
            panel.dot_data["report"]["valid_until"] = (
                t - timedelta(seconds=2)
            ).isoformat()
            panel.dotChanged.emit()
            QTest.qWait(60)
            assert daily.property("stale")
            panel.dot_data["shown"] = {"id": "fresh"}
            window.go("overview", "", 0)
            window.afterStartup()
            assert window.property("page") == "overview"
            # Both calls require a separate local decision. Only pixels carry the code.
            import base64
            import time
            from uuid import uuid4

            from marvin.mcp.window import PanelReply, PanelRequest

            codes = set()
            images = set()
            panel.access.set_grant("dot_image", True)
            for allow in (True, True, False):
                request = PanelRequest(
                    version=1,
                    id=uuid4().hex,
                    deadline=time.monotonic() + 5,
                    grant="dot_image",
                    epoch=panel.access.require("dot_image"),
                    payload=None,
                )
                panel.channel.poll.return_value = True
                panel.channel.recv_bytes.return_value = (
                    request.model_dump_json().encode()
                )
                panel.dispatch_capture()
                QTest.qWait(100)
                code = panel.fixture.property("code")
                assert code not in codes
                codes.add(code)
                visible_png = panel.fixture.property("challengeImage").removeprefix(
                    "data:image/png;base64,"
                )
                panel.resolveCapture(allow)
                reply = PanelReply.model_validate_json(
                    panel.channel.send_bytes.call_args.args[0]
                )
                assert reply.id == request.id
                if allow:
                    assert (
                        reply.png == visible_png
                        and reply.metadata["source"] == "marvin_dot_synthetic_probe"
                    )
                    assert code not in str(reply.metadata) and reply.png not in images
                    assert base64.b64decode(reply.png).startswith(b"\x89PNG")
                    images.add(reply.png)
                else:
                    assert not reply.png and reply.error == "permission_denied"
        finally:
            panel.close()
            QCoreApplication.processEvents()


if __name__ == "__main__":
    exercise()

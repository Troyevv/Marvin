"""Actual Qt window size after disclosure, live result replacement and manual resizing."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class DecisionGeometry(unittest.TestCase):
    def test_fit_and_manual_size_in_logical_pixels(self):
        for scale in ("1", "1.5"):
            with self.subTest(scale=scale), tempfile.TemporaryDirectory() as directory:
                Path(directory, "screen.json").write_text(
                    json.dumps(
                        {
                            "screens": [
                                dict(
                                    name="Test",
                                    x=0,
                                    y=0,
                                    width=2560,
                                    height=2160,
                                    logicalDpi=96,
                                    logicalBaseDpi=96,
                                    dpr=1,
                                )
                            ]
                        }
                    )
                )
                run = subprocess.run(
                    [sys.executable, __file__, directory],
                    cwd=directory,
                    env=os.environ
                    | {
                        "QT_QPA_PLATFORM": "offscreen:configfile=screen.json",
                        "QT_SCALE_FACTOR": scale,
                        "QT_QUICK_BACKEND": "software",
                    },
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


def exercise(directory):
    from unittest.mock import Mock, patch
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from PySide6.QtCore import QObject
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel
    from control_center_capture import visual_item

    app = QApplication([])
    with patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(directory), Mock(), Mock(), "")
    try:
        w = panel.consent
        panel.set_dialog(
            dict(
                kind="result",
                state="succeeded",
                plan=dict(
                    operation_id="abc", steps=[dict(slot="A", before=0, after=1)]
                ),
                steps=["applied"],
            )
        )
        QTest.qWait(240)
        scroll = visual_item(w, "decisionScroll")
        small = w.height()
        assert scroll.property("contentHeight") <= scroll.height() + 1, (
            small,
            scroll.height(),
            scroll.property("contentHeight"),
        )
        details = w.findChild(QObject, "planDetails")
        details.setProperty("expanded", True)
        QTest.qWait(320)
        assert w.height() > small and w.screen().availableGeometry().contains(
            w.frameGeometry()
        ), (small, w.height(), w.frameGeometry())
        details.setProperty("expanded", False)
        QTest.qWait(320)
        assert w.height() == small
        w.resize(w.width() - 24, small - 90)
        QTest.qWait(60)
        manual = w.size()
        details.setProperty("expanded", True)
        QTest.qWait(300)
        assert w.size() == manual and scroll.property("contentHeight") > scroll.height()
        assert visual_item(w, "declineDecision").isVisible()
    finally:
        panel.close()
        app.quit()


if __name__ == "__main__":
    exercise(sys.argv[1])

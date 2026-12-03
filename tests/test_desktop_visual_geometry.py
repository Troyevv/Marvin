"""Exercise the map with two offset monitors that the single-display CI VM lacks."""

import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class DesktopMapTests(unittest.TestCase):
    def test_map_geometry_keyboard_and_disconnection(self):
        run = subprocess.run(
            [sys.executable, __file__],
            env=os.environ
            | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


def check():
    from unittest.mock import Mock, patch
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from control_center_capture import click, visual_item
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(RuntimePanel, "tick", lambda self: None),
    ):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(directory), Mock(), Mock(), "")
        try:
            panel.desktop_inventory_state = "ready"
            panel.desktop_targets = [
                dict(
                    id="portrait",
                    kind="display",
                    label="Левый",
                    dpi=96,
                    primary=False,
                    bounds=dict(x=-1080, y=-480, width=1080, height=1920),
                ),
                dict(
                    id="landscape",
                    kind="display",
                    label="Правый",
                    dpi=144,
                    primary=True,
                    bounds=dict(x=0, y=0, width=2560, height=1440),
                ),
            ]
            panel.display(dict(modules=[dict(name="desktop", state="running")]))
            window = panel.window
            window.show()
            window.go("modules", "desktop", 0)
            for width, height in ((1920, 1080), (768, 680)):
                window.resize(width, height)
                QTest.qWait(240)
                left = visual_item(window, "display-portrait")
                right = visual_item(window, "display-landscape")
                plot = visual_item(window, "desktopMap")
                scale = left.width() / 1080
                expected = [
                    (left.height(), 1920 * scale),
                    (right.height(), 1440 * scale),
                    (right.width(), 2560 * scale),
                    (right.x(), left.x() + left.width()),
                    (right.y(), left.y() + 480 * scale),
                ]
                assert all(math.isclose(a, b, abs_tol=0.01) for a, b in expected), (
                    expected
                )
                assert left.x() >= 0 and right.x() + right.width() <= plot.width()
                assert left.y() >= 0 and left.y() + left.height() <= plot.height()

            click(window, "display-portrait")
            assert panel.desktop_filter == "portrait"
            right.forceActiveFocus()
            QTest.keyClick(window, Qt.Key.Key_Space)
            assert panel.desktop_filter == "landscape"

            panel.desktop_targets.pop()
            panel.desktopChanged.emit()
            QTest.qWait(100)
            assert panel.desktop_filter == "landscape"
            assert visual_item(window, "desktopMap").property("selection") is None
            click(window, "display-portrait")
            assert panel.desktop_filter == "portrait"
        finally:
            panel.close()


if __name__ == "__main__":
    check()

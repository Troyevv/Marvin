"""Real product Loader lifecycle; synthetic IPC is isolated from the native audit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


class NavigationTests(unittest.TestCase):
    def test_navigation_yields_and_discards_obsolete_pages(self):
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, self.id().split(".", 1)[1]],
                           check=True, env=dict(os.environ, QT_QPA_PLATFORM="offscreen",
                                                QT_QUICK_BACKEND="software"))
            return
        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(RuntimePanel, "request"))
        panel = RuntimePanel(Mock(), LocalAccess(), profile, Mock(), Mock(), "a" * 64)
        self.addCleanup(panel.close)
        panel.timer.stop()
        window = panel.window
        window.setProperty("firstExposure", False)
        window.setProperty("booting", False)

        def value(expression):
            query = QQmlExpression(qmlContext(window), window, expression)
            result, undefined = query.evaluate()
            self.assertFalse(query.hasError(), query.error().toString())
            self.assertFalse(undefined, expression)
            return result

        def wait(expression):
            deadline = time.monotonic() + 10
            while not value(expression) and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(value(expression), expression)

        wait("overviewPage.item !== null")
        for theme in ("marvin", "covas"):
            panel.preference("assistant", theme)
            window.go("modules", "system", 0)
            # The input handler must return before constructing the heavy page.
            # This fails on the synchronous baseline, independently of CPU speed.
            self.assertTrue(value("mainLoader.item === null"))
            beats = []
            QTimer.singleShot(0, lambda: beats.append(True))
            wait("mainLoader.item !== null")
            self.assertTrue(beats)
            self.assertTrue(value('mainLoader.item.objectName === "moduleDetail"'))
            self.assertTrue(value("mainLoader.item.system"))

            # A new destination cancels unfinished incubation. No obsolete
            # page may surface later or keep requesting data offscreen.
            window.go("media", "", 0)
            window.go("modules", "dot", 0)
            window.go("settings", "", 5)
            window.go("modules", "steam", 0)
            wait('mainLoader.item !== null && mainLoader.source.toString().endsWith("SteamPage.qml")')
            QTest.qWait(100)
            self.assertEqual(window.property("moduleId"), "steam")
            self.assertTrue(value('mainLoader.source.toString().endsWith("SteamPage.qml")'))
            self.assertTrue(value("mainLoader.item !== null"))
            window.go("overview", "", 0)
            self.assertTrue(value("overviewPage.item === null"))
            wait("overviewPage.item !== null")
            self.assertTrue(value("mainLoader.item === null"))


if __name__ == "__main__":
    unittest.main()

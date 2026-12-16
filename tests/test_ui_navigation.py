"""Real product Loader lifecycle; synthetic IPC is isolated from the native audit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QTimer
from PySide6.QtQml import QQmlExpression, QQmlIncubationController, qmlContext
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import visual_item
from marvin.core.config import Route, Settings
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


class NavigationTests(unittest.TestCase):
    def test_incubating_pages_are_not_published(self):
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
        window.show()

        def value(expression):
            query = QQmlExpression(qmlContext(window), window, expression)
            result, undefined = query.evaluate()
            self.assertFalse(query.hasError(), query.error().toString())
            self.assertFalse(undefined, expression)
            return result

        # Own the incubation budget so partial object construction is observable
        # independently of machine speed. Never force synchronous completion.
        previous = panel.engine.incubationController()
        controller = QQmlIncubationController()
        panel.engine.setIncubationController(controller)
        try:
            if value("overviewPage.status === Loader.Loading"):
                self.assertFalse(value("overviewPage.visible"))
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                for animations in (True, False):
                    panel.preference("animations", animations)
                    window.go("overview", "", 0)
                    QTest.qWait(0)
                    window.go("modules", "system", 0)
                    self.assertTrue(value("mainLoader.asynchronous"))
                    deadline = time.monotonic() + 5
                    partial = False
                    while value("mainLoader.status !== Loader.Ready") and time.monotonic() < deadline:
                        controller.incubateFor(0)
                        if value("mainLoader.status === Loader.Loading && mainLoader.children.length > 0"):
                            partial = True
                            self.assertFalse(value("mainLoader.visible"), (theme, animations))
                        QTest.qWait(0)
                    self.assertTrue(partial, "did not exercise partial incubation")
                    self.assertTrue(value("mainLoader.status === Loader.Ready"))
                    self.assertTrue(value("mainLoader.visible"))
                    self.assertTrue(value('mainLoader.item.objectName === "moduleDetail"'))
                    # Return to the retained Overview without incubating it again.
                    window.go("overview", "", 0)
                    while value("overviewPage.status !== Loader.Ready") and time.monotonic() < deadline:
                        controller.incubateFor(0)
                        QTest.qWait(0)
                    self.assertTrue(value("overviewPage.visible"))
        finally:
            panel.engine.setIncubationController(previous)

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
        # Keep the proxy disclosure visible for the data-readiness assertion.
        panel.snapshot["settings"] = Settings(route=Route(mode="socks5", host="127.0.0.1", port=1)).model_dump()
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
        overview = window.findChild(QObject, "systemOverview")
        self.assertIsNotNone(overview)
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
            self.assertFalse(overview.isVisible())
            self.assertIs(window.findChild(QObject, "systemOverview"), overview)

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
            self.assertTrue(value("overviewPage.item !== null"))
            self.assertIs(window.findChild(QObject, "systemOverview"), overview)
            self.assertTrue(overview.isVisible())
            self.assertTrue(value("mainLoader.item === null"))

            # Visible children alone do not establish Component.onCompleted.
            # Fixture interaction must not race the page's initialization.
            window.go("modules", "edgpt", 0)
            detail = visual_item(window, "moduleDetail")
            self.assertTrue(value("mainLoader.status === Loader.Ready"))
            # An absence assertion on a settled fixture must not spend the
            # positive lookup's five seconds. Existing visible controls must
            # still be detected, without entering an event-wait loop.
            with patch("control_center_capture.QTest.qWait", side_effect=AssertionError("unexpected wait")):
                self.assertIs(visual_item(window, "moduleDetail", timeout=0), detail)
                with self.assertRaisesRegex(AssertionError, "Не найден элемент absent-fixture-control"):
                    visual_item(window, "absent-fixture-control", timeout=0)
            detail.setProperty("tab", 7)
            QTest.qWait(50)
            self.assertEqual(detail.property("tab"), 7)
            window.go("settings", "", 0)
            visual_item(window, "connection-tunnelId")
            self.assertTrue(value("mainLoader.status === Loader.Ready"))
            self.assertTrue(value("mainLoader.item !== null"))
            # A fully incubated page may still await real data. Preserve the
            # product's disabled boundary; do not make visual_item imply enabled.
            route = visual_item(window, "connection-route-socks5")
            self.assertFalse(route.isEnabled())
            request = next(call for call in reversed(panel.request.call_args_list)
                           if call.args[0] == "server_refresh")
            callback = request.args[2]
            QTimer.singleShot(30, lambda: callback({"connected_mode": False, "generation": 0, "page": 0}))
            deadline = time.monotonic() + 2
            while not route.isEnabled() and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(route.isEnabled())
            window.go("overview", "", 0)


if __name__ == "__main__":
    unittest.main()

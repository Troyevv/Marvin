"""Offscreen interaction with the shipped scene, no Windows transport required."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from marvin.ui.preferences import Preferences


class MediaUI(unittest.TestCase):
    def test_settings_upgrade(self):
        prefs = Preferences.model_validate({"version":1,"assistant":"covas","screen":"Second"})
        self.assertEqual(prefs.mediaHotkey, "Ctrl+Alt+M")
        self.assertEqual(Preferences.model_validate_json(prefs.model_dump_json()),prefs)

    def test_routing(self):
        # Other suites may own a QCoreApplication in the shared test runner.
        if __name__ != "__main__":
            subprocess.run([sys.executable, __file__, "MediaUI.test_routing"], check=True,
                           env=dict(os.environ,QT_QPA_PLATFORM="offscreen",QT_QUICK_BACKEND="software"))
            return
        def find(item,name):
            if item.objectName()==name:
                return item
            for child in item.childItems():
                result=find(child,name)
                if result:
                    return result
        app = QApplication.instance() or QApplication([])
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(RuntimePanel,"request") as request:
            panel = RuntimePanel(Mock(),LocalAccess(),profile,Mock(),Mock(),"a"*64)
            try:
                panel.timer.stop()
                w = panel.window
                w.setProperty("firstExposure",False)
                w.setProperty("booting",False)
                w.setWidth(1280)
                for route in ["overview","modules","tasks","history","settings","media"]:
                    button=find(w.contentItem(),"nav-"+route)
                    self.assertIsNotNone(button,route)
                    button.clicked.emit()
                    QTest.qWait(20)
                    self.assertEqual(w.property("page"),route)
                page=w.findChild(QObject,"mediaPage")
                self.assertIsNotNone(page)
                page.choose(1)
                page.setProperty("period",1)
                page.setProperty("offset",25)
                page.go("list","artists","Исполнители",{})
                page.back()
                self.assertEqual(page.property("period"),1)
                self.assertEqual(page.property("offset"),25)
                page.choose(2)
                for profile in ("marvin","covas"):
                    panel.preference("assistant",profile)
                    panel.media.show(False,True)
                    QTest.qWait(40)
                    self.assertTrue(panel.media.toast.flags() & Qt.WindowTransparentForInput)
                    self.assertTrue(panel.media.toast.flags() & Qt.WindowDoesNotAcceptFocus)
                    panel.media.show(True,True)
                    QTest.qWait(50)
                    self.assertTrue(panel.media.player.isVisible())
                    self.assertFalse(panel.media.toast.isVisible())
                    panel.media.restore()
                self.assertFalse(any(c.args and c.args[0]=="media" and c.args[1]["action"] in
                                     {"collect","play","volume","delete"} for c in request.call_args_list))
            finally:
                panel.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()

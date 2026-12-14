"""Delay the actual QML control beyond the old fixed wait, without sleeping in the driver."""
import os
import subprocess
import sys
import unittest


class RelaunchDriver(unittest.TestCase):
    def test_delayed_skip(self):
        subprocess.run([sys.executable, __file__], check=True, timeout=15,
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"))


if __name__ == "__main__":
    from PySide6.QtCore import QUrl
    from PySide6.QtQuick import QQuickView
    from PySide6.QtQml import QQmlComponent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    import profile_relaunch as driver

    app = QApplication([])
    window = QQuickView()
    component = QQmlComponent(window.engine())
    component.setData(b"""
import QtQuick
import QtQuick.Controls
Item {
    width: 320; height: 240
    property int skips: 0
    Button {
        objectName: "sample-boot"
        onClicked: delay.start()
    }
    Timer { id: delay; interval: 400; onTriggered: preview.mode = "boot" }
    Item {
        id: preview; objectName: "profilePreview"; y: 80; width: 240; height: 100
        property string mode: "idle"
        property string shownMode: mode
        Button {
            objectName: "skipStartup"; visible: preview.mode === "boot"
            onClicked: { preview.parent.skips++; preview.mode = "idle" }
        }
    }
}
""", QUrl())
    assert component.isReady(), component.errors()
    root = component.create()
    window.setContent(QUrl(), component, root)
    window.show()
    assert QTest.qWaitForWindowExposed(window)

    def wait(predicate):
        for _ in range(60):
            if predicate():
                return
            QTest.qWait(50)
        raise AssertionError("QML did not reach the requested state")

    driver.skip_demo(window, wait)
    assert root.property("skips") == 1

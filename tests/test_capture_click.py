"""Real Qt input must not be lost when layout processing starts a pending read."""
import os
import subprocess
import sys
import unittest


class CaptureClick(unittest.TestCase):
    def test_pending_read_at_layout_boundary(self):
        subprocess.run(
            [sys.executable, __file__], check=True, timeout=15,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software"),
        )


if __name__ == "__main__":
    from unittest.mock import patch

    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtQml import QQmlComponent
    from PySide6.QtQuick import QQuickView
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import control_center_capture as driver

    app = QApplication([])
    window = QQuickView()
    component = QQmlComponent(window.engine())
    component.setData(b"""
import QtQuick
import QtQuick.Controls
Item {
    width: 320; height: 240
    property bool busy: false
    property int clicks: 0
    Button {
        objectName: "refresh"
        text: "Refresh"
        enabled: !parent.busy
        onClicked: parent.clicks++
    }
}
""", QUrl())
    assert component.isReady(), component.errors()
    root = component.create()
    window.setContent(QUrl(), component, root)
    window.show()
    assert QTest.qWaitForWindowExposed(window)
    original_wait = QTest.qWait
    armed = False

    def drain(milliseconds):
        global armed
        original_wait(milliseconds)
        if milliseconds == 0 and not armed:
            # Model only callback ordering: the real QML control becomes busy
            # at the layout drain, and the read reply is queued for next turn.
            armed = True
            root.setProperty("busy", True)
            QTimer.singleShot(0, lambda: root.setProperty("busy", False))

    with patch.object(driver.QTest, "qWait", side_effect=drain):
        driver.click(window, "refresh")
    assert armed
    assert root.property("clicks") == 1, "input was sent while the real button was disabled"
    assert not root.property("busy")
    window.close()

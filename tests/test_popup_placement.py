"""Choose positions through QML and verify two independent top-level windows."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class PopupPlacementTests(unittest.TestCase):
    def test_anchors_resize_notifications_and_restart(self):
        self.run_stages("pick", "restart", "missing")

    def test_volume_follows_foreground_independently_of_player(self):
        self.run_stages("volume")

    def run_stages(self, *stages):
        screens = [
            dict(name="Display-A", x=0, y=0, width=1440, height=960, logicalDpi=96, logicalBaseDpi=96, dpr=1),
            dict(name="Display-B", x=-1680, y=-180, width=1680, height=1050, logicalDpi=96, logicalBaseDpi=96, dpr=1),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for stage in stages:
                data = screens[:1] if stage == "missing" else screens
                config = Path(tmp) / "screens.json"
                config.write_text(json.dumps({"screens": data}))
                run = subprocess.run([sys.executable, __file__, stage, tmp], cwd=tmp,
                                     capture_output=True, text=True, timeout=40,
                                     env=os.environ | {"QT_QPA_PLATFORM": "offscreen:configfile=screens.json",
                                                       "QT_QUICK_BACKEND": "software", "QT_SCREEN_SCALE_FACTORS": "Display-A=1;Display-B=1.5"})
                self.assertEqual(run.returncode, 0, stage + "\n" + run.stdout + run.stderr)


def exercise(stage, directory):
    from unittest.mock import Mock, patch
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from control_center_capture import click, visual_item
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    with patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(directory), Mock(), Mock(), "")
    answer, notice = panel.overlay, panel.notification

    def check(window, index, screen):
        area, box = screen.availableGeometry(), window.geometry()
        dx = (area.width() - box.width()) // 2
        dy = (area.height() - box.height()) // 2
        gap = panel.prefs.offset
        expected_x = (gap, dx, area.width() - box.width() - gap)[index % 3]
        expected_y = (gap, dy, area.height() - box.height() - gap)[index // 3]
        assert window.isVisible() and window.screen() == screen, (box, window.screen(), screen)
        assert (box.x(), box.y()) == (area.x() + expected_x, area.y() + expected_y), (index, box, area)

    def settle_position():
        card = visual_item(panel.window, "placementThumbnail")
        for _ in range(100):
            QTest.qWait(10)
            if (card.property("column"), card.property("row")) == (
                (panel.prefs.anchor % 3)/2, (panel.prefs.anchor // 3)/2
            ):
                return
        raise AssertionError("Миниатюра не достигла выбранной позиции")

    def compare_preview():
        area = answer.screen().availableGeometry()
        monitor = visual_item(panel.window, "placementMonitor")
        card = visual_item(panel.window, "placementThumbnail")
        sx, sy = monitor.width() / area.width(), monitor.height() / area.height()
        assert abs(sx - sy) < .0001
        expected = ((answer.x()-area.x())*sx, (answer.y()-area.y())*sy,
                    answer.width()*sx, answer.height()*sy)
        actual = (card.x(), card.y(), card.width(), card.height())
        assert all(abs(a-b) <= 1 for a, b in zip(actual, expected)), (actual, expected)

    try:
        screen = app.screens()[-1]
        if stage == "volume":
            # Marvin and the pinned media player are on B. The game is on A.
            primary = app.primaryScreen()
            panel.window.setScreen(screen)
            panel.window.setGeometry(screen.availableGeometry().adjusted(20, 20, -20, -20))
            panel.window.showNormal()
            panel.preference("mediaScreen", "Display-B")
            panel.preference("mediaSystemVolumeOSD", True)
            media = panel.media
            with patch("marvin.ui.media.foreground_screen") as active:
                for level, foreground in enumerate((primary, screen, None), 40):
                    active.return_value = foreground
                    media.output.confirmed.emit(level, False)
                    QTest.qWait(40)
                    expected = foreground or primary
                    area = panel.work_rect(expected)
                    box = media.osd.geometry()
                    assert media.osd.isVisible() and media.osd.screen() == expected, (box, expected)
                    assert area.contains(box) and abs(box.center().x() - area.center().x()) <= 1
                    assert abs(area.bottom() - box.bottom() - 32) <= 1
                    assert media.osd.devicePixelRatio() == expected.devicePixelRatio()
                    assert panel.window.screen() == media.media_screen() == screen
            return
        if stage != "pick":
            assert panel.prefs.anchor == 8 and panel.prefs.screen == "Display-B"
            panel.previewAnswer()
            QTest.qWait(100)
            check(answer, 8, screen)
            panel.window.go("settings", "", 2)
            QTest.qWait(260)
            compare_preview()
            return
        assert panel.prefs.anchor == 0
        panel.window.resize(1250, 920)
        panel.window.go("settings", "", 2)
        panel.preference("screen", "Display-B")
        panel.previewAnswer()
        QTest.qWait(150)
        assert screen.geometry().x() < 0 and screen.devicePixelRatio() != app.primaryScreen().devicePixelRatio(), [(s.name(), s.geometry(), s.devicePixelRatio()) for s in app.screens()]
        from marvin.ui.placement import screen_for_monitor
        assert screen_for_monitor(app.screens(), {"Device": "DISPLAY2", "Monitor": (-1680, -180, 0, 870)}) == screen
        for profile in ("marvin", "covas"):
            panel.preference("assistant", profile)
            for index in range(9):
                click(panel.window, "anchor-" + str(index))
                settle_position()
                check(answer, index, screen)
                compare_preview()
            # Click near the corner of a zone rather than its center.
            target = visual_item(panel.window, "anchor-0")
            local = QPointF(7, 7)
            page = visual_item(panel.window, "pageScroll")
            y = target.mapToItem(page, local).y()
            page.setProperty("contentY", max(0, min(page.property("contentHeight") - page.height(),
                                                   page.property("contentY") + y - page.height()/2)))
            QTest.qWait(40)
            pos = target.mapToScene(local).toPoint()
            card = visual_item(panel.window, "placementThumbnail")
            old_x = card.x()
            # Some offscreen QPA builds do not route a platform cursor move. Deliver
            # a real window-level mouse event, leaving Qt Quick to hit-test the zone.
            for point in (target.mapToScene(QPointF(-2, -2)).toPoint(), pos):
                event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(panel.window.mapToGlobal(point)),
                                    Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
                app.sendEvent(panel.window, event)
            assert target.property("hovered"), (pos, target.mapToItem(page, local), page.height())
            QTest.mouseClick(panel.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
            assert panel.prefs.anchor == 0 and card.x() > 0.5 * old_x
            settle_position()
            compare_preview()
            panel.preference("animations", False)
            panel.preference("anchor", 8)
            QTest.qWait(12)
            compare_preview()
            panel.setNumber("width", 535)
            panel.setNumber("offset", 31)
            panel.preference("heightMode", "fixed")
            panel.setNumber("maxHeightPercent", 67)
            QTest.qWait(20)
            compare_preview()
            panel.preference("heightMode", "auto")
            panel.preference("animations", True)
            panel.previewLongAnswer()
            for _ in range(20):
                QTest.qWait(15)
                check(answer, 8, screen)
                compare_preview()
            click(panel.window, "previewNotification")
            QTest.qWait(100)
            assert notice.isVisible() and not notice.geometry().intersects(answer.geometry())
            panel.closeAnswer("dismissed")
            QTest.qWait(40)
            check(notice, 8, screen)
            for index in range(9):
                panel.preference("anchor", index)
                check(notice, index, screen)
            panel.previewAnswer()

        with patch("marvin.ui.panel.foreground_screen", return_value=screen):
            panel.preference("screen", "@active")
            panel.previewAnswer()
            check(answer, 8, screen)
        with patch("marvin.ui.panel.foreground_screen", return_value=app.primaryScreen()):
            panel.info.emit("Активное приложение")
            QTest.qWait(30)
            check(notice, 8, app.primaryScreen())
            check(answer, 8, screen)

        # The topology callback moves exposed windows before the next delivery.
        panel.preference("screen", "Display-B")
        with patch.object(app, "screens", return_value=[app.primaryScreen()]):
            panel.screen_changed()
            QTest.qWait(20)
            check(answer, 8, app.primaryScreen())
        panel.screen_changed()
        QTest.qWait(20)
        check(answer, 8, screen)
        assert panel.prefs.screen == "Display-B"
    finally:
        panel.close()


if __name__ == "__main__":
    exercise(sys.argv[1], sys.argv[2])

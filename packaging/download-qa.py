"""Production windows on a disposable profile with controlled release and clock inputs."""
import json
import win32gui
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from marvin.updates.history import history_page
from marvin.updates.result import diagnostic
from control_center_capture import visual_item


def capture(output):
    output.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(tmp), Mock(), Mock(), "")
        panel.timer.stop()
        window, notice = panel.window, panel.notification
        window.setMaximumWidth(8192)
        window.setMaximumHeight(8192)
        window.finishStartup()
        actions = []
        results = {}

        def request(name, fields=None, callback=None, **options):
            if name == "update_action":
                actions.append((fields["action"], fields["value"]))

        def click(win, name):
            item = visual_item(win, name)
            point = item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()
            if panel.native_frame and name in ("updateIndicator", "indicatorChanges"):
                import win32con
                import win32gui
                pos = (point * win.devicePixelRatio()).toTuple()
                screen = win32gui.ClientToScreen(int(win.winId()), pos)
                assert panel.native_frame.hit_test(screen) == win32con.HTCLIENT
            QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, point)
            QTest.qWait(240)

        def save(name, win=window):
            QTest.mouseMove(win, QPoint(10, 10))
            QTest.qWait(250)
            assert win.grabWindow().save(str(output / (theme + "-" + name + ".png")))

        panel.request = request
        try:
            for theme, channel, target in (("marvin", "Stable", "v0.1.1"), ("covas", "Preview", "v0.1.0-preview.69")):
                window.resize(1920, 1080)
                panel.preference("assistant", theme)
                window.go("overview", "", 0)
                update = dict(enabled=True, current="v0.1.0-preview.68", channel=channel, target=target,
                              checked="12.12.2026 10:15", phase="available", message="Доступно обновление",
                              offerStory=dict(rows=[dict(title="Добавлена проверка повторного использования файла."),
                                                    dict(title="Статус готовности модулей показан отдельно.")]),
                              total=305450189, received=0, consent="a"*64)
                update["historyPage"] = history_page([dict(version=target, message=row["title"])
                                                      for row in update["offerStory"]["rows"]], "offer")
                panel.snapshot["updates"] = update
                panel.changed.emit()
                QTest.qWait(250)
                window.hide()
                foreground = QWidget()
                foreground.setWindowTitle("QA focus owner")
                foreground.resize(300, 180)
                foreground.move(24, 44)
                foreground.show()
                foreground.activateWindow()
                QTest.qWait(500)
                if win32gui.GetForegroundWindow() != int(foreground.winId()):
                    import win32api
                    import win32con as wc
                    pos = win32gui.ClientToScreen(int(foreground.winId()), (60, 60))
                    if win32gui.WindowFromPoint(pos) == int(foreground.winId()):
                        win32api.SetCursorPos(pos)
                        win32api.mouse_event(wc.MOUSEEVENTF_LEFTDOWN, 0, 0)
                        win32api.mouse_event(wc.MOUSEEVENTF_LEFTUP, 0, 0)
                        QTest.qWait(500)
                before = win32gui.GetForegroundWindow()
                print("Focus before", before, "QA widget", int(foreground.winId()), flush=True)
                assert before and before != int(window.winId())
                panel.preference("dnd", True)
                panel.notify_update(update)
                assert not notice.isVisible()
                panel.preference("dnd", False)
                for _ in range(10):
                    panel.notify_update(update)
                assert not window.isVisible() and notice.isVisible()
                assert notice.flags() & Qt.WindowDoesNotAcceptFocus and not notice.flags() & Qt.WindowTransparentForInput
                assert actions.count(("notified",target)) == 1
                save("notice", notice)
                after = win32gui.GetForegroundWindow()
                print("Focus after", after, "notice", int(notice.winId()), flush=True)
                assert after == before and after != int(notice.winId())
                print("Verified foreground preserved", theme, window.devicePixelRatio(), flush=True)
                if theme == "marvin":
                    click(notice, "updateNoticeLater")
                    assert not window.isVisible() and ("later",target) in actions
                    panel.notify_update(update)
                    assert not notice.isVisible()
                    if panel.tray:
                        assert target in panel.tray_updates.text()
                        panel.tray_updates.trigger()
                    else:
                        panel.openUpdates()
                else:
                    click(notice, "updateNoticeDetails")
                QTest.qWait(300)
                assert window.isVisible() and window.property("page") == "settings" and window.property("settingsTab")==4
                assert not notice.isVisible() and notice.flags() & Qt.WindowTransparentForInput
                foreground.close()
                save("offer")
                for name in ("updateIndicator", "settingsUpdateDot", "openOfferHistory"):
                    visual_item(window, name)
                click(window, "indicatorChanges")
                assert actions[-1] == ("history", "offer|||0|0") and window.property("page") == "releaseHistory"
                click(window, "updateIndicator")
                assert window.property("page") == "settings"
                timings = []
                for page in ("overview", "modules", "tasks", "history", "overview"):
                    window.go(page, "", 0)
                    QTest.qWait(250)
                    start = time.monotonic()
                    click(window, "updateIndicator")
                    assert visual_item(window, "updateCurrent").property("text") == update["current"]
                    assert visual_item(window, "updateTarget").property("text") == target
                    click(window, "openOfferHistory")
                    assert window.property("page") == "releaseHistory"
                    timings.append(round(time.monotonic() - start, 3))
                click(window, "updateIndicator")
                assert not any(action in ("install", "restart") for action, _ in actions)
                actions.clear()
                consent = visual_item(window, "confirmMarvinUpdate")
                consent.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_Tab)
                assert window.activeFocusItem().objectName() == "postponeUpdate", window.activeFocusItem().objectName()
                QTest.keyClick(window, Qt.Key_Backtab)
                assert window.activeFocusItem().objectName() == "confirmMarvinUpdate"
                QTest.keyClick(window, Qt.Key_Space)
                assert actions.pop() == ("install",update["consent"])
                update.update(phase="download", since=time.monotonic() - 3.2, received=127926272,
                              message="Получаем пакет для выбранной версии.")
                panel.changed.emit()
                save("download")
                for phase, msg in (("verify","Сверяем подпись, контрольную сумму и состав."), ("prepare","Готовим локальную копию для возврата к текущей версии.")):
                    update.update(phase=phase, message=msg, since=time.monotonic())
                    panel.changed.emit()
                    save(phase)
                update.update(phase="download", since=time.monotonic()-3, message="Получаем пакет для выбранной версии.")
                panel.changed.emit()
                QTest.qWait(100)
                assert "122,0" in visual_item(window,"downloadBytes").property("text")
                window.go("overview", "", 0)
                QTest.qWait(1200)
                click(window, "nav-settings")
                elapsed = visual_item(window, "updateElapsed").property("seconds")
                actual = time.monotonic() - update["since"]
                assert abs(elapsed - actual) <= 1
                results[theme] = dict(routes_s=timings, elapsed=elapsed, measured_s=round(actual, 3),
                                      tray=bool(panel.tray), native_frame=bool(panel.native_frame),
                                      scale=window.devicePixelRatio(), platform=app.platformName())
                update.update(total=0)
                panel.changed.emit()
                QTest.qWait(100)
                assert "получено" in visual_item(window, "downloadBytes").property("text")
                update.update(total=305450189)
                panel.changed.emit()
                window.resize(470,350)
                save("narrow")
                scroll = visual_item(window, "pageScroll")
                for name, pos in (("windowsUpdateCard", 10), ("downloadBytes", 80), ("openOfferHistory", 88)):
                    item = visual_item(window, name)
                    dy = item.mapToItem(scroll, QPointF(0,0)).y() - pos
                    scroll.setProperty("contentY", scroll.property("contentY") + dy)
                    QTest.qWait(120)
                    save("narrow-" + name)
                scroll.setProperty("contentY",0)
                window.resize(1440,900)
                QTest.qWait(160)
                cancel = visual_item(window, "cancelMarvinUpdate")
                cancel.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_Space)
                assert actions.pop() == ("cancel","")
                update.update(phase="error", failedPhase="download", message="Загрузка прервана. Проверьте соединение.",
                    diagnostic=diagnostic(dict(phase="download", previous=update["current"], target=target, channel=channel,
                                               outcome="error", time=time.time()), "Проверьте соединение и повторите загрузку."))
                panel.changed.emit()
                save("error")
                assert visual_item(window,"confirmMarvinUpdate").property("text") == "Повторить загрузку"
                visual_item(window, "copyUpdateDiagnostic").click()
                QTest.qWait(100)
                assert app.clipboard().text() == update["diagnostic"]
                field = visual_item(window, "updateDiagnosticText")
                field.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
                assert field.property("selectedText") == update["diagnostic"]
                update.update(phase="ready", message="Пакет проверен и готов к установке.", readyPrompt=True, diagnostic="")
                window.requestActivate()
                panel.changed.emit()
                QTest.qWait(300)
                save("ready")
                visual_item(window,"deferUpdateRestart").click()
                assert actions.pop()[0]=="later" and not actions
                update.update(readyPrompt=False, phase="current", current=target, target="", consent="")
                panel.changed.emit()
                QTest.qWait(200)
                save("current")
                assert not window.property("updateTarget") and window.property("updateCaptionWidth")==0
            (output / "measurements.json").write_text(json.dumps(results, indent=2))
        finally:
            panel.close()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))

"""Production panel, disposable Core status fixtures. No installation or network."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel
from marvin.updates.result import present
from control_center_capture import visual_item


def capture(output):
    output.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), Path(tmp), Mock(), Mock(), "")
        panel.timer.stop()
        window = panel.window
        op = dict(previous="v1.0.0", target="v1.1.0", channel="Stable", time=1780151100,
                  phase="commit", outcome="installed", running=["system", "dot", "edgpt"])
        calls = []
        def request(name, fields=None, callback=None, **kwargs):
            if name == "update_action" and fields["action"] == "news_seen":
                panel.snapshot["updates"]["whatsNew"]["pending"] = False
                panel.changed.emit()
            else:
                if name != "dot_panel":
                    calls.append(name)
        panel.request = request

        def show(theme, mode, width=1920, height=1080):
            window.resize(width, height)
            op.update(phase="probe" if mode == "rollback" else "commit",
                      outcome="restored" if mode == "rollback" else "installed")
            current = op["previous"] if mode == "rollback" else op["target"]
            partial = mode in ("partial", "narrow")
            modules = [dict(name="edgpt", state="degraded" if partial else "running"),
                       dict(name="system", state="running"), dict(name="dot", state="running"),
                       dict(name="codex", state="stopped")]
            tunnel = dict(configured=True, phase="connecting" if mode == "waiting" else "connected")
            result = present(op, current, True, True, True, ["core", "dot"], modules, tunnel,
                             [dict(state="expired" if partial else "registered", subscribed=True), dict(state="idle"), dict(state="idle")])
            rows = [] if mode == "rollback" else [dict(title=t, component="core", module="Ядро", category="fixed", version=current, detail="")
                                                    for t in ("Видно, какие функции уже работают", "Диагностику обновления можно скопировать")]
            panel.snapshot["updates"] = dict(enabled=True, current=current, phase="idle", channel="Stable", result=result,
                whatsNew=dict(id=theme+mode, version=current, previous=op["previous"], pending=True, rows=rows))
            window.requestActivate()
            panel.changed.emit()
            QTest.qWait(450)
            assert window.grabWindow().save(str(output / f"{theme}-{mode}.png"))
            assert not panel.snapshot["updates"]["whatsNew"]["pending"]
            if mode == "partial":
                retry = visual_item(window, "refreshUpdateResult")
                retry.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_Space)
                assert calls.pop() == "status" and not calls
                copy = visual_item(window, "copyUpdateDiagnostic")
                copy.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_Space)
                QTest.qWait(350)
                window.requestActivate()
                QTest.qWait(100)
                assert app.clipboard().text() == result["diagnostic"]
                text = visual_item(window, "updateDiagnosticText")
                text.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
                assert text.property("selectedText").replace("\u2029", "\n") == result["diagnostic"]
                scroll = visual_item(window, "updateResult")
                view = scroll.property("contentItem")
                view.setProperty("contentY", view.property("contentHeight") - view.height())
                QTest.qWait(160)
                assert window.grabWindow().save(str(output / f"{theme}-diagnostic.png"))
                assert visual_item(window, "resultOpen-edgpt").property("text") == "Открыть · EDGPT"
                assert visual_item(window, "resultOpen-dot").property("text") == "Открыть Dot"
                visual_item(window, "resultOpen-dot").click()
                QTest.qWait(180)
                assert window.property("page") == "modules" and window.property("moduleId") == "dot"
                window.go("settings", "", 4)
                QTest.qWait(160)
                visual_item(window, "openUpdateResult").click()
                QTest.qWait(150)
                visual_item(window, "resultNews").click()
                QTest.qWait(150)
                visual_item(window, "backToUpdateResult").click()
                QTest.qWait(150)
                visual_item(window, "updateResult")
            visual_item(window, "continueAfterUpdate").click()
            QTest.qWait(100)

        try:
            window.setMaximumWidth(8192)
            window.setMaximumHeight(8192)
            window.finishStartup()
            window.go("settings", "", 4)
            for theme in ("marvin", "covas"):
                panel.preference("assistant", theme)
                for mode in ("partial", "waiting", "ready", "rollback"):
                    show(theme, mode)
                show(theme, "narrow", 470, 350)
        finally:
            panel.close()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))

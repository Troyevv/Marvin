"""Use the production windows with a disposable profile. Never start a candidate."""
from pathlib import Path
import os
import psutil
import sys
import subprocess
import time
import tempfile
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, QUrl, Qt
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.mcp.access import LocalAccess
from marvin.pr_testing import artifacts, session, window
from marvin.ui.panel import RuntimePanel
from marvin.updates import transaction as tx
from control_center_capture import visual_item
from test_pr_preparation import Preflight


def press(view, name):
    item = visual_item(view, name)
    assert item.isVisible() and item.isEnabled(), name
    item.forceActiveFocus()
    QTest.keyClick(view, Qt.Key_Space)
    QTest.qWait(120)


def capture(output):
    output.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    fixture = Preflight()
    fixture.setUp()
    fixture.declare(6)
    build = fixture.build
    with tempfile.TemporaryDirectory() as tmp, patch.object(RuntimePanel, "tick", lambda self: None):
        profile = Path(tmp)
        tx.write(profile / session.MARKER, dict(pr=17, version="acceptance.123"))
        control = RuntimePanel(Mock(), LocalAccess(), profile, Mock(), Mock(), "")
        control.timer.stop()
        control.window.firstOpen()
        control.window.finishStartup()
        control.window.resize(1000,700)
        try:
            for theme in ("marvin","covas"):
                control.preference("assistant", theme)
                from marvin.ui.language import install
                engine = QQmlApplicationEngine()
                install("ru", engine)
                panel = window.Acceptance("secret-token",theme,fixture.root)
                engine.rootContext().setContextProperty("panel",panel)
                engine.load(QUrl.fromLocalFile(str(Path(window.__file__).resolve().parents[1]/"ui/qml/PrTesting.qml")))
                view = engine.rootObjects()[0]
                view.resize(740,570)
                def save(name):
                    QTest.qWait(160)
                    assert view.grabWindow().save(str(output/f"{theme}-{name}.png"))
                def copy(name):
                    press(view,"copyUpdateDiagnostic")
                    assert app.clipboard().text() == panel.diagnostic
                    assert all(s not in panel.diagnostic for s in ("Private","secret-token",str(profile),str(fixture.root)))
                    text = visual_item(view,"updateDiagnosticText")
                    text.forceActiveFocus()
                    QTest.keyClick(view, Qt.Key_A, Qt.ControlModifier)
                    assert text.property("selectedText").replace("\u2029","\n") == panel.diagnostic
                    save(name)
                row = dict(pr=197,title="Сеанс выполнения команд Windows",ready=True,canLaunch=True,
                           head=build.head,merge=build.merge,build=build.model_dump(),reason="CI пройден · ZIP готов")
                panel.set_rows([row])
                panel.build = build
                panel.transfer = artifacts.Transfer(100000000,panel.progress.emit)
                panel.loading = True
                panel.display("Скачивание Portable ZIP из GitHub Actions")
                panel.download(65000000,100000000)
                save("download")
                press(view,"cancelPr")
                assert panel.transfer.cancelled.is_set()
                panel.failure(artifacts.Cancelled())
                panel.display("Проверка изоляции и совместимости хранилищ")
                try:
                    session.check_profile(build,fixture.bundle)
                except session.StorageError as exc:
                    panel.failure(exc)
                assert "EDGPT" in panel.diagnostic
                save("incompatible")
                copy("launch-diagnostic")
                panel.details = ""
                panel.transfer = artifacts.Transfer(100, panel.progress.emit)
                next_build = build.model_copy(update={"name":build.name.replace("677","678")})
                panel.set_rows([dict(row,build=next_build.model_dump())])
                panel.build = next_build
                panel.offer((next_build, fixture.root/"prepared",False,False,""))
                save("confirmation")
                press(view,"cancelPr")
                assert not panel.ready
                panel.running = True
                panel.build = build.model_copy(update={"pr":17, "name":build.name.replace("677","123")})
                panel.display("Тестовый режим · PR #17 · acceptance.123")
                save("active")
                view.close()
                QTest.qWait(140)
                assert panel.active and panel.incoming.empty() and not session.RETURN.exists()
                control.window.show()
                control.window.requestActivate()
                QTest.qWait(350)
                assert visual_item(control.window,"reopenPrTesting").isVisible()
                assert control.window.grabWindow().save(str(output/f"{theme}-entry.png"))
                # The build label and the emergency stop must coexist even at minimum size.
                control.command_session = dict(id="1"*32, code="073125", seconds=525)
                control.commandSessionChanged.emit()
                for width, height in ((470, 350), (1000, 700)):
                    control.window.resize(width, height)
                    QTest.qWait(160)
                    reopen = visual_item(control.window, "reopenPrTesting")
                    stop = visual_item(control.window, "stopCommandSession")
                    history = visual_item(control.window, "commandSessionHistory")
                    assert reopen.mapToScene(QPointF(0, reopen.height())).y() <= stop.mapToScene(QPointF()).y()
                    for button in (reopen, history, stop):
                        pos = button.mapToScene(QPointF())
                        assert button.isEnabled() and 0 <= pos.x() <= control.window.width() - button.width()
                        assert 0 <= pos.y() <= control.window.height() - button.height()
                    assert control.window.grabWindow().save(str(output/f"{theme}-session-{width}.png"))
                with patch.object(control, "request") as send:
                    press(control.window, "stopCommandSession")
                    send.assert_any_call("command_session_stop", {"id": "1"*32}, key="command-stop", trusted=True)
                assert panel.incoming.empty() and not session.RETURN.exists()
                control.command_session = {}
                control.commandSessionChanged.emit()
                QTest.qWait(120)
                if os.name == "nt":
                    with patch.object(session,"ROOT",fixture.root), patch.object(session,"INSTALLED_PYTHON",Path(psutil.Process().exe()).parent), \
                            tx.exclusive(fixture.root/"session.lock"):
                        press(control.window,"reopenPrTesting")
                        QTest.qWait(250)
                        assert view.isVisible() and view.visibility() != view.Visibility.Minimized
                        # In a real session the button and supervisor have different PIDs.
                        view.close()
                        QTest.qWait(150)
                        assert view.visibility() == view.Visibility.Minimized
                        command = ("from marvin.pr_testing import session; from pathlib import Path; import sys; "
                                   "session.ROOT = Path(sys.argv[1]); session.INSTALLED_PYTHON = Path(sys.argv[2]); "
                                   "sys.exit(0 if session.reopen() else 1)")
                        with subprocess.Popen([sys.executable, "-c", command, str(fixture.root),
                                               str(session.INSTALLED_PYTHON)]) as proc:
                            deadline = time.monotonic() + 30
                            while proc.poll() is None and time.monotonic() < deadline:
                                QTest.qWait(100)
                            if proc.poll() is None:
                                proc.kill()
                            assert proc.wait() == 0
                        QTest.qWait(250)
                        assert view.isVisible() and view.visibility() != view.Visibility.Minimized
                        print("PR_REOPEN", theme, "button and separate process OK", flush=True)
                else:
                    view.showNormal()
                control.window.hide()
                view.requestActivate()
                QTest.qWait(200)
                press(view,"returnProduct")
                assert panel.incoming.empty() and not session.RETURN.exists()
                save("return")
                press(view,"returnProduct")
                assert session.RETURN.exists() and panel.incoming.get_nowait() is None
                session.RETURN.unlink()
                panel.finish(("Тестовая сборка не подтвердила работу.",True,True))
                copy("launch-failed")
                panel.display("Возврат к рабочей версии")
                panel.finish(("Откройте штатный ярлык Marvin.",False,True))
                save("pr-return-error")
                copy("return-diagnostic")
                view.close()
                engine.deleteLater()
                QTest.qWait(120)
        finally:
            control.close()
            fixture.doCleanups()


if __name__ == "__main__":
    capture(Path(sys.argv[1]))

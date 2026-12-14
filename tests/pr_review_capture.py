"""Exercise the actual QML with an isolated review archive and controlled PR metadata."""
import sys
import time
import tempfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from control_center_capture import visual_item
from marvin.pr_testing import artifacts, session, window
from marvin.pr_testing.reviews import Archive


def capture(output):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    output.mkdir(parents=True, exist_ok=True)
    for theme in ("marvin", "covas"):
        with tempfile.TemporaryDirectory() as temp, patch.object(session, "ROOT", Path(temp)):
            build = artifacts.Build(pr=161, head="c"*40, revision="a"*40, merge="a"*40,
                                    title="Повторное использование файлового анализа", size=22, run=14,
                                    checksum="sha256:"+"1"*64, artifact=29, date="2026-12-01",
                                    name="Marvin-v0.1.0-acceptance.562-Windows-x64-attempt-1")
            checks = ["Повторный запрос к дочерней папке использует пригодный результат.",
                      "После отзыва разрешения результат недоступен."]
            row = dict(pr=161, title=build.title, head=build.head, currentMerge=build.merge, merge=build.merge,
                       build=build.model_dump(), checklist=checks, freshness="current", reason="ZIP готов",
                       ready=True, canLaunch=True)
            panel = window.Acceptance("local", theme, session.ROOT)
            from marvin.ui.language import install
            engine = QQmlApplicationEngine()
            install("ru", engine)
            engine.rootContext().setContextProperty("panel", panel)
            engine.load(QUrl.fromLocalFile(str(Path(window.__file__).resolve().parents[1]/"ui/qml/PrTesting.qml")))
            view = engine.rootObjects()[0]
            view.resize(980, 1040)
            def find(name):
                return visual_item(view, name)
            def saved_changes():
                until = time.monotonic() + 5
                while panel.review.pendingSave and time.monotonic() < until:
                    QTest.qWait(20)
                    time.sleep(.01)
                assert not panel.review.pendingSave, panel.review.notice
            def key(name, k=Qt.Key_Space):
                control = find(name)
                assert control.isEnabled(), name
                control.forceActiveFocus(Qt.TabFocusReason)
                QTest.qWait(70)
                QTest.keyClick(view, k)
                QTest.qWait(100)
            def save(name):
                QTest.qWait(140)
                assert view.grabWindow().save(str(output/f"{theme}-{name}.png"))
            def paste(name, text):
                find(name).forceActiveFocus()
                app.clipboard().setText(text)
                QTest.keyClick(view, Qt.Key_V, Qt.ControlModifier)
                QTest.qWait(100)
            def active(plan):
                panel.running = True
                panel.build, panel.payload, panel.plan = build, "2"*64, plan
                panel.display("Тестовый режим · PR #161 · acceptance.562")
                QTest.qWait(280)
            try:
                panel.set_rows(([row], {}))
                active(checks)
                assert not find("reviewAccept").isEnabled() and not find("reviewReject").isEnabled()
                key("checkMark0", Qt.Key_Down)
                QTest.keyClick(view, Qt.Key_Tab)
                assert find("checkNote0").hasActiveFocus()
                paste("checkNote0", "Повторный обход не потребовался.")
                key("checkMark1", Qt.Key_Down)
                key("checkMark1", Qt.Key_Down)
                paste("checkNote1", "Результат остался виден после отзыва.")
                paste("reviewNotes", "Воспроизведено на копии профиля.")
                view.close()
                saved_changes()
                assert panel.active and panel.incoming.empty()
                saved = Archive(session.ROOT).load()[161].attempts[0]
                assert [i.mark for i in saved.items] == [1,2] and saved.items[0].note and saved.notes, saved
                view.showNormal()
                view.requestActivate()
                QTest.qWait(180)
                save("check")
                view.resize(540,450)
                QTest.qWait(220)
                key("checkNote1", Qt.Key_Home)
                save("minimum")
                for name in ("checkNote1",):
                    obj, scroll = find(name), find("prScroll")
                    assert obj.mapToScene(obj.boundingRect().topLeft()).y() >= scroll.mapToScene(scroll.boundingRect().topLeft()).y()
                    assert obj.mapToScene(obj.boundingRect().bottomLeft()).y() <= scroll.mapToScene(scroll.boundingRect().bottomLeft()).y()
                view.resize(980,1040)
                QTest.qWait(140)
                key("reviewReject")
                assert panel.active and panel.incoming.empty() and panel.review.current.outcome
                key("reviewReport")
                key("copyReview")
                assert app.clipboard().text().replace("\r\n","\n") == panel.review.latestReport()
                save("report")
                key("closeReviewReport")
                panel.set_rows(([dict(row,checklist=[checks[0],"Проверить отказ доступа после перезапуска.",
                                                     "Проверить поиск после повторной выдачи разрешения."])], None))
                saved_changes()
                assert panel.review.current.changed and not panel.review.current.outcome
                assert [i.mark for i in panel.review.current.items] == [1,0,0], panel.review.current.items
                save("changed")
                panel.set_rows(([dict(row,head="d"*40,build=None,ready=False,canLaunch=False)],None))
                saved_changes()
                assert "Новая ревизия" in find("reviewWarning").property("text")
                save("stale")
                key("historyToggle")
                key("historyDelete")
                key("historyCancel", Qt.Key_Home)
                save("delete")
                key("historyCancel")
                assert len(panel.review.books[161].attempts)==2
                key("historyDelete")
                key("historyConfirm")
                assert len(panel.review.books[161].attempts)==1
                panel.review.stop()
                panel.set_rows(([],None))
                panel.payload = "3"*64
                panel.review.activate(build.model_copy(update={"checksum":"sha256:"+"4"*64}),panel.payload,None,"unknown")
                key("checkMark0", Qt.Key_Down)
                assert not find("reviewAccept").isEnabled()
                paste("reviewNotes","Ручная проверка запуска и повторного входа.")
                assert find("reviewAccept").isEnabled()
                save("manual")
                key("reviewAccept")
                assert panel.active and panel.incoming.empty()
                key("returnProduct")
                assert panel.active and panel.incoming.empty()
                save("return")
                print(theme, view.devicePixelRatio(), "keyboard, clipboard, save, decisions and history passed", flush=True)
            finally:
                panel.running = False
                panel.review.close()
                view.close()
                engine.deleteLater()
                QTest.qWait(140)


if __name__ == "__main__":
    capture(Path(sys.argv[1]))

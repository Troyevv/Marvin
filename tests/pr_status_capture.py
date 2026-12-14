"""Run production PR window against controlled action metadata. No sessions are started."""
from pathlib import Path
import sys
from unittest.mock import patch
from PySide6.QtCore import QUrl, Qt
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from marvin.pr_testing import artifacts, window
from control_center_capture import visual_item
from test_pr_testing import CatalogSources


def capture(root):
    root.mkdir(exist_ok=True, parents=True)
    app = QApplication([])
    fixture = CatalogSources()
    fixture.setUp()
    try:
        fixture.add(1)[0]["body"] = (
            "## Пользовательская приёмка\n"
            "- [ ] Сверить модель процессора и объём памяти.\n"
            "- [x] Проверить обновление показаний после паузы."
        )
        fixture.add(2, "queued", None, None, False)
        fixture.add(3, "in_progress", None)
        fixture.add(4, conclusion="failure", package="failure", archive=False)
        fixture.add(5, package="skipped", archive=False)
        fixture.add(6, conclusion="failure")
        fixture.add(7)
        fixture.assets[7][0]["expired"] = True
        fixture.add(8)[0]["merge_commit_sha"]="a"*40
        for pr in fixture.prs:
            pr["title"]="Конфигурация оборудования в центре управления"
        rows=artifacts.catalog(fixture.root)
        fixture.cache(rows[0]["build"])
        fixture.api.side_effect=ConnectionError("offline")
        rows.extend(artifacts.catalog(fixture.root))
        for theme in ("marvin", "covas"):
            panel = window.Acceptance("local",theme,fixture.root)
            from marvin.ui.language import install
            engine = QQmlApplicationEngine()
            install("ru", engine)
            engine.rootContext().setContextProperty("panel",panel)
            engine.load(QUrl.fromLocalFile(str(Path(window.__file__).resolve().parents[1]/"ui/qml/PrTesting.qml")))
            view=engine.rootObjects()[0]
            panel.set_rows(rows)
            QTest.qWait(240)
            choice=visual_item(view,"prChoice")
            launch=visual_item(view,"confirmPr")
            preview=visual_item(view,"prChecklistPreview")
            with patch.object(panel,"background") as background:
                for i,scenario in enumerate(["ready","queued","early","failed","missing","failed-ci","expired","stale","offline"]):
                    choice.setProperty("currentIndex",i)
                    QTest.qWait(160)
                    if scenario == "ready":
                        assert preview.property("text") == "•  " + "\n•  ".join(rows[0]["checklist"])
                    elif scenario == "offline":
                        assert "нет сохранённого чек-листа" in preview.property("text")
                    else:
                        assert "нет пунктов" in preview.property("text")
                    assert launch.isEnabled() == (scenario in ["ready","offline"]), scenario
                    if not launch.isEnabled():
                        panel.accept(i)
                    else:
                        # The first explicit action starts preparation only.
                        launch.forceActiveFocus()
                        QTest.keyClick(view,Qt.Key_Space)
                        QTest.qWait(80)
                        background.assert_called_once()
                        assert panel.canCancel and not panel.active and panel.incoming.empty()
                        panel.cancel()
                        panel.failure(artifacts.Cancelled())
                        panel.display("Выберите сборку")
                        background.reset_mock()
                    assert not background.called
                    QTest.qWait(160)
                    assert view.grabWindow().save(str(root/(theme+"-"+scenario+".png")))
                view.resize(540,450)
                QTest.qWait(200)
                assert launch.mapToScene(launch.boundingRect().bottomLeft()).y() <= view.height()
                assert view.grabWindow().save(str(root/(theme+"-minimum.png")))
            view.close()
            engine.deleteLater()
            QTest.qWait(150)
    finally:
        fixture.doCleanups()


if __name__=="__main__":
    capture(Path(sys.argv[1]))

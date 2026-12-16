"""Render production Command against a temporary Store and synthetic Live Journal."""
import argparse
import tempfile
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Slot, qInstallMessageHandler
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from covas_visual import FlightFixture, click, item
from marvin.core.ipc import EngineeringRequest
from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.engineering import command
from marvin.edgpt.engineering.budget import catalog
from marvin.edgpt.engineering.contracts import Create
from marvin.edgpt.engineering.plans import EngineeringPlans
from marvin.edgpt.game import GameData
from marvin.edgpt.projections import advance
from test_edgpt_engineering import scenario, targets
from test_game_projections import journal


class Panel(FlightFixture):
    engineeringResult = Signal(str, "QVariantMap")

    @Slot(str, "QVariantMap", result=str)
    def engineeringRequest(self, action, fields):
        request = EngineeringRequest(op="edgpt_engineering", panel_token="0"*64, action=action, **fields)
        result = command.run(self.plans, request, lambda: None)
        token = uuid4().hex
        QTimer.singleShot(0, lambda: self.engineeringResult.emit(token, result))
        return token


def capture(profile, output):
    app = QApplication.instance() or QApplication([])
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary)
        store = Store(path, "edgpt")
        try:
            (path/"Journal.fixture.log").write_text(journal(scenario()),encoding="utf-8")
            collector = Collector(store,path)
            while collector.tick(0):
                pass
            while store.run(advance):
                pass
            panel = Panel(profile)
            panel.plans = EngineeringPlans(GameData(store))
            cmd = Create(op="create", title="Перехватчик", ship_id="42", catalog_version=catalog()["version"],
                         targets=targets(panel.plans), activate=True)
            panel.plans.change("fixture",cmd,lambda:None,lambda _:None)
            panel.ui["section"]="ship"
            engine = QQmlApplicationEngine()
            engine.rootContext().setContextProperty("panel",panel)
            source = Path(__file__).resolve().parents[1]/"src/marvin/ui/qml/FlightCommand.qml"
            component = QQmlComponent(engine,QUrl.fromLocalFile(str(source)))
            window = component.create()
            assert window is not None, component.errors()
            QObject.setParent(window,engine)
            panel.windows={"FlightCommand":window}
            messages=[]
            old = qInstallMessageHandler(lambda level, context, message: messages.append(message))
            try:
                window.setProperty("availableWidth",1140)
                window.setProperty("availableHeight",820)
                window.show()
                QTest.qWait(250)
                click(window,"openEngineering")
                QTest.qWait(150)
                click(window,"engineeringPlan_0")
                QTest.qWait(200)
                page=item(window,"flightEngineering")
                assert not page.property("error"), page.property("error")
                detail=page.property("detail")
                assert detail["needed"]==69 and detail["deficit"]==4,detail
                for tab,height in (("План",820),("Материалы",600),("Инженеры",600)):
                    page.setProperty("tab",tab)
                    window.setProperty("availableHeight",height)
                    if tab=="Инженеры":
                        page.pickSlot(0)
                    QTest.qWait(180)
                    image=window.grabWindow()
                    assert not image.isNull()
                    assert image.save(str(output/f"{profile}-engineering-{tab}.png"))
                page.setProperty("tab","План")
                window.setProperty("availableWidth",914)
                window.setProperty("availableHeight",600)
                QTest.qWait(180)
                assert window.grabWindow().save(str(output/f"{profile}-engineering-914x600.png"))
                assert not [m for m in messages if "ReferenceError" in m or "TypeError" in m or "Binding loop" in m],messages
            finally:
                qInstallMessageHandler(old)
                window.hide()
                del component,window,engine
                app.processEvents()
        finally:
            store.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("profile",choices=["marvin","covas"])
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    capture(args.profile,args.output)

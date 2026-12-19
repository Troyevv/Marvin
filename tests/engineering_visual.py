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
from test_edgpt_engineering import MODULES, fsd_craft, scenario, targets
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


def verify_shared_balance(window, page, plans, collector, store, path):
    def observe(events, start):
        with (path / "Journal.fixture.log").open("a", encoding="utf-8") as file:
            file.write(journal(events, start))
        while collector.tick(0):
            pass
        while store.run(advance):
            pass

    observe([("Loadout", dict(Ship="python_nx", ShipID=43, Modules=MODULES)),
             ("Loadout", dict(Ship="python_nx", ShipID=42, Modules=MODULES)),
             ("StoredShips", dict(ShipsHere=[dict(ShipID=43, ShipType="python_nx")], ShipsRemote=[]))], 30)
    opts = plans.options("43", "FrameShiftDrive")
    target = dict(slot_id=opts["slot_id"], expected_module_symbol=opts["module_symbol"],
                  snapshot_id=opts["snapshot_id"], blueprint_id="FSD_LongRange", grade=5,
                  experimental_effect_id="special_fsd_heavy")
    other = plans.change("second", Create(op="create", title="Второй корабль", ship_id="43",
                         catalog_version=opts["catalog_version"], targets=[target], activate=True), lambda: None, lambda _: None)
    page.overview()
    QTest.qWait(180)
    page.setProperty("tab", "Обзор")
    QTest.qWait(80)
    index = next(i for i, p in enumerate(plans.listing()["plans"]) if p["plan_id"] == other["plan_id"])
    click(window, f"engineeringPlan_{index}")

    def check(expected):
        QTest.qWait(180)
        page.setProperty("tab", "Материалы")
        QTest.qWait(80)
        actual = [item(window, "engineeringBalance_chemicalmanipulators_" + key).property("text")
                  for key in ("needed", "stock", "other_reserve", "available", "deficit")]
        assert actual == expected, actual

    check(["5", "21", "5", "16", "0"])
    observe([fsd_craft(5, q) for q in (.2, .4, .6, .8, 1.0)], 40)
    page.overview()
    check(["5", "16", "0", "16", "0"])


def verify_fleet(window, page, collector, store, path, output, profile):
    events = [("Loadout", dict(ShipID=15, Ship="Python_NX", ShipName="  ", Modules=[])),
              ("StoredShips", dict(ShipsHere=[dict(ShipID=6, ShipType="Krait_MkII", Name=" "),
                                              dict(ShipID=9), dict(ShipID=42)], ShipsRemote=[]))]
    with (path / "Journal.fixture.log").open("a", encoding="utf-8") as file:
        file.write(journal(events, 70))
    while collector.tick(0):
        pass
    while store.run(advance):
        pass
    page.setProperty("tab", "Обзор")
    page.overview()
    QTest.qWait(180)
    choice = item(window, "engineeringShipChoice")
    expected = ["Python Mk II · 15", "Python Mk II · 42 · Астра", "Krait Mk II · 6", "Неизвестный корабль · 9"]
    assert [choice.textAt(i) for i in range(choice.property("count"))] == expected
    # The previously selected plan still identifies the former hull. It is
    # not an option in the current fleet and can no longer supply slots.
    assert choice.property("currentIndex") == -1
    assert choice.property("displayText") == "Python Mk II · 43"
    assert not page.property("ship").get("slots")
    click(window, "engineeringShipChoice")
    click(window, "engineeringShipChoice-option-0")
    QTest.qWait(120)
    assert choice.property("displayText") == expected[0]
    click(window, "engineeringShipChoice")
    QTest.qWait(150)
    assert window.grabWindow().save(str(output/f"{profile}-engineering-fleet.png"))
    click(window, "engineeringShipChoice-option-3")
    assert choice.property("displayText") == expected[3]
    assert page.property("ship")["model"] == "Неизвестный корабль"


def verify_partial(window, page, plans, collector, store, path, output, profile):
    def observe(events, start):
        with (path / "Journal.fixture.log").open("a", encoding="utf-8") as file:
            file.write(journal(events, start))
        while collector.tick(0):
            pass
        while store.run(advance):
            pass
        page.overview()
        QTest.qWait(180)
        assert not page.property("error"), page.property("error")

    # The second ship remains selected. Its full grade has no effect evidence.
    observed = dict(MODULES[1], Engineering=dict(BlueprintName="FSD_LongRange", Level=5, Quality=1))
    observe([("EngineerProgress", dict(Engineers=[]))], 60)
    status = item(window, "engineeringMaterialStatus")
    assert "Доступ" in status.property("text"), status.property("text")
    assert page.property("detail")["needed"] > 0
    assert window.grabWindow().save(str(output/f"{profile}-engineering-partial.png"))
    observe([("Loadout", dict(Ship="python_nx", ShipID=43, Modules=[observed]))], 61)
    assert page.property("detail")["needed"] is None
    assert "Эффект" in status.property("text")
    assert window.grabWindow().save(str(output/f"{profile}-engineering-unknown.png"))
    observed["Engineering"]["ExperimentalEffect"] = "special_fsd_heavy"
    observe([("Loadout", dict(Ship="python_nx", ShipID=43, Modules=[observed]))], 62)
    assert page.property("detail")["plan"]["status"] == "completed"
    assert "подтверждено" in status.property("text")
    assert window.grabWindow().save(str(output/f"{profile}-engineering-complete.png"))


def capture(profile, output, reference=None):
    app = QApplication.instance() or QApplication([])
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary)
        store = Store(path, "edgpt")
        try:
            events = scenario()
            for action, fields in events:
                if action == "EngineerProgress":
                    fields["Engineers"] = [*fields["Engineers"],
                        dict(Engineer="Elvira Martuuk", Progress="Unlocked", Rank=2),
                        dict(Engineer="Chloe Sedesi", Progress="Invited")]
            (path/"Journal.fixture.log").write_text(journal(events), encoding="utf-8")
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
            if reference:
                source = reference / "FlightCommand.qml"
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
                assert window.grabWindow().save(str(output/f"{profile}-engineering-Обзор.png"))
                click(window,"engineeringPlan_0")
                QTest.qWait(200)
                page=item(window,"flightEngineering")
                assert not page.property("error"), page.property("error")
                detail=page.property("detail")
                assert detail["needed"]==69 and detail["deficit"]==4,detail
                for tab,height in (("План",820),("Материалы",820),("Инженеры",820)):
                    page.setProperty("tab",tab)
                    window.setProperty("availableHeight",height)
                    if tab=="Инженеры":
                        page.pickSlot(0)
                    QTest.qWait(180)
                    image=window.grabWindow()
                    assert not image.isNull()
                    assert image.save(str(output/f"{profile}-engineering-{tab}.png"))
                if reference:
                    return
                # Exercise the actual disclosure and directory controls before the short-window captures.
                page.setProperty("tab","Материалы")
                QTest.qWait(120)
                click(window,"engineeringShortageFilter")
                click(window,"engineeringMaterial_configurablecomponents")
                QTest.qWait(80)
                assert page.property("materialInfo") == "configurablecomponents"
                assert item(window,"engineeringTotalDeficit").property("text") == "4 ед."
                assert window.grabWindow().save(str(output/f"{profile}-engineering-дефицит.png"))
                click(window,"engineeringMaterial_configurablecomponents")
                click(window,"engineeringShortageFilter")
                page.showEngineers("FrameShiftDrive")
                QTest.qWait(180)
                for name, cap, grade in (("Elvira Martuuk","G5","G2"),("Chloe Sedesi","G3","Закрыто")):
                    click(window, "engineeringEngineer_"+name)
                    assert item(window,"engineeringEngineerCap").property("text") == cap
                    assert item(window,"engineeringPlayerGrade").property("text") == grade
                click(window,"engineeringEngineer_Felicity Farseer")
                for tab in ("Материалы","Инженеры"):
                    page.setProperty("tab",tab)
                    window.setProperty("availableWidth",914)
                    window.setProperty("availableHeight",600)
                    QTest.qWait(130)
                    assert window.grabWindow().save(str(output/f"{profile}-engineering-{tab}-914x600.png"))
                page.setProperty("tab","План")
                window.setProperty("availableWidth",914)
                window.setProperty("availableHeight",600)
                QTest.qWait(180)
                assert window.grabWindow().save(str(output/f"{profile}-engineering-914x600.png"))
                scroll = item(window, "engineeringScroll")
                scroll.flick(0, -1800)
                QTest.qWait(240)
                assert scroll.property("contentY") > 0
                scroll.cancelFlick()
                scroll.setProperty("contentY", scroll.property("contentHeight") - scroll.height())
                QTest.qWait(80)
                edit = item(window, "editEngineeringTargets")
                center = edit.mapToItem(scroll, edit.boundingRect().center())
                assert scroll.boundingRect().contains(center), center
                window.setProperty("availableWidth",1651)
                window.setProperty("availableHeight",886)
                scroll.setProperty("contentY", 0)
                QTest.qWait(180)
                assert window.grabWindow().save(str(output/f"{profile}-engineering-1651x886.png"))
                window.setProperty("availableWidth",1140)
                window.setProperty("availableHeight",820)
                verify_shared_balance(window, page, panel.plans, collector, store, path)
                verify_partial(window, page, panel.plans, collector, store, path, output, profile)
                verify_fleet(window, page, collector, store, path, output, profile)
                assert not [m for m in messages if "ReferenceError" in m or "TypeError" in m or "Binding loop" in m],messages
            finally:
                qInstallMessageHandler(old)
                window.hide()
                del component,window,engine
                app.processEvents()
        finally:
            store.close()


def comparison_page(profile, output):
    """Keep actual Windows screenshots at full resolution, with a two-column index."""
    sections = []
    for tab in ("Обзор", "План", "Материалы", "Инженеры"):
        filename = f"{profile}-engineering-{tab}.png"
        sides = []
        for label, src in (("До", "before/"+filename), ("После", filename)):
            if not (output/src).is_file():
                raise FileNotFoundError(output/src)
            sides.append(f'<figure><figcaption>{label}</figcaption><a href="{src}"><img alt="{label} · {tab}" src="{src}"></a></figure>')
        sections.append(f"<section><h2>{tab}</h2><div>{''.join(sides)}</div></section>")
    html = (f'<!doctype html><html lang="ru"><meta charset="utf-8"><title>Инженерия · {profile.upper()}</title>'
            '<style>body{background:#101820;color:#eff4f8;font:16px system-ui;margin:2vw}div{display:flex;gap:12px}'
            'figure{margin:0;flex:1;min-width:0}img{width:100%}figcaption{margin-bottom:5px}a:focus{outline:2px solid white}</style>'
            f'<h1>Инженерия · {profile.upper()}</h1>'+''.join(sections)+'</html>')
    (output/f"compare-{profile}.html").write_text(html, encoding="utf-8")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("profile",choices=["marvin","covas"])
    parser.add_argument("output",type=Path)
    parser.add_argument("--reference", type=Path, help="Capture the same four views from baseline QML")
    parser.add_argument("--comparison", action="store_true")
    args=parser.parse_args()
    capture(args.profile,args.output,args.reference)
    if args.comparison:
        comparison_page(args.profile,args.output)

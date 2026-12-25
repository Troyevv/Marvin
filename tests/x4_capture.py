"""Native Qt review frames. Synthetic observations, no game or personal profile."""
from datetime import datetime, UTC
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer, Qt, QObject
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from marvin.gaming.protocol.x4 import EFFECTS
from marvin.gaming.x4_live.overview import compact, LABELS
from marvin.mcp.access import LocalAccess
from marvin.ui.panel import RuntimePanel


def capture(directory, profile):
    directory.mkdir(parents=True, exist_ok=True)
    hold = dict(transport="solid", capacity_m3=3000, free_m3=500)
    station = dict(name="Штаб-квартира", sector="Край еретиков", code="KBM-359", schema_id="x4.station.v1",
                   station_id="2", owned=True, storage=[hold])
    module = dict(schema_id="x4.production_module.v1", name="Исследовательский модуль",
                  module_id="11", station_id="2", ordinal=1, state="waitingforresources", cause="resources", inputs=[
                      dict(ware_id="ore", ware_name="Руда", quantity=120, available=45)])
    ship = dict(schema_id="x4.ship.v1", ship_id="1", name="Меркурий", code="RBT-251",
                sector="Край еретиков", fleet_name="Снабжение", pilot=True, ship_class="M")
    state = compact([station, station | dict(name="Солнечная электростанция", station_id="3", code="KBE-402"),
        module, module | dict(module_id="209813", name="Энергоэлементы", ordinal=2, cause="unknown", state="producing"),
        ship, ship | dict(ship_id="4", code="VCA-203", sector="Аргон Прайм"),
        dict(schema_id="x4.ambient.v1", balance_text="12 453 000 Cr", ships=24, stations=3)],
        {"1":dict(ship, owned=True, occupied=False, storage=[hold],
                  docking=[dict(station_id="2", possible=True),dict(station_id="3", possible=False)])}, True)
    game = dict(game_id="x4", title="X4: Foundations", profile_state="available", running=True, installed=True)
    from marvin.gaming.x4_live.deliveries import Delivery, Journey, Route
    from marvin.gaming.x4_live.delivery_view import board
    from marvin.gaming.protocol.x4 import Transfer, TransferArgs
    job = Delivery(route=Route(station_id="3", destination_station_id="2", ship_ids=["1","4"], ware_id="ore",
                               target_stock=120, keep=10), source="fixture", permit="permit", session="fixture",
                   branch="test", campaign="test", epoch=1, priority=2, current=45, delivered=25,
                   names={"1":"Меркурий · RBT-251","4":"Меркурий · VCA-203","2":"Штаб-квартира · KBM-359",
                          "3":"Склад · KBE-402","ore":"Руда"})
    job.trips["1"] = Journey(stage="transit", cargo=75, station=45, volume=2, transport="solid",
        operation="a"*32, order="125", leg=Transfer(subject="1", effect="x4_queue_transfer",
        arguments=TransferArgs(from_id="1", to_id="2", ware_id="ore", quantity=75)))
    job.record("Меркурий · RBT-251 · приказ принят X4.", job.trips["1"])
    state["deliveries"] = board([job], {}, "", "") | {"session":"fixture"}
    info = dict(**state, live=True, verified=True, enabled=True, testing=True, observed=datetime.now(UTC).isoformat(),
                headline="На связи", root="D:/SteamLibrary/steamapps/common/X4 Foundations", version="1.1.3",
                source="fixture", rights=dict(collect=4, local=4, external=4), sources=[
                    dict(name=k,label=v,rights=dict(collect=True,local=True,external=True)) for k,v in LABELS.items()],
                selected=dict(ships=["1","4"], stations=["2","3"]), permissions=[
                    dict(key=k,name=v[1],enabled=k.endswith("paused"),ready=True)
                    for k,v in EFFECTS.items() if k != "x4_queue_trade"])
    data = dict(game=game, items=[game], total=1, catalog_revision="fixture")
    sent = []
    def request(panel, op, fields=None, callback=None, **kwargs):
        if op != "gaming":
            return
        sent.append(fields)
        query = fields.get("search","")
        rows = [dict(key=str(1 if i == 0 else i+5),name="Меркурий",code=c,sector="Край еретиков",fleet="Снабжение")
                for i,c in enumerate(["RBT-251","RXY-205","RCS-029"])]
        picker = (fields.get("condition") or {}).get("picker", "ships")
        if picker == "stations":
            rows = [dict(key="3",name="Склад"),dict(key="2",name="Штаб-квартира")]
        if picker == "ware":
            rows = [dict(key="ore",name="Руда")]
        page = dict(items=rows, kind=picker,session="fixture",query=query,count=len(rows),loaded=24,total=24)
        QTimer.singleShot(1, lambda: callback(data | dict(x4=info | dict(directory=page))))
    with patch.object(RuntimePanel, "request", request):
        access = LocalAccess()
        access.module("gaming", True)
        access.configure({"gaming_read","operations"})
        panel = RuntimePanel(Mock(), access, profile, Mock(), Mock(), "a"*64)
        panel.timer.stop()
        panel.snapshot["modules"] = [dict(name="gaming", state="running", title="Gaming", icon="gaming")]
        panel.changed.emit()
        window = panel.window
        window.setProperty("firstExposure", False)
        window.setProperty("booting", False)
        panel.preference("animations", False)
        window.show()
        window.go("modules","gaming",0)

        def evaluate(expression):
            expr = QQmlExpression(qmlContext(window),window,expression)
            result,_ = expr.evaluate()
            assert not expr.hasError(), expr.error().toString()
            return result

        def visual(item, name):
            if item.objectName() == name:
                return item
            for child in item.childItems():
                found = visual(child, name)
                if found is not None:
                    return found

        def click(item):
            # Hosted Windows may constrain the desktop to 1024x768. Bring the
            # whole target into the visible page above the fixed footer.
            assert item.isVisible() and item.isEnabled(), item.objectName()
            scroll = window.findChild(QObject, "pageScroll")
            pos = item.mapToItem(scroll, item.boundingRect().center())
            if not 24 < pos.y() < scroll.height()-24:
                offset = scroll.property("contentY") + pos.y() - scroll.height()/2
                scroll.setProperty("contentY", min(max(0,offset),max(0,scroll.property("contentHeight")-scroll.height())))
                QTest.qWait(70)
            point = item.mapToScene(item.boundingRect().center()).toPoint()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

        def click_command(item, action):
            # A fast reply can trigger the next read before mouseClick returns.
            # Check exactly one write from this click, including its refresh.
            start = len(sent)
            click(item)
            deadline = time.monotonic() + 3
            while evaluate("!!mainLoader.item.ticket") and time.monotonic() < deadline:
                QTest.qWait(20)
            batch = sent[start:]
            writes = [entry for entry in batch if entry["action"] != "read"]
            assert [entry["action"] for entry in writes] == [action], batch
            assert batch[-1]["action"] == "read" and not evaluate("!!mainLoader.item.ticket"), batch
            return writes[0]

        def frame(name, win):
            QTest.qWait(150)
            assert win.isVisible() and win.grabWindow().save(str(directory / (theme+"-"+name+".png")))

        deadline = time.monotonic()+8
        while not evaluate("!!mainLoader.item?.dataSet?.x4") and time.monotonic()<deadline:
            QTest.qWait(30)
        center = visual(window.contentItem(), "gamingX4")
        assert center and center.isVisible()
        for theme in ("marvin","covas"):
            panel.preference("assistant", theme)
            window.requestActivate()
            window.resize(1032,780)
            evaluate("mainLoader.item.switchTab(0)")
            frame("overview",window)
            center.setProperty("section",1)
            frame("docking",window)
            center.setProperty("section",3)
            scroll = window.findChild(QObject, "pageScroll")
            QTest.qWait(120)
            scroll.setProperty("contentY", min(310,max(0,scroll.property("contentHeight")-scroll.height())))
            frame("supply",window)
            click(visual(center, "x4NewDelivery"))
            QTest.qWait(100)
            click(visual(center, "x4Slot-3-0"))
            click(visual(center, "x4Slot-2-1"))
            center.pick("ware")
            QTest.qWait(100)
            click(visual(center, "x4Slot-ore--1"))
            center.pick("ships")
            QTest.qWait(100)
            click(visual(center, "x4Slot-1-0"))
            click(visual(center, "x4Slot-7-0"))
            visual(center, "x4DeliveryAmount").setProperty("text", "120")
            QTest.qWait(100)
            frame("delivery",window)
            creation = click_command(visual(center, "x4CreateDelivery"), "x4_delivery")
            assert creation["condition"] == dict(verb="create", station_id="3", destination_station_id="2",
                ships="1,7", ware_id="ore", target_stock=120, keep=0, priority=1), creation
            evaluate("mainLoader.item.deliveryGroup = 0")
            click(visual(center, "x4SupplyModule"))
            QTest.qWait(120)
            click(visual(center, "x4Slot-3-0"))
            center.pick("ships")
            QTest.qWait(100)
            click(visual(center, "x4Slot-1-0"))
            QTest.qWait(80)
            creation = click_command(visual(center, "x4CreateDelivery"), "x4_delivery")
            assert creation["condition"] == dict(verb="create", station_id="3", destination_station_id="2",
                ships="1", ware_id="ore", module_id="11", target_stock=75, keep=0, priority=2), creation
            evaluate("mainLoader.item.deliveryGroup = 0")
            center.setProperty("section",0)
            observe = visual(window.contentItem(), "x4Observe")
            click(observe)
            QTest.qWait(100)
            search = visual(window.contentItem(), "x4Search")
            assert search.isVisible()
            search.forceActiveFocus()
            QTest.keyClick(window, Qt.Key_R)
            deadline = time.monotonic()+3
            while not sent[-1].get("search") and time.monotonic()<deadline:
                QTest.qWait(25)
            QTest.qWait(100)
            assert sent[-1]["search"].lower()=="r", (sent[-1],search.property("text"))
            slot = visual(window.contentItem(), "x4Slot-7-1")
            click(slot)
            frame("picker",window)
            apply = visual(window.contentItem(), "x4Apply")
            assert apply.isEnabled()
            focus = click_command(apply, "x4_focus")
            assert focus["condition"]["ships"] == "1,7" and focus["snapshot_id"] == "fixture", focus
            evaluate("mainLoader.item.switchTab(2)")
            frame("access",window)
            change = click_command(visual(window.contentItem(), "x4Access-external-switch"), "x4_access")
            assert change["right"] == "external" and change["enabled"] is False, change
            current = info.copy()
            info.update(live=False, verified=False, enabled=False, source="", observed=None,
                        otherGame="D:/Steam/steamapps/common/X4 Foundations/X4.exe",
                        headline="Запущена другая копия X4",
                        hint="Закройте игру и запустите X4.exe из папки мода. Ярлык Steam может открывать другую копию.")
            evaluate("mainLoader.item.refresh()")
            frame("other-game",window)
            assert not center.property("installed") and center.property("bound")
            info.update(root="", otherGame="", paths=[current["root"]],
                        headline="Требуется установка", hint="Закройте игру перед установкой. Используйте копию сохранения.")
            evaluate("mainLoader.item.refresh()")
            frame("install",window)
            info.update(testing=False, recoverable=[current["root"]], hint="Найден мод вне профиля.")
            evaluate("mainLoader.item.refresh()")
            QTest.qWait(120)
            click(visual(window.contentItem(), "x4Install"))
            assert center.property("confirm")=="recover"
            frame("recover",window)
            center.setProperty("confirm","")
            info.clear()
            info.update(current)
            step = dict(effect="x4_queue_dock", caption="Добавить стыковку",
                        summary="Меркурий · RBT-251 · Край еретиков · M\nК станции Штаб-квартира · KBM-359 · без резерва причала")
            plan = dict(action="gaming_action",game="x4",operation_id="a"*32,expires=int(time.time())+300,
                        revision=11,steps=[step],reversible=False)
            panel.set_dialog(dict(kind="plan", plan=plan, digest="b"*64))
            frame("decision",panel.consent)
            panel.set_dialog({})
            panel.set_dialog(dict(kind="result", plan=plan, digest="b"*64, state="cancelled",error="x4_dock_blocked"))
            frame("result",panel.consent)
            panel.set_dialog({})
            for state in ("needs_review", "succeeded"):
                panel.set_dialog(dict(kind="result", plan=plan, digest="b"*64, state=state))
                frame(state,panel.consent)
                panel.set_dialog({})
        panel.close()


if __name__ == "__main__":
    app = QApplication([])
    if os.name == "nt":
        assert app.platformName() == "windows"
    with tempfile.TemporaryDirectory() as root:
        capture(Path(sys.argv[1]), Path(root))

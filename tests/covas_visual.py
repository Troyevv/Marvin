"""Render the real COVAS QML with an explicitly synthetic read-only state.

This checks the QML view contract, layout and local navigation, not Win32 focus,
physical game input or live telemetry. Native host coverage is a separate test.
"""

from __future__ import annotations

import argparse
import copy
import json
import time
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, Property, QPoint, QPointF, QUrl, Signal, Slot, Qt, qInstallMessageHandler, QCoreApplication, QEvent
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication


class SearchFixture(QObject):
    changed = Signal()

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.data = {"access":"command","phase":"done","filters":{"trader":"raw"}, "page":{
            "origin":"Sol", "ship":"Anaconda","ship_pad":"L","required_pad":"L","source":"Spansh",
            "provider":"ready","total":5,"items":[
                dict(name=name, system=system, market_id=str(i+1), system_address=str(i+20),
                     port_type="Ocellus" if i in (0,3) else "Coriolis", services=["repair","refuel","material_trader"],
                     eligibility="eligible" if i<3 else "unverified", reasons=[] if i<3 else ["check_date"],
                     source_time="2026-12-12T04:42:00Z", trader_time="2026-12-12T04:42:00Z",
                     trader="raw", pads={"L":6}, distance_ly=ly, arrival_ls=ls, freshness="recent" if i<3 else "stale")
                for i,(name,system,ly,ls) in enumerate([
                    ("Broglie Terminal","61 Cygni",11.4,24.1), ("Bresnik Port","82 Eridani",19.7,94.9),
                    ("Hooper Relay","Delta Pavonis",19.9,195.8), ("Horowitz Hub","LTT 3572",20.2,390.3),
                    ("Gell-Mann Station","LHS 3836",22.2,276.3)])]}}

    state = Property("QVariantMap", lambda s:s.data, notify=changed)
    atlasChanged = Signal()
    atlasState = Property("QVariantMap",lambda s:getattr(s,"chart",{}),notify=atlasChanged)

    @Slot(str, result="QVariantList")
    def ships(self, term):
        from marvin.ui.stations import StationPanel
        return StationPanel.ships(self, term)

    @Slot("QVariantMap")
    def refine(self, query):
        self.panel.actions.append(("refine",query))

    @Slot(str, str, str, result="QVariantList")
    def organismPhotos(self, genus, species_id, variant):
        from marvin.ui.stations import StationPanel
        return StationPanel.organismPhotos(self, genus, species_id, variant)

    expeditionChanged = Signal()
    expeditionState = Property("QVariantMap",lambda s:getattr(s,"trip",{}),notify=expeditionChanged)

    @Slot(str,"QVariantMap")
    def journal(self, action, fields):
        self.bridge.journal(action,fields)

    surfaceMarked = Signal(bool)
    @Slot(str,str,str,bool)
    def markSurface(self,address,body,genus,skipped):
        self.panel.actions.append(("mark",address,body,genus,skipped))
        self.surfaceMarked.emit(True)

    saved = Signal(bool)
    libraryChanged = Signal()
    libraryState = Property("QVariantMap",lambda s:getattr(s,"book",{}),notify=libraryChanged)

    @Slot(str,int,str)
    def browse(self, shelf, offset, remove):
        common=dict(updated="2026-12-12T04:42:00Z",anchor="Altair",kind=shelf)
        filters=dict(trader="raw",pad="auto",services=[],max_ly=70,max_ls=1200,sort="distance_ly")
        if shelf=="favorite":
            rows=[dict(common,key=str(i+1),source="Spansh",filters=filters,**row)
                  for i,row in enumerate(self.data["page"]["items"])]
            if rows:
                rows[0]["kind"]="last"
        else:
            rows=[dict(common,key=str(i+1),filters=q) for i,q in enumerate([
                filters,{"system":{"name":"61 Cygni"}},dict(filters,trader=None,ship="Python Mk II"),
                dict(filters,trader=None,module={"name":"Frame Shift Drive","class":6,"rating":"A","variant":"SCO"}),
                dict(filters,trader=None,services=["repair","refuel"],origin="Sol")])]
        self.book=dict(phase="done",items=rows,offset=0,more=False)
        self.libraryChanged.emit()

    @Slot("QVariantMap",bool)
    @Slot("QVariantMap",bool,bool)
    def lookup(self, query, external, remember=False):
        self.panel.actions.append(("atlas",query,external))
        system = query.get("name") or "Plaa Eurk WO-I d9-15"
        meta = dict(source="Spansh",source_time="2026-12-10T05:00:00Z")
        rows=[]
        def add(kind, name, parent, subtype, temperature):
            key=str(len(rows))
            rows.append(dict(**meta,body_id=key,kind=kind,name=system+" "+name,parent_id=parent,
                subtype=subtype,temperature_k=temperature,landable=kind=="moon",
                atmosphere="Разреженная метановая" if kind=="moon" else None,
                materials_pct={"Железо":12.5},arrival_ls=118903,gravity_g=.043))
            return key
        for star in ("A","B"):
            primary=add("star",star,None,"G" if star=="A" else "M",5750 if star=="A" else 3450)
            for i in range(1,4):
                name=f"{star} {i}"
                planet=add("planet",name,primary,"Gas giant" if i!=2 else "Rocky body",260)
                for k in range(4 if (star,i) in (("A",2),("A",3),("B",1),("B",2)) else 0):
                    add("moon",name+" "+chr(97+k),planet,"Icy body",107.4)
        while len(rows)<getattr(self,"large_system",0):
            add("planet",str(len(rows)),primary,"Rocky body",310)
        self.chart=dict(phase="done",page=dict(system=dict(name=system,system_address=query.get("system_address") or "7865",expected_bodies=len(rows),
            region="Inner Orion Spur",coordinates_ly=[0,1,2],population=17000,**meta),
            items=rows,known_bodies=len(rows),source="Spansh",ports=[dict(name="Terminal",arrival_ls=43,**meta)]))
        self.atlasChanged.emit()

    @Slot(result="QVariantList")
    def equipment(self):
        from marvin.edgpt.module_search import suggestions
        return suggestions()

    @Slot("QVariantMap", bool, str)
    @Slot("QVariantMap",bool,str,bool)
    def search(self, filters, external, cursor, remember=True):
        self.data["filters"]=filters
        self.panel.actions.append(("stations",filters,external))
        self.changed.emit()

    @Slot(int,str)
    def act(self, index, action):
        self.panel.actions.append((index,action))


class FlightFixture(QObject):
    preferencesChanged = Signal()
    flightChanged = Signal()
    flightUiChanged = Signal()
    flightHotkeyActiveChanged = Signal()

    def __init__(self, profile):
        super().__init__()
        self.prefs = {"assistant": profile, "animations": False, "scale": 100}
        self.ui = {"mode": "command", "section": "navigation", "selected_node": "sirius", "zoom": 1.0, "route_scroll": 0.0}
        self.view = fixture_state()
        self.actions = []
        self.station_panel = SearchFixture(self)
        self.windows = {}
        self.active_hotkey = "Ctrl+F10"

    stations = Property(QObject, lambda self: self.station_panel, constant=True)
    preferences = Property("QVariantMap", lambda self: self.prefs, notify=preferencesChanged)
    flightView = Property("QVariantMap", lambda self: self.view, notify=flightChanged)
    flightUi = Property("QVariantMap", lambda self: self.ui, notify=flightUiChanged)
    flightHotkeyActive = Property(str, lambda self: self.active_hotkey, notify=flightHotkeyActiveChanged)

    @Slot(str)
    def selectFlightSection(self, section):
        self.ui = dict(self.ui, section=section)
        self.flightUiChanged.emit()

    @Slot(str, str)
    def selectScienceBody(self, address, body):
        assert address == self.view["science"]["system_address"]
        self.ui = dict(self.ui, science_body=body)
        self.flightUiChanged.emit()

    @Slot(str)
    def selectFlightNode(self, key):
        self.ui = dict(self.ui, selected_node=key)
        self.flightUiChanged.emit()

    @Slot(float)
    def setFlightZoom(self, value):
        self.ui = dict(self.ui, zoom=value)
        self.flightUiChanged.emit()

    @Slot(float)
    def setFlightRouteScroll(self, value):
        self.ui = dict(self.ui, route_scroll=value)
        self.flightUiChanged.emit()

    @Slot()
    def closeFlightCommand(self):
        self.actions.append("close")

    @Slot()
    def cancelFlightCommand(self):
        self.actions.append("cancel_command")

    @Slot(str)
    def openFlightSectionDetail(self, section):
        self.actions.append(section)


def fixture_state():
    # Deliberately synthetic data. Names are public systems, coordinates are layout fixtures.
    names = ["Sol", "Ross 128", "Sirius", "Procyon", "Altair", "Epsilon Eridani"]
    points = [(0.05, .20), (.20, .43), (.38, .32), (.51, .72), (.71, .61), (.92, .82)]
    nodes = [
        {"key": name.casefold(), "name": name, "index": index,
         "x": point[0], "y": point[1], "current": index == 2, "next": index == 3,
         "final": index == 5, "star_class": ["G", "M", "A", "F", "A", "K"][index],
         "state": "visited" if index < 2 else "current" if index == 2 else "next" if index == 3 else "future",
         "leg_ly": None if index == 0 else [None, 8.4, 10.0, 9.1, 7.2, 10.4][index]}
        for index, (name, point) in enumerate(zip(names, points))
    ]
    primary = {"category": "navigation", "category_name": "Навигация", "title": "Маршрут",
               "detail": "Epsilon Eridani", "current": 2, "total": 5,
               "instrument": {"kind": "route", "glyph": "rocket", "caption": "ОСТАЛОСЬ", "value": "3",
                              "unit": "прыжка", "tone": "normal", "destination": "Epsilon Eridani",
                              "state": "Маршрут продолжается", "nodes": nodes}}
    return {
        "version": 1, "revision": "synthetic-1", "data_revision": 7, "scope": "fixture",
        "session": "fixture", "active": True, "status": "current", "reason": None,
        "reason_text": None, "commander": "Тестовый командир", "system": "Sirius",
        "source_time": "2026-12-05T18:30:00+00:00", "observed_at": "2026-12-05T18:30:01+00:00",
        "route": {"revision": "synthetic-route", "status": "en_route", "reason": None,
                  "reason_text": None, "jump_index": 2, "total_jumps": 5, "remaining_jumps": 3,
                  "destination": "Epsilon Eridani", "next_system": "Procyon",
                  "source_time": "2026-12-05T18:20:00+00:00", "observed_at": "2026-12-05T18:20:01+00:00",
                  "progress_time": "2026-12-05T18:30:00+00:00", "progress_observed_at": "2026-12-05T18:30:01+00:00",
                  "map_mode": "spatial", "nodes": nodes, "node_count": len(nodes),
                  "remaining_route_ly": 26.7, "flown_ly": 18.4, "direct_to_destination_ly": 17.8,
                  "route_length_ly": 45.1},
        "primary": primary,
    }


def item(window, name, *, point=False, bounds=False):
    # Traverse the visual tree in Qt. Do not retain Python wrappers for
    # every transient child while an asynchronous Loader retires a page.
    from PySide6.QtQml import QQmlExpression, QQmlEngine
    result = "node"
    if point:
        result = "node.mapToItem(null, node.width/2, node.height/2)"
    if bounds:
        result = "node.visible ? node.mapToItem(null, Qt.rect(0,0,node.width,node.height)) : null"
    query = QQmlExpression(QQmlEngine.contextForObject(window), window, """
        (function walk(node, name) {
            if (node.objectName === name) return """ + result + """
            for (let child of node.children) {
                let found = walk(child, name)
                if (found) return found
            }
            return null
        })(contentItem, """ + json.dumps(name) + ")")
    found, _ = query.evaluate()
    assert not query.hasError(), query.error().toString()
    if found is None:
        raise AssertionError(f"QML item missing: {name}")
    return found


def click(window, name):
    point = item(window, name, point=True).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(40)


def bind_terminal(engine, panel):
    """Drive the production selectors with the same synthetic snapshot as the shell."""
    from marvin.ui.terminal import Terminal, prepare
    from marvin.edgpt.terminal import groups, plan
    terminal = Terminal(panel)

    def fetch(fields, accept):
        science = panel.view.get("science", {})
        bodies = science.get("bodies", [])
        page = dict(revision="fixture", cursor=None, rows=[])
        if fields["view"] == "planets":
            page["system"], page["rows"] = plan(science, bodies)
        elif fields["view"] == "signals":
            body = next((b for b in bodies if b["body_id"] == fields["body"]), None)
            if body:
                page["rows"] = copy.deepcopy(groups(body))
                prepare(page["rows"])
        else:
            page.update(expedition_summary=dict(aboard_count=0,partial_count=0,partial_samples=0), recent=[])
        accept(page)
    terminal.fetch = fetch
    engine.rootContext().setContextProperty("exo", terminal)
    return terminal


def capture(profile, output):
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    panel = FlightFixture(profile)
    messages = []
    old_handler = qInstallMessageHandler(lambda kind, context, message: messages.append(message))
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("panel", panel)
    terminal = bind_terminal(engine, panel)
    directory = Path(__file__).resolve().parents[1] / "src/marvin/ui/qml"
    components = []
    windows = {}
    for name in ("FlightCommand", "FlightHud"):
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(directory / (name + ".qml"))))
        window = component.create()
        if window is None:
            raise AssertionError([str(error) for error in component.errors()])
        assert isinstance(window, QQuickWindow)
        QObject.setParent(window, engine)
        components.append(component)
        windows[name] = window
    panel.windows = windows
    command, hud = (windows[name] for name in ("FlightCommand", "FlightHud"))
    timings = {}
    frame_swaps = {name: 0 for name in windows}
    frame_callbacks = []
    for name, window in windows.items():
        def frame(name=name):
            frame_swaps[name] += 1
        window.frameSwapped.connect(frame, Qt.ConnectionType.QueuedConnection)
        frame_callbacks.append((window, frame))

    def snap(window, name):
        window.show()
        # Process layout and deferred Canvas paints in separate event turns,
        # even if initial creation exceeds the settling interval on a cold CPU.
        QTest.qWait(50)
        QTest.qWait(50)
        # A resize can recreate FlightTabs during the last layout pass.
        # Deliver FlightFrame's Qt.callLater(repaint) before grabbing its Canvas.
        QCoreApplication.sendPostedEvents(None, QEvent.MetaCall)
        image = window.grabWindow()
        assert not image.isNull(), f"Empty render for {name}"
        assert image.save(str(output / f"{profile}-{name}.png"))
        if name in {"navigation", "minimum", "scale-150", "route-viewport-normal-zoom-1"}:
            tab = item(command, "flightTab_navigation")
            assert tab.property("selected")
            point = tab.mapToScene(QPointF(tab.width() / 2, 6)) * image.devicePixelRatio()
            color = image.pixelColor(point.toPoint())
            assert (color.red() if profile == "covas" else color.blue()) > 85, (name, color.name())

    start = time.perf_counter()
    command.setProperty("availableWidth", 1651)
    command.setProperty("availableHeight", 886)
    snap(command, "navigation")
    timings["first_show_with_100ms_settle_and_capture_ms"] = round((time.perf_counter() - start) * 1000, 3)
    snap(hud, "hud")
    click(command, "flightLeg_3")
    assert panel.ui["selected_node"] == "procyon"
    assert item(command, "flightSelectedNode").property("text") == "Procyon"
    panel.selectFlightNode("sirius")
    hud.hide()
    command.requestActivate()
    QTest.qWait(30)
    # Regression: the full-route x=0 current node used to sit beneath the zoom
    # buttons. Exercise the real component at the Windows failure geometry.
    saved_view, saved_ui = copy.deepcopy(panel.view), dict(panel.ui)
    saved_size = command.property("availableWidth"), command.property("availableHeight")
    nodes = [dict(saved_view["route"]["nodes"][index], x=x, y=y, index=number,
                  current=number == 0, next=number == 1, final=number == 2,
                  state="current" if number == 0 else "next" if number == 1 else "future")
             for number, (index, x, y) in enumerate(((0, 0., .5), (2, .43, .55), (5, 1., .56)))]
    panel.view = copy.deepcopy(saved_view)
    panel.view.update(system="Sol")
    panel.view["route"].update(nodes=nodes, node_count=3, remaining_jumps=2, total_jumps=2,
                               jump_index=0, next_system="Sirius")
    panel.ui = dict(panel.ui, selected_node="sol", zoom=1.0)
    panel.flightChanged.emit()
    panel.flightUiChanged.emit()
    unchanged_nodes = copy.deepcopy(nodes)
    for size, width, height in (("minimum", 914, 600), ("normal", 1320, 740)):
        command.setProperty("availableWidth", width)
        command.setProperty("availableHeight", height)
        QTest.qWait(100)
        click(command, "flightZoomReset")
        for zoom in (1, 3):
            if zoom == 3:
                for _ in range(8):
                    click(command, "flightZoomIn")
            assert panel.ui["zoom"] == zoom
            snap(command, f"route-viewport-{size}-zoom-{zoom}")
            chart = item(command, "flightRouteMap")
            control = item(command, "flightZoomIn")
            rail_right = control.mapToItem(chart, QPointF(control.width(), 0)).x()
            if zoom == 1:
                assert chart.point(nodes[0]).x() - 15 > rail_right, "Current node overlaps the zoom controls"
            position = chart.mapToScene(chart.point(nodes[1])).toPoint()
            QTest.mouseClick(command, Qt.LeftButton, Qt.NoModifier, position)
            assert panel.ui["selected_node"] == "sirius", "Visible route point cannot be selected"
            panel.selectFlightNode("sol")
            # Grab only the chart, excluding the sibling toolbar. Its covered
            # strip must contain no grid, route, node glow or labels at any zoom.
            grab = chart.grabToImage()
            assert grab is not None
            if grab.image().isNull():
                assert QSignalSpy(grab.ready).wait(1000), "Route chart capture timed out"
            raster = grab.image()
            assert not raster.isNull()
            ratio = raster.width() / chart.width()
            margin = max(2, round(2 * ratio))
            right = round(rail_right * ratio)
            background = raster.pixel(margin, margin)
            assert all(raster.pixel(x, y) == background
                       for x in range(margin, right)
                       for y in range(margin, raster.height() - margin)), "Route drawing enters the control strip"
            assert panel.view["route"]["nodes"] == unchanged_nodes, "Viewport changed source geometry"
    panel.view, panel.ui = saved_view, saved_ui
    command.setProperty("availableWidth", saved_size[0])
    command.setProperty("availableHeight", saved_size[1])
    panel.flightChanged.emit()
    panel.flightUiChanged.emit()
    QTest.qWait(40)
    click(command, "flightZoomIn")
    assert panel.ui["zoom"] == 1.25
    click(command, "flightZoomReset")
    assert panel.ui["zoom"] == 1.0
    # Canvas focus/keyboard uses the same stable node key as the route list.
    chart = item(command, "flightRouteMap")
    chart.forceActiveFocus()
    QTest.keyClick(command, Qt.Key_Right)
    assert panel.ui["selected_node"] == "procyon"
    snap(command, "node-selected")
    from test_edgpt_science import cockpit, example

    before = panel.view, panel.ui
    fixture = cockpit.Flight()
    try:
        fixture.setUp()
        fixture.append(*example())
        packet = fixture.page()
        panel.view = dict(packet["flight"], primary=next(c for c in packet["cards"] if c["category"] == "exploration"))
    finally:
        fixture.doCleanups()
    panel.flightChanged.emit()
    click(command, "flightTab_research")
    snap(command, "science")
    snap(hud, "science-hud")
    hud.hide()
    click(command,"terminalSearch")
    assert item(command, "scienceSpecies").property("text") == "Fonticulua digitos"
    click(command,"terminalPlan")
    click(command, "terminalBody3")
    click(command, "terminalTrack")
    assert panel.ui.get("science_body") == "3"
    command.setProperty("availableWidth", 914)
    command.setProperty("availableHeight", 600)
    snap(command, "science-minimum")
    click(command,"terminalPlan")
    click(command, "terminalAtlas")
    assert panel.actions[-1] == ("atlas", {"system_address":"1"}, False), panel.actions[-1]
    assert item(command, "atlasResearch").isVisible()
    click(command, "atlasResearch")
    assert panel.ui["section"] == "research"
    from test_edgpt_surface import fix, FONT
    fixture = cockpit.Flight()
    try:
        fixture.setUp()
        fixture.append(*example())
        fixture.page()
        fix(fixture, 0, "Log")
        fixture.page()
        fix(fixture, 600, "Sample")
        card = fixture.page()["cards"][0]
        fix(fixture, 1026.5)
        panel.view = dict(fixture.page()["flight"], primary=card)
    finally:
        fixture.doCleanups()
    panel.flightChanged.emit()
    terminal.resume()
    picture = item(command, "terminalSpecimenPhoto")
    for _ in range(150):
        QTest.qWait(20)
        if picture.property("ready"):
            break
    assert picture.property("ready") and picture.property("source").isLocalFile()
    snap(command, "surface-minimum")
    assert item(command, "terminalDistance").property("text")=="426 м / 500 м"
    assert item(command, "terminalSampleCount").property("text")=="2 / 3"
    command.setProperty("availableWidth", 1651)
    command.setProperty("availableHeight", 886)
    snap(command, "surface")
    hud.show()
    snap(hud, "surface-hud")
    hud.hide()
    command.setProperty("availableWidth", 1920)
    command.setProperty("availableHeight", 1080)
    snap(command, "edexo")
    assert item(command, "terminalSpecimenPhoto").property("source").fileName()=="edexo-fonticulua-digitos-amethyst.jpg"
    credit = item(command, "photoCredit")
    assert "Amethyst" in credit.property("text") and "Пример" not in credit.property("text")
    assert not credit.property("truncated")
    command.requestActivate()
    QTest.qWait(40)
    click(command, "terminalZoom")
    snap(command, "edexo-zoom")
    assert command.findChild(QObject,"terminalPhotoDialog").property("opened")
    thanks = next(c for c in command.findChildren(QObject,"photoThanks") if c.property("visible"))
    assert not thanks.property("truncated")
    QTest.keyClick(command, Qt.Key_Escape)
    def close_photo():
        dialog = command.findChild(QObject, "terminalPhotoDialog")
        for _ in range(60):
            QTest.qWait(15)
            if not dialog.property("visible"):
                return
        raise AssertionError("Escape did not dismiss the photo")
    close_photo()
    click(command,"terminalSearch")
    source = item(command, "terminalSurveySource")
    assert source.property("label") == "DSS"
    original = terminal.model
    for fss, label in ((True, "FSS"), (False, "—")):
        terminal.model = dict(original, selected=dict(original["selected"], mapped=False, fss=fss))
        terminal.changed.emit()
        assert source.property("label") == label, source.property("label")
    terminal.model = original
    terminal.changed.emit()
    click(command, "sampleGenus")
    assert panel.actions[-1] == ("mark","1","2",FONT,True)
    taxon = dict(Genus="$Codex_Ent_Electricae_Genus_Name;",Species="$Codex_Ent_Electricae_01_Name;",
                 Variant="$Codex_Ent_Electricae_01_Tellurium_Name;",Variant_Localised="Electricae pluma · Red",
                 Species_Localised="Electricae pluma")
    fixture = cockpit.Flight()
    try:
        fixture.setUp()
        events = example()
        for kind, fields in events:
            if kind == "Scan" and fields.get("BodyID")==2:
                fields.update(Atmosphere="thin argon atmosphere",AtmosphereType="Argon")
            if kind == "SAASignalsFound":
                fields["Genuses"][0] = dict(Genus=taxon["Genus"])
                fields["Genuses"] = fields["Genuses"][:2]
        fixture.append(*events)
        fixture.page()
        for metres, stage in [(0, "Log"), (600, "Sample")]:
            fix(fixture, metres, stage, taxon=taxon)
            fixture.page()
        fix(fixture, 1026.5)
        panel.view = fixture.page()["flight"]
    finally:
        fixture.doCleanups()
    panel.flightChanged.emit()
    terminal.resume()
    def photo_frame(name, file):
        picture = item(command, "terminalSpecimenPhoto")
        for _ in range(150):
            QTest.qWait(20)
            if picture.property("source").fileName()==file and picture.property("ready"):
                break
        assert picture.isVisible() and picture.property("ready"), messages
        assert picture.property("source").isLocalFile() and picture.property("source").fileName()==file
        assert item(command, "scienceSpecies").property("text")=="Electricae pluma"
        snap(command, name)
        assert not item(command, "photoCredit").property("truncated")
        assert item(command, "terminalDistance").property("text").replace("\xa0"," ")=="426 м / 1 000 м"
    command.setProperty("availableWidth", 1920)
    command.setProperty("availableHeight", 1080)
    photo_frame("photo","gec-74-059.jpg")
    command.setProperty("availableWidth", 914)
    command.setProperty("availableHeight", 600)
    photo_frame("photo-minimum","gec-74-059.jpg")
    click(command,"terminalPlan")
    tile = item(command, "terminalBody2")
    belt = item(command, "terminalPlanetBelt")
    assert tile.mapToItem(belt, QPointF(0,tile.height())).y() <= belt.height()+1
    terminal.resume()
    click(command,"terminalNextFrame")
    photo_frame("photo-next","gec-201-241.jpg")
    click(command,"terminalZoom")
    panel.flightChanged.emit()
    photo_frame("photo-zoom","gec-201-241.jpg")
    assert command.findChild(QObject,"terminalPhotoDialog").property("opened")
    QTest.keyClick(command,Qt.Key_Escape)
    close_photo()
    click(command,"terminalSearch")
    click(command,"terminalSignal2")
    assert item(command,"scienceSpecies").property("text")!="Electricae pluma"
    assert not command.findChild(QObject,"terminalPhotoDialog").property("opened")
    assert item(command,"terminalSpecimenPhoto").property("source").fileName()!="gec-201-241.jpg"
    terminal.resume()
    # Exercise every local frame and every unillustrated species at minimum size.
    # An unconfirmed colour must be labelled as an example, even with no variant.
    from marvin.edgpt.edexo import catalogue, habitat
    db = catalogue()
    body = panel.view["science"]["bodies"][0]
    cycle = next(c for c in body["cycles"] if c["current"])
    for genus, group in db["genera"].items():
        for species in group["species"]:
            rows = [p for p in db["photos"] if p["species_id"] == species["id"]]
            body["cycles"] = [dict(cycle, genus=genus, id=species["id"], name=species["name"],
                                   species=species["tokens"][0], species_name=species["name"],
                                   variant=None, variant_name=None, appearance=species["appearance_ru"],
                                   habitat=habitat(species["conditions"]), base_cr=species["base_cr"],
                                   distance_m=species["distance_m"])]
            panel.view["science"]["surface_revision"] = species["id"]
            panel.view["journal_key"] = species["id"]
            terminal.key = ""
            panel.flightChanged.emit()
            QTest.qWait(8)
            picture = item(command, "terminalSpecimenPhoto")
            title = item(command, "scienceSpecies")
            assert title.property("text")==species["name"], species["name"]
            if not rows:
                assert picture.property("source").isEmpty() and not picture.isVisible()
            for index, row in enumerate(rows):
                if index:
                    # Mouse hit testing is exercised above. Avoid sending a
                    # pointer through an exiting popup during the catalogue sweep.
                    button = item(command, "terminalNextFrame")
                    assert button.isVisible() and button.isEnabled()
                    assert QMetaObject.invokeMethod(button, "click", Qt.DirectConnection)
                for _ in range(150):
                    QTest.qWait(20)
                    if picture.property("ready") and picture.property("source").fileName()==row["file"]:
                        break
                assert picture.isVisible() and picture.property("ready")
                source = picture.property("source")
                assert source.isLocalFile() and source.fileName() == row["file"], (
                    species["name"], index, row["file"], source.fileName())
                credit = item(command, "photoCredit")
                assert not credit.property("truncated") and not title.property("truncated"), row["file"]
                assert row["author"] in credit.property("text")
                assert "© Frontier Developments plc" in credit.property("text")
                if row["file"].startswith("edexo-"):
                    zoom = item(command, "terminalZoom")
                    assert zoom.isVisible() and zoom.isEnabled()
                    assert QMetaObject.invokeMethod(zoom, "click", Qt.DirectConnection)
                    dialog = command.findChild(QObject, "terminalPhotoDialog")
                    for _ in range(80):
                        QTest.qWait(15)
                        if dialog.property("opened"):
                            break
                    assert dialog.property("opened"), row["file"]
                    # Popup.opened may precede the layout pass for the new
                    # wrapped credit. Check the actual presented geometry.
                    swapped = QSignalSpy(command.frameSwapped)
                    command.update()
                    assert swapped.count() or swapped.wait(1500), row["file"]
                    thanks = command.findChild(QObject,"photoThanks")
                    assert thanks.isVisible() and not thanks.property("truncated")
                    link = '<a href="https://bahuckel.com/">Bahuckel</a>'
                    assert thanks.property("text") == (
                        f"Особая благодарность {link} (CMDR Falrenica) за предоставленные фотографии "
                        "и вклад в развитие Marvin EDGPT"
                    )
                    assert "EDEXO · " + link in credit.property("text")
                    assert thanks.y()+thanks.height() <= thanks.parentItem().height(), (
                        row["file"], thanks.y(), thanks.height(), thanks.parentItem().height())
                    QTest.keyClick(command,Qt.Key_Escape)
                    close_photo()
                    assert "EDAstro" not in credit.property("text") and "CC BY" not in credit.property("text")
                else:
                    assert not any(c.property("visible") for c in command.findChildren(QObject, "photoThanks"))
                    assert "EDAstro" in credit.property("text") and row["permission"] in credit.property("text")
                if row["colour"]:
                    assert "Пример" in credit.property("text")
    from datetime import timedelta
    from test_edgpt_expedition import SALE, scan
    from test_edgpt_surface import event
    from marvin.edgpt.galaxy import GalaxySearch
    from marvin.ui.stations import StationPanel
    from marvin.core.ipc import StationSearch
    f = cockpit.Flight()
    try:
        f.setUp()
        now = f.clock
        def intervals(db):
            for i, name, begin, end in [(1,"Прошлый рейс",now-timedelta(days=3),now-timedelta(days=2)),
                                         (2,"Odyssey",now-timedelta(hours=13),None)]:
                db.execute("INSERT INTO knowledge_expeditions VALUES(?,?,?,?,?,?)",
                           (i,f.initial["flight"]["scope"],name,begin.isoformat(),end and end.isoformat(),20000000))
        f.store.run(intervals)
        f.clock -= timedelta(hours=12)
        for i, name in enumerate(("Sol","61 Cygni","Iris Sector DL-Y d9")):
            f.append(("FSDJump",dict(SystemAddress=40+i,StarSystem=name)))
            f.clock += timedelta(minutes=28)
        f.append(scan(SystemAddress=42))
        f.page()
        f.append(("SellOrganicData",dict(MarketID=11,BioData=[SALE])))
        # Historical sales must not reappear on the HUD. Use a separate live receipt.
        assert not f.page()["cards"]
        live = cockpit.Flight()
        try:
            live.setUp()
            live.append(("SellOrganicData",dict(MarketID=11,BioData=[SALE])))
            packet=live.page()
            panel.view=dict(packet["flight"],primary=packet["cards"][0])
            panel.flightChanged.emit()
            snap(hud,"expedition-sale")
            hud.hide()
        finally:
            live.doCleanups()
        f.clock=now-timedelta(minutes=40)
        f.append(*example())
        for i in [3,4]:
            f.clock+=timedelta(minutes=8)
            f.append(event("Analyse",Body=i))
        f.page()
        fix(f,0,"Log")
        f.clock+=timedelta(minutes=7)
        fix(f,620,"Sample")
        panel.view=f.page()["flight"]
        # Real trusted controller and command, with the local socket replaced by a direct call.
        search=GalaxySearch(f.module)
        bridge=panel.stations.bridge=StationPanel(panel)
        def receive_page():
            panel.stations.trip=bridge.expeditionState
            panel.stations.expeditionChanged.emit()
        bridge.expeditionChanged.connect(receive_page)
        def request(op,fields,receive,*,key,trusted):
            assert trusted and op=="edgpt_station_search"
            cmd=StationSearch(op=op,panel_token="a"*64,**fields)
            reply=search.expedition(cmd)
            if cmd.action!="expedition":
                panel.actions.append((cmd.action,{k:v for k,v in fields.items() if k not in ("pilot","action","intent")}))
            receive(reply)
        panel.request=request
        panel.flightChanged.emit()
        click(command,"terminalResults")
        click(command,"expeditionTab")
        snap(command,"expedition-minimum")
        assert item(command,"tripName").property("text")=="Odyssey"
        assert item(command,"tripPayment").property("text").split()==["12","077","500","CR"]
        command.setProperty("availableWidth",1651)
        command.setProperty("availableHeight",886)
        snap(command,"expedition")
        click(command,"tripStop1")
        assert item(command,"tripSystem").property("text")=="61 Cygni"
        click(command,"tripStop3")
        click(command,"tripSamples")
        snap(command,"expedition-samples")
        click(command,"tripBack")
        click(command,"tripHistory")
        snap(command,"expedition-history")
        click(command,"tripOpen0")
        assert item(command,"tripName").property("text")=="Прошлый рейс"
        click(command,"tripHistory")
        click(command,"tripResume")
        assert item(command,"terminalSampleCount").property("text")=="2 / 3"
        click(command,"terminalResults")
        click(command,"expeditionTab")
        click(command,"tripAction")
        click(command,"tripCancel")
        assert item(command,"tripName").property("text")=="Odyssey"
        click(command,"tripAction")
        click(command,"tripConfirm")
        assert panel.actions[-1]==("end_expedition",{"entry":"2"})
        click(command,"tripAction")
        assert not item(command,"tripConfirm").isEnabled()
        item(command,"tripTitle").setProperty("text","  Путь  ")
        item(command,"tripGoal").setProperty("text","12000000000")
        click(command,"tripConfirm")
        assert panel.actions[-1]==("begin_expedition",{"trip_name":"Путь","goal_cr":12000000000})
        assert item(command,"tripName").property("text")=="Путь"
        click(command,"terminalSamples")
    finally:
        f.doCleanups()
    panel.view, panel.ui = before
    panel.flightChanged.emit()
    panel.flightUiChanged.emit()
    command.setProperty("availableWidth", 1651)
    command.setProperty("availableHeight", 886)
    QTest.qWait(75)
    click(command, "flightTab_encyclopedia")
    snap(command, "stations")
    assert item(command, "stationName0").property("text") == "Broglie Terminal"
    assert "ОПОРЕ" in item(command,"stationCriterion0").property("text")
    for action, hint in (("Guide","К сопровождению"), ("Copy","Копировать систему"), ("Compare","Сравнить с выбранной")):
        button = item(command, "station" + action + "Icon0")
        assert button.property("hint") == hint and button.property("hoverEnabled")
    for tab in ("history","favorite"):
        click(command,tab+"Tab")
        snap(command,tab)
        assert item(command,"libraryTitle").property("text")==("Сырьевой торговец" if tab=="history" else "Broglie Terminal")
    click(command,"libraryRemove")
    snap(command,"favorite-confirm")
    panel.station_panel.book=dict(phase="done",items=[])
    panel.station_panel.libraryChanged.emit()
    snap(command,"favorite-empty")
    panel.station_panel.book=dict(phase="error")
    panel.station_panel.libraryChanged.emit()
    snap(command,"favorite-error")
    click(command,"stationSearchTab")
    click(command, "openSystem")
    assert panel.actions[-1]==("atlas",{"name":"61 Cygni","system_address":"20"},True)
    click(command, "atlasHere")
    item(command, "atlasFind").setProperty("text","B 1 c")
    snap(command, "atlas")
    assert item(command,"atlasTitle").property("text")=="B 1 c"
    item(command,"atlasFind").setProperty("text","")
    click(command, "atlasZoom0")
    scene=item(command,"atlasMap")
    assert scene.property("zoom")>1
    previous_x=scene.property("dx")
    start=scene.mapToScene(scene.boundingRect().center()).toPoint()
    QTest.mousePress(command,Qt.LeftButton,Qt.NoModifier,start)
    QTest.mouseMove(command,start+QPointF(50,20).toPoint())
    QTest.mouseRelease(command,Qt.LeftButton,Qt.NoModifier,start+QPointF(50,20).toPoint())
    assert scene.property("dx")>previous_x
    click(command, "atlasZoom2")
    assert scene.property("zoom")==1 and scene.property("dx")==0
    click(command,"atlasFilter_moon")
    snap(command,"atlas-tree")
    click(command,"atlasBody16")
    assert item(command,"atlasTitle").property("text")=="B 1 c"
    click(command,"atlasParent")
    assert item(command,"atlasTitle").property("text")=="B 1"
    click(command,"atlasInfo")
    snap(command,"atlas-system")
    click(command,"stationSearchTab")
    click(command, "stationSort_arrival_ls")
    assert "ЗВЕЗДЕ" in item(command,"stationCriterion0").property("text")
    click(command, "stationSort_distance_ly")
    click(command, "copySystem")
    assert panel.actions[-1] == (0, "system")
    click(command, "stationGuide")
    click(command, "confirmStation")
    assert panel.actions[-1] == (0, "guide")
    panel.selectFlightSection("navigation")
    panel.selectFlightSection("encyclopedia")
    command.setProperty("availableWidth", 914)
    command.setProperty("availableHeight", 600)
    snap(command, "stations-minimum")
    for name in ("flightTab_encyclopedia","stationGuide","stationName0","stationFilters","copyStation"):
        node = item(command, name)
        bounds = node.mapRectToScene(node.boundingRect())
        assert node.isVisible() and bounds.right() <= 914 and bounds.bottom() <= 600, (name,bounds)
    for tab in ("history","favorite"):
        click(command,tab+"Tab")
        snap(command,tab+"-minimum")
        for key in ("libraryOpen","libraryRemove","libraryTitle"):
            node=item(command,key)
            bounds=node.mapRectToScene(node.boundingRect())
            assert node.isVisible() and bounds.right()<=914 and bounds.bottom()<=600,(key,bounds)
    click(command,"atlasTab")
    item(command,"atlasFind").setProperty("text","B 1 c")
    snap(command,"atlas-minimum")
    for name in ("atlasInput","atlasOpen","atlasHere","atlasTree","atlasFilter_moon","atlasInfo","atlasTitle"):
        bounds = item(command, name, bounds=True)
        assert bounds.right()<=914 and bounds.bottom()<=600, (name,bounds)
    observed=item(command,"atlasObservation")
    assert "2026-12-10" in observed.property("text")
    assert observed.mapRectToScene(observed.boundingRect()).bottom()<=535
    click(command,"stationSearchTab")
    click(command,"preset_ship")
    item(command,"shipName").setProperty("text","Python")
    snap(command,"ship-picker")
    click(command,"shipOption_python_nx")
    assert panel.actions[-1][1]["ship"]=="Python Mk II"
    page=panel.station_panel.data["page"]
    saved=copy.deepcopy(page["items"])
    for row in page["items"]:
        recent=row["eligibility"]=="eligible"
        row.update(matched_ship={"name":"Python Mk II","ed_symbol":"Python_NX"},trader=None,services=["shipyard"],
            shipyard_updated_at="2026-12-12T14:42:00Z" if recent else None,reasons=[] if recent else ["shipyard_unknown"])
    panel.station_panel.changed.emit()
    snap(command,"shipyard-minimum")
    assert "2026-12-12" in item(command,"shipObservation").property("text")
    command.setProperty("availableWidth",1651)
    command.setProperty("availableHeight",886)
    snap(command,"shipyard")
    page["items"]=saved
    click(command,"preset_raw")
    command.setProperty("availableWidth",914)
    command.setProperty("availableHeight",600)
    QTest.qWait(100)
    click(command, "stationFilters")
    snap(command, "stations-filters")
    click(command, "applyFilters")
    assert panel.actions[-1][0] == "stations", panel.actions[-1]
    click(command, "preset_encoded")
    assert panel.actions[-1][1]["trader"] == "encoded"
    click(command, "preset_equipment")
    item(command, "moduleName").setProperty("text", "форсажем")
    snap(command, "module-filter-minimum")
    click(command, "moduleOption_Frame Shift Drive_SCO")
    click(command, "moduleClass6")
    click(command, "moduleRatingA")
    click(command, "applyModule")
    query = panel.actions[-1][1]
    assert query["module"] == {"name":"Frame Shift Drive","class":6,"rating":"A","variant":"SCO"}, query
    assert not query["trader"] and not query["services"]
    page = panel.station_panel.data["page"]
    original = copy.deepcopy(page["items"])
    for row in page["items"]:
        recent = row["eligibility"] == "eligible"
        row.update(matched_module=query["module"], trader=None, services=["outfitting","repair","refuel"],
                   reasons=[] if recent else ["outfitting_stale"],
                   outfitting_updated_at="2026-12-10T15:25:00Z" if recent else "2026-11-01T15:25:00Z")
    panel.station_panel.changed.emit()
    snap(command, "module-minimum")
    assert "2026-12-10" in item(command,"moduleObservation").property("text")
    command.setProperty("availableWidth",1651)
    command.setProperty("availableHeight",886)
    snap(command, "module-results")
    command.setProperty("availableWidth",914)
    command.setProperty("availableHeight",600)
    page.update(items=page["items"][3:],total=2)
    panel.station_panel.changed.emit()
    snap(command, "module-stale")
    assert not item(command, "stationGuide").isEnabled()
    page.update(items=original,total=len(original))
    click(command, "preset_encoded")
    panel.station_panel.data["page"]["items"][0].update(
        name="Technical Research and Industrial Logistics Orbital " * 2,
        system="Synuefe Synthetic Long Name AB-C d123-45", reasons=["check_date"],
        eligibility="unverified", freshness="stale")
    panel.station_panel.changed.emit()
    snap(command, "stations-stale")
    assert not item(command, "stationGuide").isEnabled()
    panel.station_panel.data["page"].update(items=[],total=0,provider="timeout",source="Journal")
    panel.station_panel.changed.emit()
    snap(command,"stations-timeout")
    command.setProperty("availableWidth",1651)
    command.setProperty("availableHeight",886)
    QTest.qWait(100)
    click(command, "flightTab_missions")
    assert panel.ui["section"] == "missions"
    snap(command, "missions-handoff")
    click(command, "flightTab_navigation")
    assert panel.ui["selected_node"] == "procyon" and panel.ui["zoom"] == 1.0
    command.setProperty("availableWidth", 960)
    command.setProperty("availableHeight", 720)
    snap(command, "minimum")
    click(command, "flightDetailsToggle")
    assert item(command, "flightRouteSteps").isVisible()
    snap(command, "minimum-steps")
    click(command, "flightDetailsToggle")
    assert item(command, "flightRouteMap").isVisible()
    assert panel.ui["selected_node"] == "procyon"
    command.setProperty("availableHeight", 600)
    snap(command, "short-window")
    command.setProperty("availableWidth", 1320)
    command.setProperty("availableHeight", 740)
    command.setProperty("contentScale", 1.5)
    snap(command, "scale-150")
    viewport = item(command, "flightNavigationViewport")
    assert viewport.property("contentHeight") > viewport.height()
    viewport.setProperty("contentY", viewport.property("contentHeight") - viewport.height())
    snap(command, "scale-150-scrolled")
    command.setProperty("contentScale", 1.0)
    viewport.setProperty("contentY", 0)
    command.setProperty("sourceExpanded", True)
    snap(command, "sources")
    command.setProperty("sourceExpanded", False)
    panel.view = copy.deepcopy(panel.view)
    panel.view["route"]["destination"] = "Длинное название конечной системы для проверки обрезки и переноса"
    panel.view["primary"]["instrument"]["destination"] = panel.view["route"]["destination"]
    panel.flightChanged.emit()
    snap(command, "long-names")
    snap(hud, "hud-long-name")
    panel.view = fixture_state()
    panel.view.update(active=False, status="last_known", reason_text="Данные игры устарели. Показан последний известный маршрут.")
    panel.flightChanged.emit()
    snap(command, "last-known")
    panel.view = fixture_state()
    panel.view["route"] = None
    panel.view["primary"] = None
    panel.flightChanged.emit()
    snap(command, "no-route")
    panel.view = fixture_state()
    panel.view["system"] = "Epsilon Eridani"
    panel.view["route"].update(status="arrived", remaining_jumps=0, jump_index=5, next_system=None, remaining_route_ly=0, flown_ly=45.1, direct_to_destination_ly=0)
    for node in panel.view["route"]["nodes"]:
        node.update(current=node["final"], next=False, state="current" if node["final"] else "visited")
    panel.view["primary"]["instrument"].update(value="0", unit="прыжков", state="Прибытие подтверждено", tone="success")
    panel.flightChanged.emit()
    snap(command, "arrived")
    snap(hud, "hud-arrived")
    # The revised journey has no Entry or mouse activation. The compact hint is
    # part of the same fully passive HUD; native pass-through is tested on Win32.
    snap(hud, "hint")
    assert hud.flags() & Qt.WindowTransparentForInput
    assert hud.flags() & Qt.WindowDoesNotAcceptFocus
    assert item(hud, "flightHotkeyHint").property("text") == "Ctrl+F10"
    before_actions = list(panel.actions)
    QTest.mouseClick(hud, Qt.LeftButton, Qt.NoModifier, QPoint(30, 20))
    assert panel.actions == before_actions
    panel.active_hotkey = "Ctrl+Shift+F9"
    panel.flightHotkeyActiveChanged.emit()
    snap(hud, "hint-custom-hotkey")
    assert item(hud, "flightHotkeyHint").property("text") == "Ctrl+Shift+F9"
    panel.active_hotkey = ""
    panel.flightHotkeyActiveChanged.emit()
    snap(hud, "hint-hotkey-unavailable")
    assert item(hud, "flightHotkeyHint").property("text") == "Сочетание недоступно"
    panel.active_hotkey = "Ctrl+F10"
    panel.flightHotkeyActiveChanged.emit()

    command.requestActivate()
    QTest.qWait(30)
    QTest.keyClick(command, Qt.Key_Escape)
    assert panel.actions[-1] == "cancel_command", (panel.actions, command.isActive(), messages)
    from marvin.ui.flight_state import FlightState
    before = panel.view
    target = dict(target_id="fixture", system="Epsilon Eridani", name="Example Terminal",
                  system_address="42", market_id="51", clipboard="copied")
    for status in ("awaiting_route", "en_route", "docked"):
        flight = fixture_state()
        if status != "en_route":
            flight.update(route=None, primary=None)
        else:
            flight["primary"]["semantic_key"] = "navigation/test"
            flight["route"]["destination_address"] = "42"
        flight["guidance"] = dict(target=target,status=status)
        presentation = FlightState()
        presentation.accept(flight, now=100)
        panel.view = presentation.view(now=101)
        panel.flightChanged.emit()
        if status == "awaiting_route":
            panel.view["guide_confirmation"] = True
            panel.flightChanged.emit()
            panel.selectFlightSection("navigation")
            snap(command, "station-confirmed")
        for width in (557, 320):
            hud.setProperty("availableWidth", width)
            snap(hud, f"station-{status}-{width}")
            assert "Example Terminal" in item(hud,"flightHudTitle").property("text")
            assert not item(hud,"flightHudHero").property("truncated")
        hud.hide()
    panel.view = before
    panel.flightChanged.emit()
    # HUD-A: real card builders, the same inputs as the approved comparisons.
    from marvin.edgpt.live_cards import activity_card, mission_card
    material = activity_card(dict(section="inventory", action="MaterialCollected",
                                  details=dict(container="materials", item="iron", delta=2, count=2)))
    mission = mission_card(dict(LocalisedName="Delivery", objective_progress=dict(
        unit="items", confirmed=1, required=3, remaining=2)), "CargoDepot")
    combat = activity_card(dict(section="combat", action="Bounty", details=dict(
        TotalReward=200, VictimFaction="Raiders", Target="cobra", candidate_missions=[{}])))
    for name, card, hero, readings in (
        ("material", material, "+2", ["2 ед."]),
        ("delivery", mission, "1 / 3", ["Груз зачтён"]),
        ("bounty", combat, "200", ["Cobra", "Raiders"]),
    ):
        panel.view = dict(panel.view, primary=card.view())
        panel.flightChanged.emit()
        for width in (557, 320):
            hud.setProperty("availableWidth", width)
            snap(hud, f"hud-{name}-{width}")
            value = item(hud, "flightHudHero")
            assert value.property("text") == hero and not value.property("truncated")
            for index, expected in enumerate(readings):
                reading = item(hud, f"flightHudReading{index}")
                assert reading.isVisible() and reading.property("text") == expected
                assert not reading.property("truncated")
                assert reading.mapToScene(QPointF(0, 0)).x() >= value.mapToScene(QPointF(value.width(), 0)).x()
    hud.setProperty("availableWidth", 552)
    # Finite motion frames of the actual component; no demo-only rendering path.
    command.hide()
    panel.prefs = dict(panel.prefs, animations=True)
    panel.preferencesChanged.emit()
    panel.view = fixture_state()
    panel.flightChanged.emit()
    motion = []
    motion_started = time.perf_counter()
    motion_frames = frame_swaps["FlightCommand"]
    command.show()
    for index in range(7):
        QTest.qWait(70)
        motion.append({"elapsed_ms": round((time.perf_counter() - motion_started) * 1000, 3),
                       "exposure": command.property("exposure"),
                       "observed_frame_swaps": frame_swaps["FlightCommand"] - motion_frames})
        assert command.grabWindow().save(str(output / f"{profile}-motion-{index}.png"))
        motion[-1]["screenshot_complete_ms"] = round((time.perf_counter() - motion_started) * 1000, 3)
    QTest.qWait(80)
    assert command.property("exposure") == 1.0
    settled = frame_swaps["FlightCommand"]
    QTest.qWait(120)
    settled_swaps = frame_swaps["FlightCommand"] - settled
    assert settled_swaps == 0, "Completed reveal keeps requesting frames"
    hud.hide()
    hud.show()
    QTest.qWait(90)
    assert 0 < hud.property("exposure") < 1
    assert hud.grabWindow().save(str(output / f"{profile}-hud-in.png"))
    QTest.qWait(300)
    hud.setProperty("retiring", True)
    QTest.qWait(120)
    assert hud.isVisible() and 0 < hud.property("exposure") < 1
    assert hud.grabWindow().save(str(output / f"{profile}-hud-out.png"))
    QTest.qWait(160)
    assert not hud.isVisible()
    # A synthetic P0 must stop the exit transition immediately, even during
    # a palette change. This verifies presentation, not a new risk detector.
    hud.setProperty("retiring", False)
    hud.show()
    QTest.qWait(350)
    hud.setProperty("retiring", True)
    QTest.qWait(40)
    panel.prefs = dict(panel.prefs, assistant="covas" if profile == "marvin" else "marvin")
    panel.preferencesChanged.emit()
    panel.view = dict(panel.view, primary=dict(level=0, category="warnings", category_name="Предупреждения",
        title="Опасный перегрев", instrument=dict(kind="heat", glyph="shield", tone="danger",
                                                 value="Риск", state="Снизьте тепловую нагрузку")))
    panel.flightChanged.emit()
    hud.setProperty("retiring", False)
    assert hud.isVisible() and hud.property("exposure") == 1.0
    assert item(hud, "flightHudHero").property("text") == "Риск"
    snap(hud, "hud-critical-during-transition")
    for window in windows.values():
        window.hide()
    # Force processing after hide: there are no perpetual timers or animations in the flight views.
    QTest.qWait(50)
    hidden = dict(frame_swaps)
    QTest.qWait(120)
    assert frame_swaps == hidden, "Hidden flight views keep requesting frames"
    failures = [message for message in messages if any(word in message for word in ("Error", "Unable", "Binding loop", "Cannot assign", "ReferenceError", "TypeError"))]
    result = {"profile": profile, "qml": "real Qt Quick", "facts": "synthetic fixture only", "timings": timings,
              "checks": ["create", "X3 stops, sale, archive, resume, cancel, finish and start", "local species, next frame, zoom, refresh and reset", "HUD-A readings at 557 and 320", "P0 during transition", "route viewport excludes toolbar at zoom 1/3 and normal/minimum size", "zoom", "stable selection", "section round trip", "minimum", "short window", "150% scroll", "source disclosure", "unknown", "arrived", "passive instrument and registered-hotkey hint", "escape", "finite motion", "no hidden frame swaps"],
              "animation": {"samples": motion, "settled_frame_swaps": settled_swaps,
                            "hidden_frame_swaps": {name: frame_swaps[name] - hidden[name] for name in windows},
                            "measurement": "observed Qt frameSwapped callbacks; grabWindow snapshots can request frames; not compositor or game FPS"},
              "messages": messages}
    (output / f"{profile}-qml.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for window, callback in frame_callbacks:
        window.frameSwapped.disconnect(callback)
    engine.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qInstallMessageHandler(old_handler)
    if failures:
        raise AssertionError(failures)
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=["marvin", "covas"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    import os
    import subprocess
    import sys
    import tempfile
    for scale in ("1", "1.25", "1.5"):
        folder = args.output / "terminal"
        if scale != "1":
            folder /= "dpi-" + scale
        subprocess.run([sys.executable, str(Path(__file__).with_name("terminal_frames.py")), args.profile, str(folder)],
                       env=os.environ | {"QT_SCALE_FACTOR":scale}, check=True, timeout=70)
    def measure_stream(scenario):
        with tempfile.TemporaryDirectory() as profile:
            data = subprocess.check_output(
                [sys.executable, str(Path(__file__).with_name("test_flight_host.py")), scenario, args.profile, profile],
                timeout=35)
            return json.loads(data)

    stream = measure_stream("stream")
    stream["scheduled"] = measure_stream("scheduled")
    (args.output / "terminal" / f"{args.profile}-stream.json").write_text(json.dumps(stream), encoding="utf-8")
    capture(args.profile, args.output)

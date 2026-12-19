"""Isolated benchmark. Run with PYTHONPATH=src:tests and a fixed Qt backend."""
import asyncio
import cProfile
import gc
import json
import pstats
import subprocess
import statistics
import sys
import time
from pathlib import Path

import httpx
import psutil
from PySide6.QtCore import QUrl, QObject, QEvent, QCoreApplication, Qt, QPoint
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from covas_visual import FlightFixture, item
from test_edgpt_cockpit import Flight
from test_edgpt_stations import response, SOL
from marvin.edgpt.galaxy import GalaxySearch
from marvin.edgpt.stations import StationFilter

clock = time.perf_counter
proc = psutil.Process()
stats = {}
def rss():
    return proc.memory_info().rss / 1048576

def measure(name, values):
    stats[name] = dict(n=len(values), cold=round(values[0], 3),
                       median=round(statistics.median(values[1:]), 3),
                       p95=round(sorted(values[1:])[int((len(values)-2)*.95)], 3))

def ui():
    app = QApplication([])
    fixture = FlightFixture("marvin")
    engine = QQmlApplicationEngine()
    from covas_visual import bind_terminal
    terminal = bind_terminal(engine, fixture)
    engine.rootContext().setContextProperty("panel", fixture)
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(Path("src/marvin/ui/qml/FlightCommand.qml").resolve())))
    win = component.create()
    assert win, component.errors()
    QObject.setParent(win, engine)
    win.setProperty("availableWidth", 1651)
    win.setProperty("availableHeight", 886)
    win.show()
    QTest.qWait(120)
    def frame():
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        app.processEvents()
        assert not win.grabWindow().isNull()
    times = []
    for i in range(31):
        if i == 6:
            gc.collect()
            before = rss()
        start = clock()
        fixture.selectFlightSection("encyclopedia")
        frame()
        times.append((clock()-start)*1000)
        assert item(win,"stationName0").property("text") == "Broglie Terminal"
        QTest.qWait(12)
        if i!=30:
            fixture.selectFlightSection("missions")
            QTest.qWait(12)
            frame()
    measure("open_ms", times)
    gc.collect()
    stats["rss_25_tabs_mib"] = round(rss()-before,3)
    stats["ui_rss_mib"] = round(rss(),2)
    if "--x1" in sys.argv or "--x2" in sys.argv:
        from test_edgpt_science import example
        live = Flight()
        try:
            live.setUp()
            live.append(*example())
            if "--x2" in sys.argv:
                from test_edgpt_surface import fix
                fix(live,0,"Log")
                fix(live,600,"Sample")
                fix(live,1026.5)
            fixture.view = live.page()["flight"]
            fixture.flightChanged.emit()
        finally:
            live.doCleanups()
        samples = []
        for i in range(31):
            fixture.selectFlightSection("missions")
            frame()
            if i == 6:
                gc.collect()
                before = rss()
            start = clock()
            fixture.selectFlightSection("research")
            terminal.go("samples" if "--x2" in sys.argv else "search")
            frame()
            samples.append((clock()-start)*1000)
            assert item(win,"scienceSpecies").property("text") == "Fonticulua digitos"
            if "--x2" in sys.argv:
                assert item(win,"terminalDistance").property("text")=="426 м / 500 м" and item(win,"terminalDistance").isVisible()
        measure("science_ms", samples)
        gc.collect()
        stats["science_rss_25_mib"] = round(rss()-before, 3)
    if "--e3" in sys.argv:
        fixture.station_panel.large_system = 160
        def press(name):
            target=item(win,name)
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,target.mapToScene(target.boundingRect().center()).toPoint())
            frame()
        if "--e4" in sys.argv:
            for shelf in ("history","favorite"):
                samples=[]
                for _ in range(16):
                    start=clock()
                    press(shelf+"Tab")
                    samples.append((clock()-start)*1000)
                    assert item(win,"libraryOpen").isVisible()
                    press("stationSearchTab")
                measure(shelf+"_switch_ms",samples)
        samples=[]
        for i in range(16):
            if i==5:
                gc.collect()
                before=rss()
            start=clock()
            press("atlasTab")
            samples.append((clock()-start)*1000)
            assert item(win,"atlasTitle").property("text")=="A"
            if i<15:
                press("stationSearchTab")
        measure("atlas_switch_ms",samples)
        gc.collect()
        stats["rss_10_charts_mib"]=round(rss()-before,3)
        scene=item(win,"atlasMap")
        middle=scene.mapToScene(scene.boundingRect().center()).toPoint()
        gpu=None
        if sys.platform=="win32":
            # Hosted Windows sometimes provides only a software renderer.
            gpu=subprocess.Popen(["powershell","-NoProfile","-Command",
                fr"""$c = Get-Counter '\GPU Engine(*)\Utilization Percentage' -MaxSamples 3 -ErrorAction SilentlyContinue
                $c.CounterSamples | Where-Object {{ $_.InstanceName -like 'pid_{proc.pid}_*' }} |
                Measure-Object -Property CookedValue -Maximum | Select-Object -ExpandProperty Maximum"""],
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        for action in ("pan","zoom"):
            samples=[]
            cpu=time.process_time()
            QTest.mousePress(win,Qt.LeftButton,Qt.NoModifier,middle)
            for i in range(31):
                start=clock()
                if action=="pan":
                    QTest.mouseMove(win,middle+QPoint(-i*3,-i*6))
                else:
                    QTest.keyClick(win,Qt.Key_Plus if i%2==0 else Qt.Key_Minus)
                frame()
                samples.append((clock()-start)*1000)
            QTest.mouseRelease(win,Qt.LeftButton,Qt.NoModifier,middle+QPoint(-90,-180) if action=="pan" else middle)
            measure(action+"_ms",samples)
            stats[action+"_cpu_ms_per_frame"]=round((time.process_time()-cpu)*1000/len(samples),3)
            if action=="pan":
                assert scene.property("dy")<0
            else:
                assert scene.property("zoom")>1
        stats["gpu_engine_peak_pct"]=gpu.communicate()[0].strip() or None if gpu else None
        stats["renderer"]=str(win.rendererInterface().graphicsApi())
        if "--soak" in sys.argv:
            stats["atlas_rss_mib"]=[]
            for cycle in range(61):
                if cycle:
                    press("stationSearchTab")
                    press("atlasTab")
                if cycle%10==0:
                    QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
                    gc.collect()
                    stats["atlas_rss_mib"].append(round(rss(),2))
    win.hide()
    QTest.qWait(100)
    cpu = time.process_time()
    QTest.qWait(1000)
    stats["hidden_cpu_ms_per_second"] = round((time.process_time()-cpu)*1000,2)
    win.close()

async def delivery(g):
    """Qt timer and real commands, excluding the OS socket and the QML paint."""
    from marvin.core.ipc import StationSearch
    from marvin.ui.stations import StationPanel
    app=QCoreApplication([])
    panel=FlightFixture("marvin")
    control=StationPanel(panel)
    events=[]
    pending=[]
    def request(op,fields,callback=None,**kwargs):
        async def dispatch():
            events.append(fields["action"])
            cmd=StationSearch(op=op,panel_token="a"*64,**fields)
            result=await g.command(cmd)
            if callback:
                callback(json.loads(json.dumps(result)))
        pending.append(asyncio.create_task(dispatch()))
    panel.request=request
    async def lookup(external):
        start=clock()
        beats=[]
        control.lookup({},external)
        while control.atlas_phase=="loading" and clock()-start<30:
            app.processEvents()
            while pending and pending[0].done():
                await pending.pop(0)
            tick=clock()
            await asyncio.sleep(.005)
            beats.append((clock()-tick)*1000)
        assert control.atlas_phase=="done" and len(control.chart["items"])==160
        return (clock()-start)*1000, max(beats)
    times=[]
    for i in range(7):
        value,_=await lookup(False)
        times.append(value)
    measure("panel_160_ms",times)
    stats["local_commands"]=len(events)
    events.clear()
    if "--e4" in sys.argv:
        times=[]
        for _ in range(11):
            start=clock()
            control.search(dict(services=["repair"]),False,"")
            while control.phase=="loading" and clock()-start<5:
                app.processEvents()
                while pending and pending[0].done():
                    await pending.pop(0)
                await asyncio.sleep(.005)
            assert control.phase=="done" and control.page["total"]==125
            times.append((clock()-start)*1000)
        measure("panel_station_ms",times)
        stats["station_commands"]=len(events)
        events.clear()
    async def outage(request):
        await asyncio.sleep(.5)
        raise httpx.ReadTimeout("synthetic")
    g.configure("command")
    g.spansh.transport=httpx.MockTransport(outage)
    duration,stall=await lookup(True)
    stats["timeout_fallback_ms"]=round(duration,2)
    stats["heartbeat_max_ms"]=round(stall,2)
    stats["fallback_commands"]=len(events)


async def backend():
    f=Flight()
    f.setUp()
    try:
        g=GalaxySearch(f.module)
        events=[("Loadout",dict(Ship="anaconda",ShipID=42,Modules=[]))]
        for i in range(2500):
            location=dict(StarSystem=f"System {i}",SystemAddress=100000+i,StarPos=[i%31,i%101,i%5])
            events.append(("FSDJump",location))
            if i%20==0:
                events.append(("Docked",dict(**location,MarketID=8000000+i,StationName=f"Port {i}",DistFromStarLS=i,
                    StationType="Orbis",LandingPads={"Medium":1,"Large":2},StationServices=["Repair","Refuel"])))
                events.append(("Shipyard",dict(StarSystem=location["StarSystem"],MarketID=8000000+i,
                    PriceList=[dict(id=43,ShipType="Python_NX",ShipPrice=30000)])))
        events.append(("FSDJump",dict(StarSystem="Sol",SystemAddress=SOL,StarPos=[0,0,0])))
        for i in range(160):
            events.append(("Scan",dict(StarSystem="Sol",SystemAddress=SOL,BodyID=i,BodyName=f"Sol {i}",
                SurfaceTemperature=220+i,**(dict(StarType="G") if i<2 else
                dict(PlanetClass="Icy body",Parents=[{"Star":i%2}],SurfaceGravity=1.5,Landable=True)))))
        f.append(*events)
        stats["db_bytes"]=f.store.db.execute("pragma page_count").fetchone()[0]*f.store.db.execute("pragma page_size").fetchone()[0]
        if sys.argv[1]=="delivery":
            return await delivery(g)
        intervals=[]
        async def heartbeat():
            while True:
                start=clock()
                await asyncio.sleep(.005)
                intervals.append((clock()-start)*1000-5)
        task=asyncio.create_task(heartbeat())
        async def sample(name, fn, check):
            times=[]
            dump=[]
            cpu=time.process_time()
            start_rss=rss()
            for _ in range(21):
                start=clock()
                page=await fn()
                times.append((clock()-start)*1000)
                assert check(page)
                start=clock()
                size=len(page.model_dump_json().encode())
                dump.append((clock()-start)*1000)
            measure(name+"_ms",times)
            measure(name+"_json_ms",dump)
            stats[name+"_bytes"]=size
            stats[name+"_cpu_ms"]=round((time.process_time()-cpu)*1000,2)
            stats[name+"_rss_delta_mib"]=round(rss()-start_rss,3)
        query=StationFilter(services=["repair","refuel"])
        await sample("ports",lambda:g.search(query),lambda p:p.total==125)
        if "--e3" in sys.argv:
            from marvin.core.station_search import SystemFilter
            from marvin.edgpt import atlas
            await sample("yard",lambda:g.search(StationFilter(ship="Python Mk II")),lambda p:p.total==125)
            await sample("system",lambda:g.search(StationFilter(),system=SystemFilter(name="Sol"),limit=40),
                         lambda p:p.total==160 and len(p.items)==40)
            await sample("current",lambda:g.search(StationFilter(),system=SystemFilter(),limit=40),
                         lambda p:p.total==160)
            if "--profile" in sys.argv:
                with f.module.game.read() as (db,c):
                    scope=g.read("",None,query,"distance_ly")[1]
                    base=(c["active"],scope)
                    trace=[]
                    db.set_trace_callback(trace.append)
                    profiler=cProfile.Profile()
                    profiler.enable()
                    for _ in range(5):
                        card,=atlas.local_systems(db,base,"Sol",None)
                        atlas.local_facts(db,base,card)
                        g.read("",None,StationFilter(ship="Python Mk II"),"distance_ly",local=True)
                    profiler.disable()
                    db.set_trace_callback(None)
                    pstats.Stats(profiler,stream=sys.stderr).strip_dirs().sort_stats("tottime").print_stats(18)
                    for sql in dict.fromkeys(trace):
                        if sql.lstrip().startswith("SELECT"):
                            print(sql.splitlines()[0], [r[3] for r in db.execute("EXPLAIN QUERY PLAN "+sql)],file=sys.stderr)
        if "--e4" in sys.argv:
            from test_edgpt_stations import ipc
            pilot=f.page()["flight"]["context"]
            for bound in range(30):
                await g.command(ipc("start",pilot=pilot,remember=True,max_ls=bound))
                await g.task
                await g.command(ipc("read"))
            times=[]
            for _ in range(51):
                start=clock()
                result=await g.command(ipc("library",pilot=pilot))
                size=len(json.dumps(result).encode())
                times.append((clock()-start)*1000)
                assert len(result["items"])==30
            measure("history_ms",times)
            stats["history_bytes"]=size
        calls=[]
        async def serve(req):
            calls.append(req)
            await asyncio.sleep(.5)
            return httpx.Response(200,json=response())
        g.configure("command")
        g.spansh.transport=httpx.MockTransport(serve)
        await sample("external",lambda:g.search(StationFilter(trader="raw")),lambda p:p.source=="Spansh")
        stats["requests"]=len(calls)
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        stats["loop_delay_p95_ms"]=round(sorted(intervals)[int(.95*len(intervals))],2)
        stats["loop_delay_max_ms"]=round(max(intervals),2)
        stats["backend_rss_mib"]=round(rss(),2)
    finally:
        f.doCleanups()

if __name__=="__main__":
    if sys.argv[1]=="ui":
        ui()
    else:
        asyncio.run(backend())
    print(json.dumps(stats))

"""Plan acceptance with a real management endpoint and the existing FlightHost fixture.

Only public Journal navigation fields are replayed. A synthetic pilot, five
controlled contracts and a replacement time base keep the run independent of
any installed profile, player log, game process, or external provider.
"""
import asyncio
import json
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QMetaObject, QObject, Qt
from PySide6.QtTest import QTest

from marvin import runtime
from marvin.core import ipc
from marvin.core.config import prepare_profile
from marvin.core.storage import Store
from marvin.edgpt.collector import Collector
from marvin.edgpt.module import EDGPT
from marvin.edgpt.projections import advance, rebuild
from test_game_projections import LOGIN


@contextmanager
def endpoint(panel, module, trace):
    ready, stop = threading.Event(), threading.Event()
    panel.token = secrets.token_hex(32)
    windows = SimpleNamespace(panel_token=panel.token, is_alive=lambda: True)
    registry = SimpleNamespace(modules={"edgpt": module})

    async def serve():
        manager = runtime.Management(panel.profile, None, windows, None, registry, None)

        async def receive(cmd):
            result = await manager.handle(cmd)
            trace.append([cmd.op, getattr(cmd, "action", ""), result.get("revision")])
            return result

        server = ipc.Server(panel.profile, receive)
        server.start()
        ready.set()
        try:
            await asyncio.to_thread(stop.wait)
        finally:
            await server.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(asyncio.run, serve())
        try:
            if not ready.wait(5):
                future.result(timeout=0)
            yield
        finally:
            stop.set()
            future.result(timeout=8)


def replay(panel, directory, theme, open_command):
    prepare_profile(directory)
    with closing(Store(directory, "edgpt")) as store:
        module = EDGPT(store, None, directory / "Journal")
        module.state, module.game_running, module.available = "running", True, True
        trace = []
        with endpoint(panel, module, trace):
            run(panel, module, theme, open_command, trace)


def run(panel, module, theme, open_command, trace):
    host = panel.flight_host
    command, hud = host.command, host.hud
    root = module.source.parent
    root.mkdir()
    log = root / "Journal.plan.log"
    source = Path(__file__).parent / "fixtures" / "edgpt" / "plan-visits.json"
    visits = [row for part in json.loads(source.read_text(encoding="utf-8")) for row in part["events"]]
    jumps = {row["StarSystem"]: row for row in visits if row["event"] == "FSDJump"}
    ports = [row for row in visits if row["event"] == "Docked"]
    collector = module.collector = Collector(module.store, root)
    output = Path(os.environ.get("MARVIN_PLAN_EVIDENCE", str(panel.profile / "evidence"))) / theme
    output.mkdir(parents=True, exist_ok=True)
    evidence = dict(platform=panel.app.platformName(), theme=theme, public_events=len(visits), frames={}, ipc=trace)
    if os.name == "nt" and os.getenv("GITHUB_ACTIONS"):
        assert evidence["platform"] == "windows"
    panel.prefs = panel.prefs.model_copy(update={"gameplaySeconds": 3})
    panel.preferencesChanged.emit()

    def until(check, label, timeout=4):
        limit = time.monotonic() + timeout
        while not check():
            if time.monotonic() > limit:
                raise AssertionError((label, trace[-8:], panel.flight.ui, panel.station_panel.phase))
            time.sleep(.005)
            QTest.qWait(15)
            host.update()

    def capture(window, label):
        until(lambda: window.isVisible() and window.isExposed(), label)
        QTest.qWait(80)
        shot = window.grabWindow()
        assert not shot.isNull() and shot.save(str(output / (label + ".png")))
        evidence["frames"][label] = [shot.width(), shot.height()]

    def poll():
        previous = panel.gameplay.checked_ms
        panel.gameplay.last = 0
        panel.gameplay.poll(time.time())
        until(lambda: panel.gameplay.checked_ms != previous, "cockpit delivery")
        assert panel.flight.snapshot["active"]

    def append(*events, initial=False):
        now = datetime.now(UTC)
        with log.open("a", encoding="utf-8") as file:
            for i, record in enumerate(events):
                stamp = now - timedelta(seconds=len(events) - i) if initial else now
                print(json.dumps(dict(record, timestamp=stamp.isoformat())), file=file)
        while collector.tick(0):
            pass
        while module.store.run(advance):
            pass
        poll()

    def find(name):
        def walk(node):
            if node.objectName() == name:
                return node
            for child in node.childItems():
                if item := walk(child):
                    return item
        return walk(command.contentItem())

    def click(name):
        until(lambda: (obj := find(name)) and obj.isVisible() and obj.isEnabled(), name)
        button = find(name)
        # Native Quick Controls click works for a delegate below the viewport
        # without sending desktop input to whatever is behind the test window.
        assert QMetaObject.invokeMethod(button, "click", Qt.ConnectionType.DirectConnection)
        QTest.qWait(30)

    def plan_ready():
        page = command.findChild(QObject, "courierPlan")
        return page and not page.property("busy") and not page.property("error")

    def overview():
        reply = []
        panel.request("edgpt_plan", {"action": "overview"}, reply.append, key="plan-probe", trusted=True)
        until(lambda: reply, "read plan")
        return reply[0]

    def expect_notice(caption):
        def matching():
            primary = panel.flight.view().get("primary") or {}
            return primary.get("plan_key") and primary["instrument"]["caption"] == caption
        until(matching, caption)
        return panel.flight.view()["primary"]

    seed = [dict(fields, event=event) for event, fields in LOGIN]
    append(*seed, dict(event="Loadout", Ship="python", ShipID=42, Modules=[]), *visits, initial=True)
    assert not panel.flight.view()["primary"]
    deadline = datetime.now(UTC) + timedelta(minutes=12)
    tasks = []
    for i, index in enumerate((0, 0, 4, 1, 2)):
        port = ports[index]
        task = dict(event="MissionAccepted", MissionID=4101 + i, Name="Mission_Courier_Expansion",
                    DestinationSystem=port["StarSystem"], DestinationStation=port["StationName"],
                    Expiry=(deadline + timedelta(minutes=i * 20)).isoformat())
        if i < 4:
            task["Reward"] = 120000 + 15000 * i
        tasks.append(task)
    append(*tasks)
    open_command()
    panel.selectFlightSection("missions")
    until(plan_ready, "missions")
    for task in tasks:
        click("chooseContract" + str(task["MissionID"]))
    click("planConfirm")
    until(lambda: plan_ready() and find("planConfirm").property("text") == "Принять план", "preview")
    reward = "".join(find("planReward").property("text").split())
    assert "570000CR" in reward and "4из5" in reward, reward
    assert find("planStop0").property("stop")["items"][1]["key"] == "4102"
    capture(command, "01-order")
    click("planConfirm")
    until(lambda: plan_ready() and find("planDestination") and find("planDestination").isVisible(), "activation")
    poll()
    assert overview()["current"]["key"] == "4101"
    click("planDestination")
    click("stationGuide")
    capture(command, "02-guidance")
    click("confirmStation")
    until(lambda: panel.flight.ui["section"] == "navigation", "guidance")
    station = ports[0]
    assert module.galaxy.guidance.target.market_id == str(station["MarketID"])
    assert not panel.station_panel.external
    click("flightCloseButton")
    route = [jumps[k] for k in ("Breggle", station["StarSystem"])]
    append(dict(event="NavRoute", Route=route))
    assert panel.flight.snapshot["guidance"]["status"] == "en_route"
    append(route[1])
    assert panel.flight.snapshot["guidance"]["status"] == "in_system"
    append(station)
    assert panel.flight.snapshot["guidance"]["status"] == "docked"
    # Allow the existing navigation confirmation its normal display window.
    urgent = expect_notice("ДО СРОКА · МИН:СЕК")
    assert urgent["instrument"]["readings"][0]["value"] == deadline.strftime("%H:%M:%S")
    assert overview()["current"]["key"] == "4101"
    capture(hud, "03-urgent")
    append(dict(event="MissionCompleted", MissionID=4101))
    assert overview()["current"]["key"] == "4102"
    open_command()
    panel.selectFlightSection("missions")
    until(lambda: plan_ready() and find("planStop0") and find("planStop0").property("completed") == 1, "partial")
    capture(command, "04-partial")
    click("flightCloseButton")
    new = ports[4]
    append(dict(event="MissionRedirected", MissionID=4102, OldDestinationSystem=station["StarSystem"],
                OldDestinationStation=station["StationName"], NewDestinationSystem=new["StarSystem"],
                NewDestinationStation=new["StationName"]))
    notice = expect_notice("НОВЫЙ ПОРТ")
    dial = notice["instrument"]
    assert [r["value"] for r in dial["readings"]] == [station["StarSystem"], station["StationName"]]
    assert (dial["value"], dial["unit"]) == (new["StarSystem"], new["StationName"])
    capture(hud, "05-redirect")
    open_command()
    until(lambda: plan_ready() and find("planDestination") and not find("planDestination").isVisible(), "blocked")
    capture(command, "06-review")
    click("planPause")
    click("planConfirm")
    until(lambda: plan_ready() and find("planConfirm").property("text") == "Проверить и продолжить", "pause")
    append(dict(event="MissionCompleted", MissionID=4102))
    rebuild(module.store)
    poll()
    assert not panel.flight.snapshot.get("plan_key")
    click("planConfirm")
    click("planConfirm")
    until(lambda: plan_ready() and find("planConfirm").property("text") == "Изменить план", "resume")
    result = overview()
    assert [r["key"] for r in result["rows"] if r["status"] == "done"] == ["4101", "4102"]
    assert result["current"]["key"] == "4103"
    capture(command, "07-resume")
    evidence.update(remaining=3, revision=result["revision"], first=result["current"]["key"])
    (output / "replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")

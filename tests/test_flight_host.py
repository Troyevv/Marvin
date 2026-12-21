"""Production Qt/QML flight surfaces with synthetic external boundaries.

This exercises the actual host, presentation state and QML on two logical Qt
screens, with a synthetic desktop and successful hotkey-registration result.
It does not validate Win32 registration, foreground or physical input; those
have a separate Windows driver and live game acceptance.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class FlightHostTests(unittest.TestCase):
    def test_native_surface_contracts_in_both_profiles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            screens = [
                dict(name="Primary", x=0, y=0, width=1920, height=1080,
                     logicalDpi=96, logicalBaseDpi=96, dpr=1),
                dict(name="Secondary", x=1920, y=0, width=1920, height=1080,
                     logicalDpi=96, logicalBaseDpi=96, dpr=1.5),
            ]
            (root / "screens.json").write_text(json.dumps({"screens": screens}), encoding="utf-8")

            def run(profile, scenario):
                directory = root / (profile + "-" + scenario)
                directory.mkdir()
                return subprocess.run(
                    [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), scenario, profile, str(directory)],
                    cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=35,
                    env=os.environ | {
                        "QT_QPA_PLATFORM": "offscreen:configfile=screens.json",
                        "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1",
                        "PYTHONFAULTHANDLER": "1",
                        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    },
                )

            # Offscreen profiles have independent processes and data directories.
            # Only the parent reports subtests. Keep all 24 clean launches.
            with ThreadPoolExecutor(max_workers=2) as pool:
                for scenario in ("compact", "hud_cards", "science", "stream", "scheduled", "stations", "navigation", "lifecycle", "hotkey_context", "geometry", "small_client", "answers"):
                    pair = {profile: pool.submit(run, profile, scenario) for profile in ("marvin", "covas")}
                    for profile, task in pair.items():
                        with self.subTest(profile=profile, scenario=scenario):
                            process = task.result()
                            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)


def flight_snapshot():
    from datetime import UTC, datetime
    nodes = [dict(key=f"node-{i}", name=f"Synthetic System {i}", index=i,
                  current=i == 0, next=i == 1, final=i == 19,
                  state="current" if i == 0 else "planned", star_class="K",
                  leg_ly=12.0 if i else None, x=i / 19, y=.2 + (i % 4) * .18)
             for i in range(20)]
    source = datetime.now(UTC).isoformat()
    route = dict(status="en_route", geometry_revision="geometry-1", map_mode="spatial",
                 nodes=nodes, remaining_jumps=19, total_jumps=19, jump_index=0,
                 destination=nodes[-1]["name"], next_system=nodes[1]["name"],
                 remaining_route_ly=228.0, flown_ly=0.0, route_length_ly=228.0,
                 direct_to_destination_ly=204.0, node_count=20, source_time=source,
                 progress_time=source, reason_text="")
    return dict(version=1, revision="revision-1", data_revision=1, scope="live/synthetic",
                session="synthetic-session", active=True, status="current", system=nodes[0]["name"],
                commander="Synthetic Pilot", source_time=source, route=route,
                primary=dict(id="route-1", semantic_key="navigation/synthetic", category="navigation",
                             category_name="НАВИГАЦИЯ", title=nodes[-1]["name"], current=True,
                             instrument=dict(kind="route", caption="ОСТАЛОСЬ", value="19", unit="прыжков",
                                             destination=nodes[-1]["name"], state="Маршрут подтверждён",
                                             tone="accent", nodes=nodes)))


def exercise(scenario, profile, directory):
    import faulthandler
    from copy import deepcopy
    from dataclasses import dataclass, replace
    from unittest.mock import Mock, patch
    from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QSize, Qt, qInstallMessageHandler
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from marvin.mcp.access import LocalAccess
    from marvin.ui.flight import FlightHost
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    faulthandler.dump_traceback_later(25, exit=True)
    messages = []
    previous_handler = qInstallMessageHandler(lambda kind, context, text: messages.append(text))

    @dataclass(frozen=True)
    class Target:
        hwnd: int
        pid: int
        started: int
        screen: object
        area: QRect
        physical: tuple

        @property
        def identity(self):
            return self.hwnd, self.pid, self.started

    class Desktop:
        def __init__(self):
            screen = app.screens()[0]
            self.target = Target(101, 202, 303, screen, screen.availableGeometry(), ())
            self.move(screen=screen)
            self.foreground_id = self.target.hwnd
            self.restores = []
            self.held = False

        def move(self, *, screen=None, area=None):
            screen = screen or self.target.screen
            area = area if area is not None else screen.availableGeometry()
            origin, ratio = screen.geometry().topLeft(), screen.devicePixelRatio()
            left = origin.x() + round((area.x() - origin.x()) * ratio)
            top = origin.y() + round((area.y() - origin.y()) * ratio)
            physical = (left, top, left + round(area.width() * ratio), top + round(area.height() * ratio))
            self.target = replace(self.target, screen=screen, area=QRect(area), physical=physical)

        def button_down(self):
            return self.held

        def foreground(self):
            return self.foreground_id

        def same_process(self, target):
            return self.target is not None and target.identity == self.target.identity

        def game(self, hwnd=None):
            if self.target is None:
                return None
            return self.target if (hwnd or self.foreground_id) == self.target.hwnd else None

        def restore(self, target, command):
            self.restores.append(target.identity if target else None)
            # Model the desktop API's identity check, not Win32 execution.
            if self.target and target and self.target.identity == target.identity and self.foreground_id == int(command.winId()):
                self.foreground_id = target.hwnd
                return True
            return False

    desktop = Desktop()

    def fixture_host(panel):
        host = FlightHost(panel, desktop=desktop)
        # Offscreen cannot register a Windows hotkey. This geometry fixture
        # models a successful registration, as the Qt performance driver does.
        # Keep the actual host sync/layout/toggle and all QML bindings intact.
        host.active_hotkey = host.hotkey_value = panel.prefs.gameplayHotkey
        host.hotkey_error = ""
        host._settings_hotkey = panel.prefs.gameplayHotkey
        return host

    with patch("marvin.ui.panel.FlightHost", fixture_host), patch.object(RuntimePanel, "tick", lambda self: None):
        from marvin.core.flight_feed import FlightFeed
        import multiprocessing
        channel = FlightFeed(multiprocessing.get_context("spawn")) if scenario in ("stream", "scheduled") else None
        panel = RuntimePanel(Mock(), LocalAccess(), directory, Mock(), Mock(), "", flight_feed=channel)
    panel.timer.stop()
    panel.prefs = panel.prefs.model_copy(update={"assistant": profile, "animations": False})
    panel.apply_identity()
    panel.preferencesChanged.emit()
    panel.snapshot = {"modules": [{"name": "edgpt", "collecting": True, "state": "running"}]}
    host = panel.flight_host
    hud, command = host.hud, host.command
    # The fake desktop models successful native activation when a focusable
    # Command is shown. Qt offscreen has no Windows foreground owner; native
    # activation and restore themselves belong to the Windows driver.
    command.visibleChanged.connect(lambda: setattr(desktop, "foreground_id", int(command.winId()))
                                   if command.isVisible() and not command.property("_q_showWithoutActivating") else None)
    panel.window.hide()
    QTest.qWait(50)

    def settle():
        QTest.qWait(35)

    def feed(value):
        panel.flight.accept(value)
        host.update()
        settle()
        host.sync()

    def find(window, name):
        item = window.findChild(QObject, name)
        assert item is not None, "Missing production QML item: " + name
        return item

    def click(window, name):
        item = find(window, name)
        assert item.isVisible() and item.isEnabled(), name
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)

    def open_by_toggle():
        # The native WM_HOTKEY/release path has its own real Windows driver.
        assert host.toggle(), "Live game context did not admit Command"
        settle()
        host.sync()
        assert command.isVisible(), "Context-scoped toggle did not open Command"
        assert not hud.isVisible(), "Two flight surfaces overlap"

    def within(window, area):
        assert window.width() > 0 and window.height() > 0
        assert area.contains(window.geometry()), (window.objectName(), window.geometry(), area)

    def no_flight_windows():
        assert not any(window.isVisible() for window in (hud, command, host.field))

    try:
        for name in ("flightHudWindow", "flightCommandWindow"):
            assert isinstance(panel.window.findChild(QQuickWindow, name), QQuickWindow)
        assert panel.window.findChild(QQuickWindow, "flightEntryWindow") is None
        assert hud.flags() & Qt.WindowType.WindowTransparentForInput
        assert hud.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert not command.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
        value = flight_snapshot()

        if scenario == "plan":
            from plan_replay import replay
            replay(panel, directory, profile, open_by_toggle)
        elif scenario == "compact":
            value.update(route=None, primary=None)
            desktop.held = True
            feed(value)
            no_flight_windows()
            assert host.active_hotkey == panel.prefs.gameplayHotkey
            desktop.target = replace(desktop.target, area=desktop.target.area.translated(15, 0))
            host.sync()
            no_flight_windows()
            desktop.held = False
            open_by_toggle()
            assert panel.flight.ui["section"] == "navigation"
            panel.flight.navigation_until = 0
            host.update()
            assert command.isVisible() and not hud.isVisible()
            click(command, "flightCloseButton")
            settle()
            no_flight_windows()
            assert desktop.restores == [(101, 202, 303)]
            feed(dict(value, active=False, revision="inactive", data_revision=2))
            no_flight_windows()

        elif scenario == "hud_cards":
            from test_edgpt_cockpit import Flight
            from datetime import timedelta
            clock = Flight()
            try:
                clock.setUp()
                def deliver(*events):
                    if events:
                        clock.append(*events)
                    result = clock.page(dashboard=False)
                    panel.request = lambda op, fields, accept, **kw: accept(result)
                    with patch("time.time", return_value=clock.clock.timestamp()):
                        panel.gameplay.poll(clock.clock.timestamp())
                        settle()
                    return result

                deliver(("NavRoute", {"Route": clock.route_stops()}))
                assert hud.isVisible() and find(hud, "flightHudHero").property("text") == "7"
                event = ("MaterialCollected", {"Name": "iron", "Count": 2})
                page = deliver(("Materials", {"Raw": [], "Encoded": [], "Manufactured": []}), event)
                key = page["cards"][0]["id"]
                assert panel.flight.transients[key].shown is None
                clock.clock += timedelta(seconds=6)
                deliver()
                assert hud.isVisible() and hud.isExposed()
                assert find(hud, "flightHudHero").property("text") == "+2"
                assert panel.flight.transients[key].shown == clock.clock.timestamp()
                assert hud.property("readings").toVariant()[0]["value"] == "2 ед."
                assert desktop.foreground_id == desktop.target.hwnd and not desktop.restores
                desktop.foreground_id = 999
                host.sync()
                no_flight_windows()
                desktop.foreground_id = 101
                host.sync()
                no_flight_windows()
                assert not panel.flight.transients
                for setting in ("gameplayQuiet", "dnd"):
                    deliver(event)
                    assert hud.isVisible()
                    panel.prefs = panel.prefs.model_copy(update={setting: True})
                    panel.preferencesChanged.emit()
                    no_flight_windows()
                    muted = deliver(event)
                    panel.prefs = panel.prefs.model_copy(update={setting: False})
                    panel.preferencesChanged.emit()
                    panel.gameplay.enqueue(muted["cards"])
                    host.update()
                    no_flight_windows()
                for mission, screen in enumerate(app.screens(), 11):
                    desktop.move(screen=screen, area=QRect(screen.geometry().topLeft(), QSize(914, 600)))
                    deliver(("MissionAccepted", {"MissionID": mission, "LocalisedName": "Доставка груза " * 6}),
                            ("CargoDepot", {"MissionID": mission, "ItemsDelivered": 1, "TotalItemsToDeliver": 3}))
                    assert hud.width() == 320
                    assert find(hud, "flightHudHero").property("text") == "1 / 3"
                    within(hud, desktop.target.area)
                    deliver(("Bounty", {"Target": "cobra", "VictimFaction": "Raiders", "TotalReward": 200}))
                    # An active P2 is not supplanted by a lower-priority P3.
                    assert find(hud, "flightHudHero").property("text") == "1 / 3"
                    clock.clock += timedelta(seconds=6)
                    deliver(("Bounty", {"Target": "cobra", "VictimFaction": "Raiders", "TotalReward": 200}))
                    assert find(hud, "flightHudHero").property("text") == "200"
                    assert [r["value"] for r in hud.property("readings").toVariant()] == ["Cobra", "Raiders"]
                    within(hud, desktop.target.area)
                assert desktop.foreground_id == desktop.target.hwnd and not desktop.restores
            finally:
                clock.doCleanups()

        elif scenario in ("stream", "scheduled"):
            from terminal_stream import stream
            stream(panel, feed, scheduled=scenario == "scheduled")

        elif scenario == "science":
            from test_edgpt_science import cockpit, example
            sample = cockpit.Flight()
            try:
                sample.setUp()
                from marvin.ui.terminal import prepare

                def terminal_page(fields, accept):
                    page = sample.tracker.read(sample.cmd.model_copy(update=fields), sample.clock)
                    if fields["view"] == "signals":
                        prepare(page["rows"])
                    accept(page)
                panel.terminal.fetch = terminal_page
                sample.append(*example())
                reply = sample.page()
                feed(reply["flight"])
                panel.gameplay.enqueue(reply["cards"])
                host.update()
                settle()
                assert hud.isVisible()
                open_by_toggle()
                panel.selectFlightSection("research")
                settle()
                click(command, "terminalTrack")
                settle()
                assert panel.flight.ui["science_body"] == "2"
                assert host.toggle()
                settle()
                assert hud.isVisible(), panel.flight.view()["primary"]
                assert panel.flight.view()["primary"].get("selected_body") == "2"
                assert "B 1 c" in find(hud, "flightHudTitle").property("text")
                assert desktop.foreground_id == desktop.target.hwnd
                from test_edgpt_surface import fix
                fix(sample, 0, "Log")
                packet = sample.page()
                feed(packet["flight"])
                panel.gameplay.enqueue(packet["cards"])
                host.update()
                settle()
                field = host.field
                assert field.isVisible() and not hud.isVisible() and desktop.foreground_id == desktop.target.hwnd
                assert field.flags() & Qt.WindowType.WindowTransparentForInput
                assert field.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
                assert "Fonticulua digitos" in find(field, "terminalHudSpecies").property("text")
                fix(sample, 412.5)
                feed(sample.page()["flight"])
                assert find(field,"terminalHudMeasure").property("text") == "412"
                assert find(field,"terminalHudRemaining").property("text") == "88 м"
                from datetime import UTC, datetime
                scope, session = panel.flight.scope
                panel.flight.admit([dict(scope=scope, session=session, title="Проверка предупреждения",
                    category="warnings", level=0, live=True, semantic_key="fixture-warning",
                    effective_at=datetime.now(UTC).isoformat(),
                    instrument=dict(kind="scan", value="1", caption="ВНИМАНИЕ", state="Тест"))], duration=5)
                host.update()
                settle()
                assert field.isVisible() and hud.isVisible()
                assert not field.geometry().intersects(hud.geometry())
                panel.flight.suppress("fixture warning ended")
                host.update()
                for screen in app.screens():
                    desktop.move(screen=screen)
                    host.sync()
                    settle()
                    assert field.screen() == screen and field.isVisible()
                    within(field, desktop.target.area)
                desktop.move(screen=app.screens()[0])
                host.sync()
                panel.prefs = panel.prefs.model_copy(update={"exoSound": True})
                # Simulate several crossings of the same threshold without
                # advancing the journal clock into the future.
                reading = panel.terminal.packet
                with patch.object(panel.app, "beep") as beep:
                    for _ in range(2):
                        panel.terminal.apply_reading(dict(reading, nearest_m=500, ready=True,
                                                          fraction=1, remaining_m=0))
                        panel.terminal.apply_reading(reading)
                    beep.assert_called_once()
                fix(sample, 500, Flags=0)
                feed(sample.page()["flight"])
                assert field.isVisible() and not panel.terminal.packet["ready"]
                assert panel.terminal.packet["last"]["value"] == 412
                snapshot = sample.page()["flight"]
                feed(dict(snapshot, active=False, reason="source_unavailable"))
                assert field.isVisible() and panel.terminal.packet["ready"] is None
                panel.flight.disconnect()
                host.update()
                assert not field.isVisible()
                feed(snapshot)
                assert field.isVisible()
                open_by_toggle()
                panel.selectFlightSection("research")
                settle()
                assert not field.isVisible()
                click(command,"terminalSamples")
                settle()
                assert find(command, "terminalSampleCount").property("text") == "1 / 3"
                assert find(command, "terminalSampleCount").isVisible()
                assert host.toggle()
                settle()
                sample.append(("FSDJump",dict(SystemAddress=2,StarSystem="Another")))
                feed(sample.page()["flight"])
                assert not field.isVisible()
                assert "science_body" not in panel.flight.ui
                no_flight_windows()
            finally:
                sample.doCleanups()

        elif scenario == "stations":
            from marvin.core.ipc import StationSearch
            from test_edgpt_stations import BIG, OFFER, Stations
            import asyncio

            sample = Stations()
            with asyncio.Runner() as runner:
                # This IsolatedAsyncioTestCase is reused outside TestCase.run().
                # Its cleanup dispatcher requires the owning runner even for
                # synchronous callbacks; otherwise doCleanups records an error
                # instead of closing the nested Flight store and temp profile.
                sample._asyncioRunner = runner
                try:
                    sample.setUp()
                    def request(op, fields, callback=None, **kw):
                        if op == "edgpt_plan":
                            from PySide6.QtCore import QTimer
                            assert kw["trusted"]
                            reply = sample.f.plan(**fields)
                            QTimer.singleShot(0, lambda: callback(reply))
                            return
                        assert op == "edgpt_station_search" and kw["trusted"]
                        cmd = StationSearch(op=op, panel_token="a"*64, **fields)
                        reply = runner.run(sample.g.command(cmd))
                        if cmd.action in ("start","verify"):
                            runner.run(asyncio.wait_for(sample.g.task, 2))
                        if callback:
                            callback(reply)
                    panel.request = request
                    sample.f.append(("Loadout", {"Ship":"python_nx","ShipID":73,"Modules":[]}))
                    sample.f.append(("Outfitting", dict(MarketID=BIG, StarSystem="Star 0", StationName="Station 0",
                        Items=[{"id":42,"Name":OFFER["ed_symbol"]}])))
                    sample.f.append(("Shipyard", dict(MarketID=BIG, StarSystem="Star 0", StationName="Station 0",
                        PriceList=[{"id":1,"ShipType":"Python_NX","ShipPrice":1000}])))
                    sample.f.append(*[("Scan",dict(StarSystem="Sol",SystemAddress=10477373803,BodyID=i,
                        BodyName=f"Sol {i}",StarType="G")) for i in range(43)])
                    value = sample.f.page()["flight"]
                    assert not value.get("route")
                    feed(value)
                    open_by_toggle()
                    panel.selectFlightSection("encyclopedia")
                    settle()
                    QTest.qWait(240)
                    assert panel.stations.phase == "done", (panel.stations.phase, messages[-4:])
                    assert find(command, "stationHull").property("text") == "Python Mk II · M"
                    assert not sample.calls
                    click(command, "preset_equipment")
                    settle()
                    find(command,"moduleName").setProperty("text","форсажем")
                    settle()
                    from covas_visual import click as click_delegate
                    click_delegate(command,"moduleOption_Frame Shift Drive_SCO")
                    click_delegate(command,"moduleClass6")
                    click_delegate(command,"moduleRatingA")
                    click(command,"applyModule")
                    QTest.qWait(240)
                    offer, = panel.stations.page["items"]
                    assert offer["matched_module"]["variant"] == "SCO"
                    assert offer["market_id"] == str(BIG) and not sample.calls
                    click(command, "stationOrigin")
                    settle()
                    find(command, "manualSystem").setProperty("text","Sol")
                    click(command, "applyOrigin")
                    QTest.qWait(240)
                    assert panel.stations.page["origin"] == "Sol"
                    click(command,"atlasTab")
                    QTest.qWait(550)
                    assert panel.stations.atlas_phase=="done", (panel.stations.atlas_phase,messages[-4:])
                    assert len(panel.stations.chart["items"])==43
                    assert find(command,"atlasSystem").property("text")=="Sol"
                    click(command,"stationSearchTab")
                    # Retain the equipment handoff before exercising the yard-to-HUD path.
                    assert panel.stations.page["items"][0]["matched_module"]["variant"]=="SCO"
                    click(command, "stationGuide")
                    settle()
                    click(command, "confirmStation")
                    settle()
                    assert sample.g.guidance.target.market_id==str(BIG)
                    panel.stations.release()
                    assert sample.g.guidance.target is None
                    panel.selectFlightSection("encyclopedia")
                    settle()
                    # The page has just been recreated by Loader. Flush geometry before
                    # hit-testing, then verify both the filtered model and visual delegate.
                    assert not command.grabWindow().isNull()
                    frame=find(command,"stationSearchFrame")
                    bounds=frame.mapRectToScene(frame.boundingRect())
                    for name in ("preset_equipment","preset_ship","stationFilters"):
                        button=find(command,name)
                        rect=button.mapRectToScene(button.boundingRect())
                        assert bounds.contains(rect), (profile,name,rect,bounds)
                    click(command,"preset_ship")
                    settle()
                    box=find(command,"shipName")
                    options=find(command,"shipOptions")
                    assert box.isVisible() and options.isVisible(), (panel.stations.phase,messages[-5:])
                    box.setProperty("text","Python")
                    options.forceLayout()
                    assert not command.grabWindow().isNull()
                    assert options.property("count")==2, (box.property("text"),options.property("count"),messages[-5:])
                    from covas_visual import item as visual_item
                    for symbol in ("python","python_nx"):
                        option=visual_item(command,"shipOption_"+symbol)
                        assert option.isVisible() and option.isEnabled()
                        center=option.mapToScene(option.boundingRect().center())
                        assert options.contains(options.mapFromScene(center)), (symbol,center)
                    click_delegate(command,"shipOption_python_nx")
                    QTest.qWait(240)
                    yard,=panel.stations.page["items"]
                    assert yard["matched_ship"]["ed_symbol"]=="Python_NX" and not sample.calls
                    click(command, "saveStation")
                    click(command, "historyTab")
                    settle()
                    assert panel.stations.library["items"][0]["filters"]["ship"]=="Python Mk II"
                    click(command, "libraryOpen")
                    QTest.qWait(240)
                    assert panel.stations.filters["origin"]=="Sol" and not panel.stations.external
                    assert panel.stations.page["items"][0]["matched_ship"]["ed_symbol"]=="Python_NX"
                    click(command, "favoriteTab")
                    settle()
                    assert [row["kind"] for row in panel.stations.library["items"]]==["last","favorite"]
                    click_delegate(command,"libraryEntry1")
                    click(command, "libraryAtlas")
                    QTest.qWait(240)
                    assert panel.stations.chart["system"]["name"]=="Star 0"
                    click(command,"favoriteTab")
                    settle()
                    click_delegate(command,"libraryEntry1")
                    click(command, "libraryOpen")
                    QTest.qWait(240)
                    assert panel.stations.verifying and not sample.calls
                    assert panel.stations.page["items"][0]["matched_ship"]["ed_symbol"]=="Python_NX"
                    assert sample.g.guidance.target is None
                    click(command, "copyStation")
                    assert app.clipboard().text() == "Station 0"
                    click(command, "stationGuide")
                    settle()
                    guide = sample.g.guidance
                    assert guide.target is None and app.clipboard().text() == "Station 0"
                    click(command, "confirmStation")
                    settle()
                    assert guide.target.market_id == str(BIG)
                    assert runner.run(guide.get()).status == "awaiting_route"
                    assert not sample.f.page()["flight"].get("route")
                    assert panel.flight.ui["section"] == "navigation"
                    assert "Система скопирована" in find(command,"stationGuideStatus").property("text")
                    copied = app.clipboard().text()
                    click(command, "flightCloseButton")
                    settle()
                    assert copied == "Star 0" and hud.isVisible(), (copied, hud.isVisible(), panel.flight.view()["primary"])
                    assert find(hud, "flightHudTitle").property("text") == "Station 0"
                    assert desktop.foreground_id == desktop.target.hwnd
                    app.clipboard().setText("Keep this")

                    def observe(*events):
                        sample.f.append(*events)
                        result = sample.f.page()
                        guide.attach(result["flight"])
                        with patch("time.time", return_value=sample.f.clock.timestamp()):
                            feed(result["flight"])
                            panel.gameplay.enqueue(result["cards"])
                            host.update()
                            settle()
                            return panel.flight.view()

                    sol = dict(StarSystem="Sol", SystemAddress=10477373803, StarPos=[0,0,0])
                    dest = dict(StarSystem="Star 0", SystemAddress=100, StarPos=[1,0,0])
                    other = dict(StarSystem="Other", SystemAddress=999, StarPos=[20,0,0])
                    state = observe(("NavRoute", {"Route":[sol,other]}))
                    assert state["guidance"]["status"] == "other_route"
                    assert "Station 0" not in find(hud,"flightHudTitle").property("text")
                    state = observe(("NavRoute", {"Route":[sol,other,dest]}))
                    assert state["guidance"]["remaining_jumps"] == 2
                    assert find(hud,"flightHudHero").property("text") == "2"
                    assert "Station 0" in find(hud,"flightHudTitle").property("text")
                    assert observe(("FSDJump", other))["guidance"]["remaining_jumps"] == 1
                    assert observe(("FSDJump", dest))["guidance"]["status"] == "in_system"
                    assert "Вы в системе" in find(hud,"flightHudStatus").property("text")
                    dock = dict(dest, StationName="Station 0", StationType="Orbis")
                    assert observe(("Docked", dict(dock, MarketID=BIG+1)))["guidance"]["status"] == "in_system"
                    state = observe(("Undocked",{}), ("Docked", dict(dock, MarketID=BIG)))
                    assert state["guidance"]["status"] == "docked"
                    assert "Стыковка подтверждена" in find(hud,"flightHudStatus").property("text"), state["primary"]
                    assert app.clipboard().text() == "Keep this"
                    open_by_toggle()
                    assert "Стыковка подтверждена" in find(command,"stationGuideStatus").property("text")
                    panel.stations.release()
                    assert guide.target is None
                    # The same cockpit/panel path handles commands originating from MCP.
                    panel.access.module("edgpt", True)
                    panel.access.configure({"edgpt_game", "edgpt_guidance"})
                    from marvin.edgpt.stations import StationFilter
                    grant = panel.access.generation("edgpt_game")

                    def search():
                        page = runner.run(sample.g.search(StationFilter(trader="raw"), grant=grant))
                        row = next(r for r in page.items if r.market_id == str(BIG+3))
                        return page.revision, row.system_address, row.market_id

                    def mcp_select(args):
                        runner.run(guide.set(*args, grant=grant,
                            check=lambda: panel.access.require("edgpt_guidance")))
                        reply = sample.f.page()
                        guide.attach(reply["flight"])
                        return reply

                    def poll(reply):
                        def dispatch(op, fields, callback=None, **kw):
                            if op == "edgpt_cockpit":
                                callback(reply)
                            else:
                                request(op, fields, callback, **kw)
                        panel.request = dispatch
                        panel.gameplay.last = 0
                        panel.gameplay.poll(sample.f.clock.timestamp())
                        settle()
                    # The route is already plotted in the game before the first MCP selection.
                    star = dict(StarSystem="Star 3", SystemAddress=103, StarPos=[4,0,0])
                    sample.f.append(("NavRoute", {"Route": [dest, star]}))
                    route = sample.f.page()["flight"]["route"]
                    args = search()
                    clipboard = app.clipboard()
                    user_copy = clipboard.setText
                    with patch.object(clipboard, "setText", wraps=user_copy) as writes:
                        reply = mcp_select(args)
                        key = guide.target.target_id
                        assert reply["flight"]["guidance"]["status"] == "en_route"
                        pending = mcp_select(args)
                        assert guide.target.target_id == key
                        writes.assert_not_called()
                        poll(deepcopy(reply))
                        assert clipboard.text() == "Star 3" and guide.target.clipboard == "copied"
                        writes.assert_called_once_with("Star 3")

                        # A user copy must survive pending packet replays and duplicate requests.
                        user_copy("Keep this")
                        poll(pending)
                        poll(reply)
                        for selection in (args, search()):
                            duplicate = mcp_select(selection)
                            assert guide.target.target_id == key and guide.target.clipboard == "copied"
                            assert duplicate["flight"]["route"] == route
                            poll(duplicate)
                        writes.assert_called_once_with("Star 3")
                        assert clipboard.text() == "Keep this"
                    panel.stations.release()
                    assert guide.target is None
                    reply = mcp_select(search())
                    panel.access.configure({"edgpt_game"})
                    panel.access.configure({"edgpt_game", "edgpt_guidance"})
                    poll(reply)
                    assert guide.target.clipboard == "failed" and app.clipboard().text() == "Keep this"
                    # The verified port must come from the *new* displayed local
                    # page, even while QML is propagating the result bindings.
                    panel.request = request
                    panel.stations.release()
                    sample.f.append(sample.f.delivery(111, "Star 2", "Station 2"))
                    sample.f.plan("apply", **sample.f.draft("111"))
                    feed(sample.f.page()["flight"])
                    panel.selectFlightSection("missions")
                    settle()
                    click(command, "planDestination")
                    QTest.qWait(240)
                    assert panel.stations.filters["origin"] == "Star 2"
                    assert not panel.stations.external
                    click(command, "stationGuide")
                    settle()
                    click(command, "confirmStation")
                    settle()
                    assert guide.target.market_id == str(BIG + 2)
                    assert sample.f.plan()["current"]["key"] == "111"
                    feed(dict(value, context="other", scope="other"))
                    assert not panel.stations.filters
                finally:
                    assert sample.doCleanups(), "station fixture cleanup failed"
                    assert not sample.f.store.path.parent.exists(), "station fixture profile leaked"

        elif scenario == "navigation":
            feed(value)
            assert hud.isVisible()
            assert find(hud, "flightHudHero").property("text") == "19"
            open_by_toggle()
            panel.selectFlightNode("node-9")
            click(command, "flightZoomIn")
            panel.setFlightRouteScroll(180)
            settle()
            assert find(command, "flightSelectedNode").property("text") == "Synthetic System 9"
            assert abs(find(command, "flightRouteMap").property("zoom") - 1.25) < .001
            assert abs(find(command, "flightRouteSteps").property("contentY") - 180) < 1
            desktop.foreground_id = 999
            host.sync()
            no_flight_windows()
            desktop.foreground_id = 101
            host.sync()
            settle()
            assert desktop.foreground_id == 101
            assert find(command, "flightSelectedNode").property("text") == "Synthetic System 9"
            assert abs(find(command, "flightRouteSteps").property("contentY") - 180) < 1
            assert find(command, "flightRouteMap").property("zoom") == 1.25
            desktop.foreground_id = int(command.winId())
            before = deepcopy(panel.flight.snapshot)
            panel.selectFlightSection("missions")
            click(command, "flightCloseButton")
            settle()
            assert hud.isVisible() and not command.isVisible()
            assert panel.flight.snapshot == before, "UI reading state changed game facts"
            open_by_toggle()
            assert panel.flight.ui["section"] == "missions", "General hotkey replaced the user's reading section"
            panel.selectFlightSection("navigation")
            settle()
            assert panel.flight.ui["selected_node"] == "node-9"
            assert panel.flight.ui["zoom"] == 1.25 and panel.flight.ui["route_scroll"] == 180
            assert find(command, "flightSelectedNode").property("text") == "Synthetic System 9"
            newer = deepcopy(value)
            newer.update(revision="revision-2", data_revision=2)
            newer["route"].update(remaining_jumps=18, jump_index=1)
            newer["primary"]["instrument"]["value"] = "18"
            feed(newer)
            assert command.property("flight")["revision"] == "revision-2"
            click(command, "flightCloseButton")
            settle()
            assert find(hud, "flightHudHero").property("text") == "18"
            assert panel.flight.ui["selected_node"] == "node-9"
            assert desktop.restores == [(101, 202, 303), (101, 202, 303)]

        elif scenario == "lifecycle":
            feed(value)
            open_by_toggle()
            desktop.foreground_id = 999
            host.sync()
            no_flight_windows()
            assert not host.toggle(), "Shortcut stole another app's foreground"
            assert desktop.restores == []
            desktop.foreground_id = 101
            host.sync()
            assert command.isVisible() and not hud.isVisible()
            assert desktop.foreground_id == 101 and not desktop.restores
            assert host.toggle()
            assert not command.isVisible()
            desktop.foreground_id = 999
            host.sync()
            desktop.foreground_id = 101
            host.sync()
            assert not command.isVisible(), "Explicit close was undone on return"
            open_by_toggle()
            desktop.target = replace(desktop.target, pid=203, started=304)
            host.sync()
            no_flight_windows()
            assert desktop.restores == [], "Reused HWND restored a different process"
            desktop.foreground_id = 101
            host.sync()
            open_by_toggle()
            desktop.foreground_id = 999
            host.sync()
            assert host.opened_from_game and not command.isVisible()
            desktop.target = replace(desktop.target, started=305)
            host.sync()
            assert not host.opened_from_game
            desktop.foreground_id = 101
            host.sync()
            assert not command.isVisible()
            panel.snapshot["modules"][0].update(collecting=False, state="stopped")
            host.sync()
            assert not host.toggle(), "Disabled EDGPT admitted Command"
            no_flight_windows()
            panel.snapshot["modules"][0].update(collecting=True, state="running")
            host.sync()
            open_by_toggle()
            panel.prefs = panel.prefs.model_copy(update={"gameplayEnabled": False})
            panel.preferencesChanged.emit()
            no_flight_windows()
            assert desktop.restores == []

        elif scenario == "hotkey_context":
            feed(value)
            pending = host.toggle_context()
            desktop.target = replace(desktop.target, pid=203, started=304)
            assert not host.toggle(expected=pending), "Held hotkey followed a reused game HWND"
            host.sync()
            pending = host.toggle_context()
            feed(dict(value, scope="other-scope", revision="other-scope", data_revision=2))
            assert not host.toggle(expected=pending), "Held hotkey followed another commander scope"
            assert not command.isVisible()
            open_by_toggle()
            handoff = Mock()
            with patch.object(host, "native", Mock()):
                host.close_command(on_closed=handoff)
            assert command.isVisible(), "Close skipped the pending native handoff"
            feed(dict(value, scope="other-scope", revision="changed-during-close", data_revision=3))
            host.complete_close()
            assert not command.isVisible() and desktop.foreground_id == desktop.target.hwnd
            assert desktop.restores == [desktop.target.identity]
            handoff.assert_not_called()

        elif scenario == "geometry":
            feed(value)
            original_width = hud.width()
            assert len(app.screens()) == 2
            assert app.screens()[1].devicePixelRatio() != app.screens()[0].devicePixelRatio()
            for screen in app.screens():
                desktop.move(screen=screen)
                host.sync()
                settle()
                host.sync()
                assert hud.screen() == screen
                within(hud, desktop.target.area)
                assert abs(hud.width() - original_width) <= 1, "DPR was applied twice to logical dimensions"
                open_by_toggle()
                within(command, desktop.target.area)
                base = desktop.target.area
                assert (command.geometry().center()-base.center()).manhattanLength() <= 2
                assert .80 <= command.width()/base.width() <= .90
                saved = command.geometry()
                panel.prefs = panel.prefs.model_copy(update={"anchor":8, "offset":60})
                host.sync()
                assert command.geometry() == saved
                click(command, "flightCloseButton")
                settle()
            screen = app.screens()[0]
            area = QRect(screen.availableGeometry().topLeft() + QPoint(40, 35), QSize(900, 620))
            desktop.move(screen=screen, area=area)
            panel.prefs = panel.prefs.model_copy(update={"scale": 150, "anchor": 8})
            panel.preferencesChanged.emit()
            settle()
            host.sync()
            within(hud, area)
            open_by_toggle()
            within(command, area)
            desktop.target = None
            host.sync()
            no_flight_windows()
            assert len(desktop.restores) == 2, "Monitor loss must not activate a replacement"
            panel.active_display = "monitor-that-is-no-longer-present"
            host.open()
            settle()
            assert command.isVisible()
            assert command.screen() in app.screens()
            within(command, command.screen().availableGeometry())

        elif scenario == "small_client":
            desktop.move(area=QRect(40, 35, 900, 220))
            panel.prefs = panel.prefs.model_copy(update={"scale": 150})
            panel.preferencesChanged.emit()
            feed(value)
            no_flight_windows()
            stable = hud.geometry()
            for _ in range(3):
                host.sync()
                settle()
                assert hud.geometry() == stable and not hud.isVisible()
            desktop.move()
            host.sync()
            settle()
            assert hud.isVisible()
            assert hud.height() >= hud.property("requiredHeight") - 1

        elif scenario == "answers":
            feed(value)
            panel.previewAnswer()
            settle()
            host.sync()
            assert panel.overlay.isVisible() and hud.isVisible(), "Room for both surfaces exists"
            assert not panel.overlay.geometry().intersects(hud.geometry())
            occupied = panel.overlay.geometry()
            desktop.move(area=QRect(occupied))
            host.sync()
            assert not hud.isVisible()
            panel.closeAnswer("dismissed")
            settle()
            host.sync()
            inset = min(panel.prefs.offset, occupied.width() // 12, occupied.height() // 12)
            fits = (occupied.width() - 2 * inset >= round(320 * panel.prefs.scale / 100)
                    and occupied.height() - 2 * inset >= hud.property("requiredHeight"))
            assert hud.isVisible() == fits
            if fits:
                assert occupied.contains(hud.geometry())
            desktop.move()
            host.sync()
            settle()
            assert hud.isVisible() and desktop.restores == []

        failures = [message for message in messages if ("Flight" in message or "Terminal" in message) and any(
            reason in message for reason in ("ReferenceError", "TypeError", "Unable to assign", "is not a function", "Binding loop detected"))]
        assert not failures, "\n".join(failures)
    finally:
        faulthandler.cancel_dump_traceback_later()
        panel.close()
        qInstallMessageHandler(previous_handler)


if __name__ == "__main__":
    if len(sys.argv) == 4:
        exercise(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
    else:
        unittest.main()

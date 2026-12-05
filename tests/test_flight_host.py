"""Production Qt/QML flight surfaces with a synthetic desktop boundary.

This exercises the actual host, presentation state and QML on two logical Qt
screens. It does not claim to validate Win32 foreground/capture or physical input;
those have a separate Windows driver and live game acceptance.
"""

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
            for profile in ("marvin", "covas"):
                for scenario in ("entry", "navigation", "lifecycle", "gestures", "geometry", "small_client", "answers"):
                    with self.subTest(profile=profile, scenario=scenario):
                        directory = root / (profile + "-" + scenario)
                        directory.mkdir()
                        process = subprocess.run(
                            [sys.executable, str(Path(__file__).resolve()), scenario, profile, str(directory)],
                            cwd=root, capture_output=True, text=True, timeout=35,
                            env=os.environ | {
                                "QT_QPA_PLATFORM": "offscreen:configfile=screens.json",
                                "QT_QUICK_BACKEND": "software", "QT_SCALE_FACTOR": "1",
                                "PYTHONFAULTHANDLER": "1",
                                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                            },
                        )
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

    with patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), directory, Mock(), Mock(), "")
    panel.timer.stop()
    panel.prefs = panel.prefs.model_copy(update={"assistant": profile, "animations": False})
    panel.apply_identity()
    panel.preferencesChanged.emit()
    panel.snapshot = {"modules": [{"name": "edgpt", "collecting": True, "state": "running"}]}
    host = panel.flight_host
    desktop = host.desktop = Desktop()
    hud, entry, command = host.hud, host.entry, host.command
    # The fake desktop models successful native activation when a focusable
    # Command is shown. Qt offscreen has no Windows foreground owner; native
    # activation and restore themselves belong to the Windows driver.
    command.visibleChanged.connect(lambda: setattr(desktop, "foreground_id", int(command.winId()))
                                   if command.isVisible() else None)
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

    def open_by_mouse():
        assert entry.isVisible(), "No explicit Command button"
        assert QTest.qWaitForWindowExposed(entry), "Command button was not exposed"
        settle()
        center = QPoint(entry.width() // 2, entry.height() // 2)
        QTest.mousePress(entry, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
        assert panel.flight.press is not None, "QML press did not bind a target"
        QTest.mouseRelease(entry, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
        settle()
        host.sync()
        assert command.isVisible(), "Explicit click did not open Command"
        assert not hud.isVisible() and not entry.isVisible(), "Two flight surfaces overlap"

    def within(window, area):
        assert window.width() > 0 and window.height() > 0
        assert area.contains(window.geometry()), (window.objectName(), window.geometry(), area)

    def no_flight_windows():
        assert not any(window.isVisible() for window in (hud, entry, command))
        assert panel.flight.press is None

    try:
        for name in ("flightHudWindow", "flightEntryWindow", "flightCommandWindow"):
            assert isinstance(panel.window.findChild(QQuickWindow, name), QQuickWindow)
        assert hud.flags() & Qt.WindowType.WindowTransparentForInput
        assert hud.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert entry.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert not entry.flags() & Qt.WindowType.WindowTransparentForInput
        assert not command.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
        value = flight_snapshot()

        if scenario == "entry":
            value.update(route=None, primary=None)
            desktop.held = True
            feed(value)
            assert not entry.isVisible() and not hud.isVisible()
            assert not host.begin(), "Button captured a foreign gesture while appearing"
            desktop.held = False
            host.sync()
            assert entry.isVisible() and not hud.isVisible()
            assert entry.property("compact") is True
            assert entry.width() < 180, "Idle entry became a blank telemetry card"
            # A late async-key-state sample cannot revoke an already admitted,
            # unchanged input zone after its own consumed release.
            desktop.held = True
            host.sync()
            assert entry.isVisible()
            desktop.target = replace(desktop.target, area=desktop.target.area.translated(15, 0))
            host.sync()
            assert not entry.isVisible(), "A moved hit zone appeared inside a foreign hold"
            desktop.held = False
            host.sync()
            assert entry.isVisible()
            open_by_mouse()
            assert panel.flight.ui["section"] == "navigation"
            click(command, "flightCloseButton")
            settle()
            assert not command.isVisible() and entry.isVisible() and not hud.isVisible()
            assert desktop.restores == [(101, 202, 303)]
            feed(dict(value, active=False, revision="inactive", data_revision=2))
            no_flight_windows()

        elif scenario == "navigation":
            feed(value)
            assert entry.isVisible() and hud.isVisible()
            assert find(hud, "flightHudHero").property("text") == "19"
            assert entry.property("compact") is False
            open_by_mouse()
            panel.selectFlightNode("node-9")
            click(command, "flightZoomIn")
            panel.setFlightRouteScroll(180)
            settle()
            assert find(command, "flightSelectedNode").property("text") == "Synthetic System 9"
            assert abs(find(command, "flightRouteMap").property("zoom") - 1.25) < .001
            assert abs(find(command, "flightRouteSteps").property("contentY") - 180) < 1
            before = deepcopy(panel.flight.snapshot)
            click(command, "flightCloseButton")
            settle()
            assert hud.isVisible() and entry.isVisible() and not command.isVisible()
            assert panel.flight.snapshot == before, "UI reading state changed game facts"
            open_by_mouse()
            assert panel.flight.ui["selected_node"] == "node-9"
            assert panel.flight.ui["zoom"] == 1.25 and panel.flight.ui["route_scroll"] == 180
            assert find(command, "flightSelectedNode").property("text") == "Synthetic System 9"
            assert abs(find(command, "flightRouteSteps").property("contentY") - 180) < 1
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
            open_by_mouse()
            desktop.foreground_id = 999
            host.sync()
            no_flight_windows()
            assert desktop.restores == [], "Alt+Tab stole focus back from another app"
            desktop.foreground_id = 101
            host.sync()
            assert hud.isVisible() and entry.isVisible() and not command.isVisible()
            open_by_mouse()
            desktop.target = replace(desktop.target, pid=203, started=304)
            host.sync()
            no_flight_windows()
            assert desktop.restores == [], "Reused HWND restored a different process"
            desktop.foreground_id = 101
            host.sync()
            assert host.begin()
            panel.snapshot["modules"][0].update(collecting=False, state="stopped")
            host.sync()
            host.end(True)
            no_flight_windows()
            panel.snapshot["modules"][0].update(collecting=True, state="running")
            host.sync()
            open_by_mouse()
            panel.prefs = panel.prefs.model_copy(update={"gameplayEnabled": False})
            panel.preferencesChanged.emit()
            no_flight_windows()
            assert desktop.restores == []

        elif scenario == "gestures":
            feed(value)
            assert host.begin()
            desktop.target = replace(desktop.target, physical=(1, 0, 1921, 1080))
            assert not host.end(True), "Stale physical hit area opened Command"
            assert panel.flight.press is None and not command.isVisible()
            host.sync()
            assert host.begin()
            desktop.move(area=desktop.target.area.translated(2, 2))
            assert not host.end(True), "Moved game client reused the old logical hit area"
            assert panel.flight.press is None and not command.isVisible()
            host.sync()
            settle()
            assert QTest.qWaitForWindowExposed(entry)
            center = QPoint(entry.width() // 2, entry.height() // 2)
            QTest.mousePress(entry, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
            assert panel.flight.press is not None
            QTest.mouseRelease(entry, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                               QPoint(entry.width() + 20, entry.height() // 2))
            assert panel.flight.press is None and not command.isVisible(), "Drag-out acted as a click"
            assert desktop.restores == []
            assert host.begin()
            feed(dict(value, revision="changed-during-press", data_revision=2))
            assert not host.end(True), "Press on a replaced semantic view opened Command"
            assert panel.flight.press is None and not command.isVisible()
            open_by_mouse()
            handoff = Mock()
            with patch.object(host, "native", Mock(closing_fence=Mock(return_value=True))):
                host.close_command(on_closed=handoff)
            assert command.isVisible(), "Close skipped the pending native barrier"
            feed(dict(value, revision="changed-during-close", data_revision=3))
            host.complete_close()
            assert not command.isVisible() and desktop.foreground_id == desktop.target.hwnd
            assert desktop.restores == [desktop.target.identity]
            handoff.assert_not_called()

        elif scenario == "geometry":
            feed(value)
            original_width = hud.width()
            assert len(app.screens()) == 2
            second = app.screens()[1]
            assert second.devicePixelRatio() != app.screens()[0].devicePixelRatio()
            for screen in app.screens():
                desktop.move(screen=screen)
                host.sync()
                settle()
                host.sync()
                assert hud.screen() == entry.screen() == screen
                within(hud, desktop.target.area)
                within(entry, desktop.target.area)
                assert abs(hud.width() - original_width) <= 1, "DPR was applied twice to logical dimensions"
                open_by_mouse()
                within(command, desktop.target.area)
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
            within(entry, area)
            open_by_mouse()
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
            assert not hud.isVisible(), "Passive navigation HUD was clipped to an unreadable height"
            assert entry.isVisible() and entry.property("compact") is True
            within(entry, desktop.target.area)
            stable = entry.geometry()
            for _ in range(3):
                host.sync()
                settle()
                assert entry.geometry() == stable and not hud.isVisible()
            desktop.move()
            host.sync()
            settle()
            assert hud.isVisible() and entry.isVisible() and not entry.property("compact")
            assert hud.height() >= hud.property("requiredHeight") - 1

        elif scenario == "answers":
            feed(value)
            panel.previewAnswer()
            settle()
            host.sync()
            assert panel.overlay.isVisible()
            assert entry.isVisible() and hud.isVisible(), "Room for both surfaces exists"
            assert not panel.overlay.geometry().intersects(entry.geometry())
            assert not panel.overlay.geometry().intersects(hud.geometry())
            # A small client located under the answer leaves no safe region.
            occupied = panel.overlay.geometry()
            desktop.move(area=QRect(occupied))
            host.sync()
            assert not entry.isVisible() and not hud.isVisible()
            panel.closeAnswer("dismissed")
            settle()
            host.sync()
            assert entry.isVisible() and entry.property("compact") and not hud.isVisible()
            within(entry, desktop.target.area)
            desktop.move()
            host.sync()
            settle()
            assert entry.isVisible() and hud.isVisible()
            assert desktop.restores == []

        failures = [message for message in messages if "Flight" in message and any(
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

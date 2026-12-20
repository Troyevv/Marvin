"""Real panel/QML key capture and persistence; only OS registration is a fixture.

Win32 conflict ownership and physical key delivery belong to the native driver.
These tests keep Qt hit testing, keyboard focus, settings and disk writes real.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class FlightHotkeySettingsTests(unittest.TestCase):
    def test_legacy_preferences_keep_their_settings_and_gain_default_chord(self):
        from marvin.ui.preferences import Preferences

        old = Preferences.model_validate({"assistant": "covas", "gameplayAnchor": 6,
                                          "hotkey": "Ctrl+Alt+Pause", "scale": 125})
        self.assertEqual(old.gameplayHotkey, "Ctrl+F10")
        self.assertEqual((old.assistant, old.gameplayAnchor, old.gameplayInherit, old.scale),
                         ("covas", 6, False, 125))
        new = Preferences.model_validate(old.model_dump() | {"gameplayHotkey": "alt+ctrl+pgup"})
        self.assertEqual(new.gameplayHotkey, "Ctrl+Alt+PageUp")
        self.assertEqual(new.hotkey, "Ctrl+Alt+Pause")
        self.assertEqual(Preferences.model_validate_json(new.model_dump_json()), new)
        with self.assertRaises(ValueError):
            Preferences(gameplayHotkey="F10")
        for key in ("F", "Shift", "W", "F12", "Shift+F8", "Space", "Alt"):
            with self.assertRaises(ValueError):
                Preferences(gameAssistantKey=key)
        for key in ("F1", "F8", "F24", "Ctrl+Shift+F8"):
            profile = Preferences(gameAssistantKey=key, gameAssistantRoute="dot")
            self.assertEqual(Preferences.model_validate_json(profile.model_dump_json()), profile)

    def test_key_capture_conflict_reset_and_saved_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            for profile in ("marvin", "covas"):
                root = Path(directory) / profile
                root.mkdir()
                for scenario in ("edit", "restart"):
                    with self.subTest(profile=profile, scenario=scenario):
                        self.exercise(scenario, profile, root)

    def test_startup_conflict_has_no_working_hint_or_silent_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            for profile in ("marvin", "covas"):
                with self.subTest(profile=profile):
                    self.exercise("startup_conflict", profile, Path(directory))

    def test_command_detail_handoff_loads_the_requested_content(self):
        with tempfile.TemporaryDirectory() as directory:
            for profile in ("marvin", "covas"):
                with self.subTest(profile=profile):
                    self.exercise("handoff", profile, Path(directory))

    def exercise(self, scenario, profile, directory):
        result = subprocess.run([sys.executable, __file__, scenario, profile, str(directory)],
                                capture_output=True, text=True, timeout=35,
                                env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def exercise(scenario, profile, directory):
    import faulthandler
    from unittest.mock import Mock, patch
    from PySide6.QtCore import QObject, QEvent, Qt, qInstallMessageHandler
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from control_center_capture import click, visual_item
    from marvin.mcp.access import LocalAccess
    from marvin.ui.panel import RuntimePanel

    app = QApplication([])
    faulthandler.dump_traceback_later(28, exit=True)
    messages = []
    previous_handler = qInstallMessageHandler(lambda kind, context, text: messages.append(text))

    class RegistrationBoundary:
        """Registration outcomes are injected; the production panel owns persistence."""

        def __init__(self, panel):
            self.panel = panel
            self.calls = []
            self.blocked = {"Ctrl+Alt+F9"}
            if scenario == "startup_conflict":
                self.blocked.add("Ctrl+F10")
            self.active_hotkey = self.hotkey_value = self.hotkey_error = ""
            self.try_hotkey(panel.prefs.gameplayHotkey)

        def try_hotkey(self, value):
            self.calls.append((value, self.active_hotkey, self.panel.prefs.gameplayHotkey))
            if value in self.blocked:
                self.hotkey_error = "Сочетание " + value + " занято другим приложением (1409)."
                self.panel.flightHotkeyErrorChanged.emit()
                return False
            self.hotkey_error = ""
            self.active_hotkey = self.hotkey_value = value
            self.panel.flightHotkeyErrorChanged.emit()
            self.panel.flightHotkeyActiveChanged.emit()
            return True

        def sync(self):
            pass

        def update(self):
            pass

        def close(self):
            pass

        def close_command(self, on_closed=None):
            if on_closed:
                on_closed()

    if scenario != "restart":
        (directory / "appearance.json").write_text(json.dumps({"assistant": profile, "animations": False}))
    with patch("marvin.ui.panel.FlightHost", RegistrationBoundary), patch.object(RuntimePanel, "tick", lambda self: None):
        panel = RuntimePanel(Mock(), LocalAccess(), directory, Mock(), Mock(), "")
    panel.timer.stop()
    host = panel.flight_host
    window = panel.window
    window.resize(900, 740)
    panel.snapshot = {"modules": [{"name": "edgpt", "collecting": True, "state": "running"}]}
    panel.changed.emit()
    panel.gameplay_detail_section = 2
    window.go("modules", "edgpt", 7)
    QTest.qWait(80)
    click(window, "tab-7")
    QTest.qWait(30)
    window.requestActivate()
    hud = window.findChild(QQuickWindow, "flightHudWindow")
    window.requestActivate()
    QTest.qWait(30)

    def value(name):
        item = window.findChild(QObject, name)
        assert item is not None, (name, messages)
        return item.property("text")

    def stored():
        if not panel.flush_preferences():
            panel.preference_write.result(timeout=3)
        assert panel.flush_preferences()
        return json.loads((directory / "appearance.json").read_text())

    def capture(key, modifiers=Qt.KeyboardModifier.NoModifier):
        click(window, "flightHotkeyCapture")
        assert panel.flightHotkeyCapturing and visual_item(window, "flightHotkeyCapture").hasActiveFocus(), (
            panel.flightHotkeyCapturing, window.isActive(), messages)
        QTest.keyClick(window, key, modifiers)
        QTest.qWait(15)

    try:
        assert {child.objectName() for child in window.findChildren(QQuickWindow)
                if child.objectName().startswith("flight")} == {"flightHudWindow", "flightCommandWindow"}
        assert hud.flags() & Qt.WindowType.WindowTransparentForInput
        assert hud.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
        assert not hud.isVisible(), "Idle settings cannot expose a shortcut overlay"
        assert not any(hasattr(panel, name) for name in ("beginFlightOpen", "endFlightOpen", "cancelFlightOpen"))

        if scenario == "handoff":
            panel.flags = [{"name": "edgpt_game", "enabled": True}]
            panel.accessChanged.emit()
            for section, tab, history in (("navigation", 7, 0), ("research", 7, 1),
                                          ("missions", 3, None), ("ship", 1, None), ("port", 7, 1)):
                panel.openFlightSectionDetail(section)
                QTest.qWait(20)
                detail = window.findChild(QObject, "moduleDetail")
                assert detail is not None and detail.property("tab") == tab, (section, detail.property("tab"))
                if history is not None:
                    page = window.findChild(QObject, "gameplayPage")
                    assert page is not None and page.isVisible() and page.property("section") == history
                elif section == "missions":
                    decks = [item for item in detail.findChildren(QObject)
                             if item.metaObject().className().startswith("MissionDeck")]
                    assert len(decks) == 1 and decks[0].isVisible(), "MissionDeck was not loaded"
                else:
                    detail.setProperty("projection", {"state": "ready", "sections": {"loadout": {"ship_name": "Test ship"}}})
                    QTest.qWait(20)
                    ship = window.findChild(QObject, "section-loadout")
                    assert ship is not None and ship.isVisible(), "ShipCard was not loaded"
            return

        if scenario == "restart":
            assert panel.prefs.gameplayHotkey == host.active_hotkey == "Alt+F8"
            assert value("flightHotkeyCurrent") == value("flightHotkeyHint") == "Alt+F8"
            assert host.calls == [("Alt+F8", "", "Alt+F8")]
            return

        if scenario == "startup_conflict":
            assert panel.prefs.gameplayHotkey == "Ctrl+F10" and host.active_hotkey == ""
            assert value("flightHotkeyHint") == "Сочетание недоступно"
            assert value("flightHotkeyCurrent") == "Недоступно"
            assert "1409" in value("flightHotkeyError")
            assert host.calls == [("Ctrl+F10", "", "Ctrl+F10")], host.calls
            capture(Qt.Key.Key_F8, Qt.KeyboardModifier.AltModifier)
            assert panel.prefs.gameplayHotkey == host.active_hotkey == "Alt+F8"
            assert stored()["gameplayHotkey"] == "Alt+F8"
            return

        assert value("flightHotkeyCurrent") == value("flightHotkeyHint") == "Ctrl+F10"
        panel.persist_preferences()
        baseline = stored()
        generation = panel.gameplay.generation

        # Modifier-only, repeat and Escape never attempt assignment.
        click(window, "flightHotkeyCapture")
        calls = len(host.calls)
        QTest.keyClick(window, Qt.Key.Key_Control)
        repeated = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F7, Qt.KeyboardModifier.ControlModifier, "", True)
        app.sendEvent(window, repeated)
        assert panel.flightHotkeyCapturing and len(host.calls) == calls
        QTest.keyClick(window, Qt.Key.Key_Escape)
        assert not panel.flightHotkeyCapturing and stored() == baseline

        # An unsupported chord remains a local edit and states the actual reason.
        capture(Qt.Key.Key_A)
        assert panel.flightHotkeyCapturing and "Ctrl" in value("flightHotkeyError")
        assert len(host.calls) == calls and stored() == baseline
        QTest.keyClick(window, Qt.Key.Key_Escape)

        capture(Qt.Key.Key_F9, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        assert not panel.flightHotkeyCapturing
        assert host.calls[-1] == ("Ctrl+Alt+F9", "Ctrl+F10", "Ctrl+F10")
        assert value("flightHotkeyCandidate") == "Не назначено: Ctrl+Alt+F9"
        assert "1409" in value("flightHotkeyError")
        assert value("flightHotkeyCurrent") == value("flightHotkeyHint") == "Ctrl+F10"
        assert panel.prefs.gameplayHotkey == host.active_hotkey == "Ctrl+F10" and stored() == baseline

        # Replay the real Windows edge loss through production native filtering
        # and the real QML setting. Only Win32 delivery/registration are fixtures.
        from test_flight_input import FlightInputTests
        FlightInputTests.setUpClass()
        replay = FlightInputTests()
        replay.setUp()
        fake_panel = replay.host.panel
        try:
            replay.host.panel = panel
            replay.native.main_hwnd = int(window.winId())
            replay.foreground = replay.native.main_hwnd
            replay.configure()
            replay.queued_modifiers.update((0x11, 0x12))
            click(window, "flightHotkeyCapture")
            replay.message(0x100, hwnd=replay.foreground, wparam=0x11)
            replay.message(0x100, hwnd=replay.foreground, wparam=0x12)
            assert replay.message(0x101, hwnd=replay.foreground, wparam=0x78) == (True, 0)
            assert not panel.flightHotkeyCapturing
            assert value("flightHotkeyCandidate") == "Не назначено: Ctrl+Alt+F9"
            assert "1409" in value("flightHotkeyError")
            assert replay.native.active_hotkey == host.active_hotkey == panel.prefs.gameplayHotkey == "Ctrl+F10"
            assert stored() == baseline
        finally:
            replay.host.panel = fake_panel
            replay.native.close()
            replay.doCleanups()

        capture(Qt.Key.Key_F8, Qt.KeyboardModifier.AltModifier)
        assert host.calls[-1] == ("Alt+F8", "Ctrl+F10", "Ctrl+F10"), host.calls
        assert panel.prefs.gameplayHotkey == host.active_hotkey == "Alt+F8"
        assert value("flightHotkeyCurrent") == value("flightHotkeyHint") == "Alt+F8"
        assert value("flightHotkeyError") == "" and stored()["gameplayHotkey"] == "Alt+F8"
        assert panel.gameplay.generation == generation, "A shortcut change reset the gameplay projection"

        # Even a generic preference update must pass the same registration gate.
        panel.preference("gameplayHotkey", "Ctrl+Alt+F9")
        assert host.calls[-1] == ("Ctrl+Alt+F9", "Alt+F8", "Alt+F8")
        assert stored()["gameplayHotkey"] == "Alt+F8" and host.active_hotkey == "Alt+F8"

        # Reset is transactional too, including when the default is now taken.
        host.blocked.add("Ctrl+F10")
        click(window, "flightHotkeyReset")
        assert stored()["gameplayHotkey"] == "Alt+F8" and host.active_hotkey == "Alt+F8"
        assert value("flightHotkeyCandidate") == "Не назначено: Ctrl+F10"
        host.blocked.remove("Ctrl+F10")
        click(window, "flightHotkeyReset")
        assert stored()["gameplayHotkey"] == "Ctrl+F10"
        assert value("flightHotkeyCurrent") == value("flightHotkeyHint") == "Ctrl+F10"

        # Local Windows QKeyEvent retains the VK even with the Russian layout.
        # This exercises the actual QObject filter, not the string setter.
        click(window, "flightHotkeyCapture")
        russian = QKeyEvent(QEvent.Type.KeyPress, ord("Ф"), Qt.KeyboardModifier.ControlModifier,
                            0x1E, 0x41, 0, "ф", False, 1)
        app.sendEvent(window, russian)
        assert panel.prefs.gameplayHotkey == host.active_hotkey == "Ctrl+A"
        assert value("flightHotkeyHint") == "Ctrl+A"
        click(window, "flightHotkeyReset")

        # Qt focus-navigation keys are captured before their default action.
        capture(Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        assert panel.prefs.gameplayHotkey == host.active_hotkey == "Ctrl+Shift+Tab"
        click(window, "flightHotkeyReset")

        # WM_HOTKEY consumes the active chord; its capture signal must still
        # finish the same setting edit and never require an unregister gap.
        click(window, "flightHotkeyCapture")
        panel.captureRegisteredFlightHotkey("Ctrl+F10")
        assert not panel.flightHotkeyCapturing and host.calls[-1][0] == "Ctrl+F10"

        click(window, "flightHotkeyCapture")
        window.findChild(QObject, "gameplayPage").setProperty("section", 0)
        assert not panel.flightHotkeyCapturing, "Hidden settings kept consuming input"
        window.findChild(QObject, "gameplayPage").setProperty("section", 2)
        capture(Qt.Key.Key_F8, Qt.KeyboardModifier.AltModifier)
        assert stored()["gameplayHotkey"] == "Alt+F8"
        # Minimum supported width keeps capture/reset available through wrapping.
        window.resize(window.minimumWidth(), 500)
        QTest.qWait(40)
        for name in ("flightHotkeyCapture", "flightHotkeyReset"):
            button = visual_item(window, name)
            assert button.x() >= 0 and button.x()+button.width() <= button.parentItem().width()+1, name
        failures = [text for text in messages if any(word in text for word in
                    ("ReferenceError", "TypeError", "Binding loop", "Cannot assign", "is not a function"))]
        assert not failures, failures
    finally:
        panel.close()
        qInstallMessageHandler(previous_handler)
        faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    exercise(sys.argv[1], sys.argv[2], Path(sys.argv[3]))

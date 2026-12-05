"""Hotkey registration and owned-window handoff contracts.

Win32 calls are stubbed here; cockpit_windows validates actual RegisterHotKey,
message delivery, focus and physical input on the Windows runner.
"""

import ctypes
from ctypes import wintypes
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, call, patch

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QPlatformSurfaceEvent

from marvin.ui.flight_hotkey import chord_keys, normalize_hotkey, parse_hotkey


class Timer:
    def __init__(self, parent):
        self.active = False
        self.timeout = MagicMock()

    def setInterval(self, value):
        self.interval = value

    def isActive(self):
        return self.active

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    @staticmethod
    def singleShot(delay, callback):
        callback()


class Window(QObject):
    def __init__(self, hwnd):
        super().__init__()
        self.hwnd, self.visible = hwnd, False

    def winId(self):
        return self.hwnd

    def isVisible(self):
        return self.visible


class HotkeySpellingTests(unittest.TestCase):
    def test_portable_aliases_share_one_windows_registration(self):
        self.assertEqual(normalize_hotkey("shift+alt+control+return"), "Ctrl+Alt+Shift+Enter")
        self.assertEqual(normalize_hotkey("Ctrl+PgUp"), "Ctrl+PageUp")
        self.assertEqual(normalize_hotkey("Alt+Ins"), "Alt+Insert")
        self.assertEqual(normalize_hotkey("Ctrl+Backtab"), "Ctrl+Shift+Tab")
        self.assertEqual(parse_hotkey("Ctrl+F10"), (2, 0x79, "Ctrl+F10"))
        self.assertEqual(chord_keys(3, 0x79), (0x79, 0x11, 0x12))

    def test_invalid_and_reserved_keys_have_specific_reasons(self):
        for value, reason in (("", "Ctrl"), ("F10", "Ctrl"), ("Ctrl+F12", "отладчика"),
                              ("Win+F10", "Windows"), ("Ctrl+Escape", "Escape"),
                              ("Ctrl+Ctrl+F10", "один раз"), ("Ctrl++", "Используйте")):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, reason):
                    normalize_hotkey(value)


class FlightInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui, cls.api = MagicMock(), MagicMock()
        stubs = {"win32api": cls.api, "win32gui": cls.gui,
                 "win32con": SimpleNamespace(VK_LBUTTON=1),
                 "win32process": MagicMock(), "pywintypes": SimpleNamespace(error=OSError)}
        name = "marvin.ui._flight_hotkey_contract"
        path = Path(__file__).parents[1] / "src/marvin/ui/flight_windows.py"
        spec = importlib.util.spec_from_file_location(name, path)
        cls.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {**stubs, name: cls.module}):
            spec.loader.exec_module(cls.module)

    def setUp(self):
        self.gui.reset_mock()
        self.api.reset_mock()
        self.held, self.foreground = set(), 22
        self.api.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key in self.held else 0
        self.queued_modifiers = set()
        self.api.GetKeyState.side_effect = lambda key: 0x8000 if key in self.queued_modifiers else 0
        self.gui.GetForegroundWindow.side_effect = lambda: self.foreground
        self.user32 = MagicMock()
        self.user32.RegisterHotKey.return_value = True
        self.user32.UnregisterHotKey.return_value = True
        self.user32.SetWinEventHook.return_value = 77
        for item in (
            patch.object(ctypes, "WinDLL", return_value=self.user32, create=True),
            patch.object(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, create=True),
            patch.object(ctypes, "get_last_error", return_value=1409, create=True),
            patch.object(self.module, "QTimer", Timer),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.context = ("game", (22, 222, 333), ("scope", "session"))
        self.host = SimpleNamespace(
            command=Window(33), state=SimpleNamespace(scope=("scope", "session")),
            panel=SimpleNamespace(app=MagicMock(), window=Window(11), flightHotkeyCapturing=False,
                                  flightHotkeyCapturingChanged=MagicMock(), cancelFlightHotkeyCapture=MagicMock(),
                                  captureRegisteredFlightHotkey=MagicMock()),
            toggle_context=MagicMock(side_effect=lambda: self.context if self.foreground in (22, 33) else None),
            toggle=MagicMock(), complete_close=MagicMock(), sync=MagicMock(), close_intent=object(),
        )
        self.native = self.module.FlightNative(self.host)

    def configure(self, value="Ctrl+F10"):
        self.assertEqual(self.native.configure_hotkey(value), "")
        self.native.poll()  # Release the configuration quarantine when no key is held.
        return self.native.identifier

    def message(self, message, *, hwnd=33, wparam=0, lparam=0):
        event = wintypes.MSG()
        event.hWnd, event.message = hwnd, message
        event.wParam, event.lParam = wparam, lparam
        return self.native.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(event))

    def hotkey(self, identifier=None, *, modifiers=None, key=None):
        return self.message(0x0312, hwnd=0,
                            wparam=self.native.identifier if identifier is None else identifier,
                            lparam=(self.native.modifiers if modifiers is None else modifiers)
                            | ((self.native.key if key is None else key) << 16))

    def command(self):
        self.foreground = 33
        self.host.command.visible = True
        self.context = ("command", 33, self.host.state.scope)

    def test_registration_is_transactional_and_uses_norepeat(self):
        previous = self.configure()
        self.user32.reset_mock()
        self.user32.RegisterHotKey.return_value = False
        error = self.native.configure_hotkey("Alt+F8")
        self.assertIn("занято", error)
        self.assertEqual(self.native.identifier, previous)
        self.assertEqual(self.native.active_hotkey, "Ctrl+F10")
        self.user32.UnregisterHotKey.assert_not_called()
        self.user32.RegisterHotKey.assert_called_once_with(None, previous + 1, 0x4001, 0x77)

    def test_success_registers_new_before_releasing_old_and_ignores_old_id(self):
        previous = self.configure()
        self.user32.reset_mock()
        self.configure("Alt+F8")
        self.assertEqual(self.user32.mock_calls[:2], [call.RegisterHotKey(None, previous + 1, 0x4001, 0x77),
                                                    call.UnregisterHotKey(None, previous)])
        self.assertEqual(self.hotkey(previous, modifiers=2, key=0x79), (False, 0))
        self.assertIsNone(self.native.pending_toggle)
        self.assertEqual(self.hotkey(), (True, 0))
        self.native.poll()
        self.host.toggle.assert_called_once_with(expected=self.context)

    def test_same_assignment_is_noop_and_failed_startup_has_no_fallback(self):
        previous = self.configure()
        self.user32.reset_mock()
        self.configure("control+f10")
        self.assertEqual(self.native.identifier, previous)
        self.user32.RegisterHotKey.assert_not_called()
        self.user32.UnregisterHotKey.assert_not_called()
        self.native.close()
        self.native = self.module.FlightNative(self.host)
        self.user32.RegisterHotKey.return_value = False
        self.assertIn("занято", self.native.configure_hotkey("Alt+F8"))
        self.assertEqual(self.native.active_hotkey, "")
        self.assertIsNone(self.native.identifier)

    def test_failed_old_unregister_rolls_back_candidate(self):
        previous = self.configure()
        self.user32.reset_mock()
        self.user32.UnregisterHotKey.side_effect = [False, True]
        error = self.native.configure_hotkey("Alt+F8")
        self.assertIn("Предыдущее", error)
        self.assertEqual(self.native.identifier, previous)
        self.assertEqual(self.native.active_hotkey, "Ctrl+F10")
        self.assertEqual(self.user32.UnregisterHotKey.call_args_list,
                         [call(None, previous), call(None, previous + 1)])

    def test_hold_and_repeat_yield_one_toggle_only_after_all_keys_release(self):
        self.configure()
        self.held.update((0x11, 0x79))
        for _ in range(4):
            self.hotkey()
            self.native.poll()
        self.host.toggle.assert_not_called()
        self.held.remove(0x79)
        self.native.poll()
        self.host.toggle.assert_not_called()
        self.held.clear()
        self.native.poll()
        self.native.poll()
        self.host.toggle.assert_called_once_with(expected=self.context)
        self.assertFalse(self.native.timer.isActive())

    def test_fast_complete_chord_is_not_lost_before_gui_delivery(self):
        self.configure()
        self.hotkey()
        self.native.poll()
        self.host.toggle.assert_called_once_with(expected=self.context)

    def test_game_mouse_pair_finishes_before_opening(self):
        self.configure()
        self.held.update((1, 0x11, 0x79))
        self.hotkey()
        self.held.difference_update((0x11, 0x79))
        self.native.poll()
        self.host.toggle.assert_not_called()
        self.held.clear()
        self.native.poll()
        self.host.toggle.assert_called_once_with(expected=self.context)

    def test_foreign_foreground_does_not_start_pending_toggle(self):
        self.configure()
        self.foreground = 99
        self.hotkey()
        self.native.poll()
        self.assertIsNone(self.native.pending_toggle)
        self.host.toggle.assert_not_called()
        self.assertFalse(self.native.timer.isActive())

    def test_alt_tab_or_scope_change_cancels_pending_release_action(self):
        self.configure()
        for change in ("foreground", "scope"):
            with self.subTest(change=change):
                self.foreground, self.host.state.scope = 22, ("scope", "session")
                self.held.update((0x11, 0x79))
                self.hotkey()
                if change == "foreground":
                    self.foreground = 99
                else:
                    self.host.state.scope = ("other", "session")
                self.native.poll()
                self.foreground, self.host.state.scope = 22, ("scope", "session")
                self.held.clear()
                self.native.poll()
                self.host.toggle.assert_not_called()
                self.assertFalse(self.native.timer.isActive())

    def test_capture_current_hotkey_never_toggles_command(self):
        self.configure()
        self.host.panel.flightHotkeyCapturing = True
        self.held.update((0x11, 0x79))
        self.hotkey()
        self.host.panel.captureRegisteredFlightHotkey.assert_called_once_with("Ctrl+F10")
        self.host.panel.flightHotkeyCapturing = False
        self.hotkey()
        self.native.poll()
        self.host.toggle.assert_not_called()
        self.held.clear()
        self.native.poll()
        self.assertFalse(self.native.timer.isActive())

    def test_foreign_hotkey_release_without_down_completes_only_local_capture(self):
        self.configure()
        self.foreground = 11
        self.host.panel.flightHotkeyCapturing = True
        self.queued_modifiers.update((0x11, 0x12))
        # Actual run 47565856559: Ctrl/Alt DOWN reach Main, F9 DOWN goes to
        # another owner's WM_HOTKEY, raw F9 UP reaches Main but Qt drops it.
        self.message(0x100, hwnd=11, wparam=0x11)
        self.message(0x100, hwnd=11, wparam=0x12)
        self.assertEqual(self.message(0x101, hwnd=11, wparam=0x78), (True, 0))
        self.host.panel.captureRegisteredFlightHotkey.assert_called_once_with("Ctrl+Alt+F9")
        self.assertEqual(self.native.active_hotkey, "Ctrl+F10")
        self.host.toggle.assert_not_called()
        self.assertFalse(self.native.timer.isActive())

    def test_orphan_release_ignores_foreign_window_focus_and_closed_capture(self):
        self.configure()
        self.queued_modifiers.update((0x11, 0x12))
        for capturing, foreground, hwnd in ((False, 11, 11), (True, 99, 11), (True, 11, 99)):
            with self.subTest(capturing=capturing, foreground=foreground, hwnd=hwnd):
                self.host.panel.flightHotkeyCapturing = capturing
                self.foreground = foreground
                self.assertEqual(self.message(0x101, hwnd=hwnd, wparam=0x78), (False, 0))
        self.host.panel.captureRegisteredFlightHotkey.assert_not_called()

    def test_release_does_not_reinterpret_a_down_that_qt_already_received(self):
        self.foreground = 11
        self.host.panel.flightHotkeyCapturing = True
        self.message(0x100, hwnd=11, wparam=0x78)
        # A rejected plain F9 DOWN must not become Ctrl+Alt+F9 on release.
        self.queued_modifiers.update((0x11, 0x12))
        self.assertEqual(self.message(0x101, hwnd=11, wparam=0x78), (False, 0))
        self.host.panel.captureRegisteredFlightHotkey.assert_not_called()

    def test_configuration_held_keys_cannot_activate_the_new_assignment(self):
        self.held.update((0x12, 0x77))
        self.configure("Alt+F8")
        self.hotkey()
        self.native.poll()
        self.host.toggle.assert_not_called()
        self.held.clear()
        self.native.poll()
        self.hotkey()
        self.native.poll()
        self.host.toggle.assert_called_once()

    def test_close_waits_for_real_command_up_after_physical_release(self):
        self.configure()
        self.command()
        self.held.add(1)
        self.assertEqual(self.message(0x201), (False, 0))
        self.native.request_close()
        self.held.clear()  # Native WM_UP is still in the normal window queue.
        self.native.poll()
        self.host.complete_close.assert_not_called()
        self.assertEqual(self.message(0x202), (False, 0))
        self.native.poll()
        self.host.complete_close.assert_called_once()

    def test_escape_close_waits_for_command_keyboard_and_mouse_release(self):
        self.configure()
        self.command()
        self.held.update((1, 0x1B))
        self.message(0x201)
        self.message(0x100, wparam=0x1B)
        self.native.request_close(keyboard=True)
        self.held.remove(1)
        self.message(0x202)
        self.native.poll()
        self.host.complete_close.assert_not_called()
        self.held.clear()
        self.message(0x101, wparam=0x1B)
        self.native.poll()
        self.host.complete_close.assert_called_once()
        self.assertFalse(self.native.timer.isActive())

    def test_capture_cancel_does_not_restore_while_physical_button_is_held(self):
        self.configure()
        self.command()
        self.held.add(1)
        self.message(0x201)
        self.native.request_close()
        self.message(0x215)
        self.native.poll()
        self.host.complete_close.assert_not_called()
        self.held.clear()
        self.native.poll()
        self.host.complete_close.assert_called_once()

    def test_foreign_focus_cancels_close_and_does_not_restore(self):
        self.configure()
        self.command()
        self.message(0x201)
        self.native.request_close()
        self.foreground = 99
        self.native.foreground_changed()
        self.assertIsNone(self.host.close_intent)
        self.assertFalse(self.native.waiting_close)
        self.host.complete_close.assert_not_called()
        self.assertFalse(self.native.timer.isActive())

    def test_idle_and_disposal_have_no_mouse_hook_thread_or_poll(self):
        self.configure()
        self.assertFalse(hasattr(self.module, "MouseGuard"))
        self.user32.SetWindowsHookExW.assert_not_called()
        self.assertFalse(self.native.timer.isActive())
        identifier = self.native.identifier
        self.hotkey()
        self.native.close()
        self.user32.UnregisterHotKey.assert_called_with(None, identifier)
        self.assertFalse(self.native.timer.isActive())
        self.assertIsNone(self.native.pending_toggle)

    def test_command_native_creation_finishes_before_filter_admission(self):
        self.native.close()
        installed = None
        order = []

        class CreatingWindow(Window):
            creating = created = False

            def winId(window):
                if not window.created:
                    self.assertFalse(window.creating, "winId recursively creates Command from its own Win32 callback")
                    window.creating = True
                    order.append("create")
                    if installed is not None:
                        event = wintypes.MSG()
                        event.hWnd, event.message = window.hwnd, 0x81  # WM_NCCREATE
                        installed.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(event))
                    window.created = True
                    window.creating = False
                return window.hwnd

        def install(value):
            nonlocal installed
            installed = value
            order.append("install")
            event = wintypes.MSG()
            event.hWnd, event.message = 77, 0x18  # An unrelated window message.
            value.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(event))

        self.host.command = CreatingWindow(33)
        self.host.panel.app.installNativeEventFilter.side_effect = install
        self.native = self.module.FlightNative(self.host)
        self.assertEqual(order, ["create", "install"])

    def test_native_messages_never_query_a_potentially_creating_winid(self):
        self.host.command.winId = MagicMock(side_effect=AssertionError("Creating accessor in native callback"))
        self.host.panel.window.winId = MagicMock(side_effect=AssertionError("Creating Main accessor in native callback"))
        self.assertEqual(self.message(0x18, hwnd=77), (False, 0))
        self.assertEqual(self.message(0x18, hwnd=11), (False, 0))
        self.assertEqual(self.message(0x100, hwnd=33, wparam=0x41), (False, 0))
        self.assertIn(0x41, self.native.keys)
        self.native.cancel_context()
        self.native.foreground_changed()
        self.host.command.winId.assert_not_called()
        self.host.panel.window.winId.assert_not_called()

    def test_main_surface_recreation_cancels_capture_and_rebinds_cached_handle(self):
        self.native.capture_keys.add(0x41)
        destroyed = SimpleNamespace(type=lambda: QEvent.Type.PlatformSurface,
                                    surfaceEventType=lambda: QPlatformSurfaceEvent.SurfaceEventType.SurfaceAboutToBeDestroyed)
        self.native.main_surface.eventFilter(self.host.panel.window, destroyed)
        self.assertEqual(self.native.main_hwnd, 0)
        self.assertEqual(self.native.capture_keys, set())
        self.host.panel.cancelFlightHotkeyCapture.assert_called_once()
        self.host.panel.window.hwnd = 55
        created = SimpleNamespace(type=lambda: QEvent.Type.PlatformSurface,
                                  surfaceEventType=lambda: QPlatformSurfaceEvent.SurfaceEventType.SurfaceCreated)
        self.native.main_surface.eventFilter(self.host.panel.window, created)
        self.assertEqual(self.native.main_hwnd, 55)
        self.foreground = 55
        self.host.panel.flightHotkeyCapturing = True
        self.queued_modifiers.update((0x11, 0x12))
        self.assertEqual(self.message(0x101, hwnd=11, wparam=0x78), (False, 0))
        self.assertEqual(self.message(0x101, hwnd=55, wparam=0x78), (True, 0))

    def test_platform_surface_recreation_revokes_old_handle_and_rebinds_new(self):
        self.native.pending_toggle = self.context, (0x11, 0x79)
        self.native.waiting_close = True
        destroyed = SimpleNamespace(type=lambda: QEvent.Type.PlatformSurface,
                                    surfaceEventType=lambda: QPlatformSurfaceEvent.SurfaceEventType.SurfaceAboutToBeDestroyed)
        self.native.command_surface.eventFilter(self.host.command, destroyed)
        self.assertEqual(self.native.command_hwnd, 0)
        self.assertIsNone(self.native.pending_toggle)
        self.assertIsNone(self.host.close_intent)
        self.assertFalse(self.native.waiting_close)
        self.message(0x100, hwnd=33, wparam=0x41)
        self.assertEqual(self.native.keys, set())
        self.host.command.hwnd = 44
        created = SimpleNamespace(type=lambda: QEvent.Type.PlatformSurface,
                                  surfaceEventType=lambda: QPlatformSurfaceEvent.SurfaceEventType.SurfaceCreated)
        self.native.command_surface.eventFilter(self.host.command, created)
        self.assertEqual(self.native.command_hwnd, 44)
        self.message(0x100, hwnd=33, wparam=0x41)
        self.assertEqual(self.native.keys, set())
        self.message(0x100, hwnd=44, wparam=0x41)
        self.assertEqual(self.native.keys, {0x41})


if __name__ == "__main__":
    unittest.main()

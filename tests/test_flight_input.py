"""Deterministic input ownership/queue tests; real Win32 evidence is cockpit_windows.

The API boundary is stubbed, never a game or production input source. These tests
exercise admission generations, paired edges and close acknowledgements without
claiming to verify Windows asynchronous key-state or native delivery semantics.
"""

import ctypes
from ctypes import wintypes
from dataclasses import replace
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QAbstractNativeEventFilter


class Window:
    def __init__(self, hwnd):
        self.hwnd, self.visible = hwnd, False

    def winId(self):
        return self.hwnd

    def width(self):
        return 100

    def property(self, key):
        return 1.0

    def setVisible(self, value):
        self.visible = value

    def hide(self):
        self.visible = False

    def isVisible(self):
        return self.visible


class FlightInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui, cls.api = MagicMock(), MagicMock()
        cls.wc = SimpleNamespace(WM_TIMER=0x113, WM_LBUTTONDOWN=0x201,
                                 WM_LBUTTONUP=0x202, WM_MOUSEMOVE=0x200,
                                 WM_LBUTTONDBLCLK=0x203, WM_MOUSEACTIVATE=0x21,
                                 MA_NOACTIVATE=3, WM_MOUSELEAVE=0x2A3, VK_LBUTTON=1)
        stubs = {"win32api": cls.api, "win32gui": cls.gui, "win32con": cls.wc,
                 "win32process": MagicMock(), "pywintypes": SimpleNamespace(error=OSError)}
        # Use a private import name so later real Windows tests cannot inherit
        # this module's API stubs through sys.modules.
        name = "marvin.ui._flight_input_contract"
        path = Path(__file__).parents[1] / "src/marvin/ui/flight_windows.py"
        spec = importlib.util.spec_from_file_location(name, path)
        cls.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {**stubs, name: cls.module}):
            spec.loader.exec_module(cls.module)

    def setUp(self):
        self.gui.reset_mock()
        self.api.reset_mock()
        self.gui.GetForegroundWindow.return_value = 22
        self.gui.WindowFromPoint.return_value = 11
        self.gui.IsWindowVisible.return_value = True
        self.gui.GetWindowRect.return_value = (100, 100, 200, 150)
        self.gui.GetCursorPos.return_value = (150, 125)
        self.api.GetAsyncKeyState.return_value = 0
        self.api.GetSystemMetrics.return_value = 4
        self.user32, self.kernel32 = MagicMock(), MagicMock()
        self.user32.SetWindowsHookExW.return_value = 88
        self.user32.CallNextHookEx.return_value = 9
        self.user32.GetDoubleClickTime.return_value = 500
        self.user32.SetTimer.return_value = 1
        for item in (
            patch.object(ctypes, "WinDLL", side_effect=lambda name, **kw: self.user32 if name == "user32" else self.kernel32, create=True),
            patch.object(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, create=True),
            patch.object(ctypes, "get_last_error", return_value=5, create=True),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.guard = self.module.MouseGuard(77)
        self.guard.thread_id = 42
        self.offer = self.module.EntryOffer(11, (100, 100, 200, 150), 7,
                                           ("scope", "session", "revision", "navigation"),
                                           (22, 222, 333), ("layout",), 1, 33)

    def mouse(self, kind, point=(150, 125)):
        value = wintypes.POINT(*point)
        return self.guard._mouse(0, kind, ctypes.addressof(value))

    def events(self):
        values = []
        while not self.guard.events.empty():
            values.append(self.guard.events.get())
        return values

    def admit(self):
        self.guard.submit("offer", self.offer)
        self.guard._commands()
        self.events()

    def bridge(self):
        native = self.module.FlightNative.__new__(self.module.FlightNative)
        QAbstractNativeEventFilter.__init__(native)
        host = SimpleNamespace(entry=Window(11), command=Window(33),
                               target=SimpleNamespace(identity=self.offer.game, hwnd=22),
                               layout_key=self.offer.layout,
                               state=SimpleNamespace(target=lambda: self.offer.target),
                               complete_close=MagicMock(), sync=MagicMock())
        native.host, native.guard = host, self.guard
        native.entry, native.command, native.dispatch = 11, 33, 77
        native.offer, native.admission = None, 0
        native.active_gesture = native.dispatching_gesture = None
        native.pending_close, native.close_sequence = None, 0
        native.last_command_release, native.last_command_point = 0.0, None
        native.draining = False
        return native

    def fence(self, native, *, keyboard=False):
        self.gui.GetForegroundWindow.return_value = 33
        self.gui.WindowFromPoint.return_value = 33
        native.last_command_point = (150, 125)
        native.last_command_release = self.module.time.monotonic()
        native.closing_fence(keyboard=keyboard)
        self.guard._commands()

    def window_up(self, native):
        event = wintypes.MSG()
        event.hWnd, event.message = 33, self.wc.WM_LBUTTONUP
        self.assertEqual(native.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(event)), (False, 0))
        self.guard._commands()
        native.drain()

    def test_fast_pair_is_owned_and_queued_in_original_target_order(self):
        self.admit()
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN), 1)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 1)
        self.assertEqual(self.events(), [("begin", 1, self.offer), ("end", 1, self.offer, True)])
        self.assertFalse(self.guard.physical_down)
        self.assertIsNone(self.guard.gesture)
        self.user32.CallNextHookEx.assert_not_called()

    def test_outside_and_cut_corner_releases_cancel_but_stay_owned(self):
        for point in ((150, 175), (101, 101)):
            with self.subTest(point=point):
                self.admit()
                self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN), 1)
                self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP, point), 1)
                self.assertEqual(self.events()[-1][3], False)
                self.assertIsNone(self.guard.tail)

    def test_foreign_pair_crossing_entry_is_passed_without_adopting_its_up(self):
        self.admit()
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN, (20, 20)), 9)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 9)
        self.assertEqual(self.events(), [])
        self.assertIsNone(self.guard.gesture)

    def test_foreign_foreground_revokes_tail_and_cannot_start_old_visible_entry(self):
        self.admit()
        self.mouse(self.wc.WM_LBUTTONDOWN)
        self.mouse(self.wc.WM_LBUTTONUP)
        self.events()
        self.gui.GetForegroundWindow.return_value = 99
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN), 9)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 9)
        self.assertIsNone(self.guard.tail)
        self.assertEqual(self.events(), [])

    def test_revoke_cancels_intent_but_preserves_owned_release_until_unhook(self):
        self.admit()
        self.mouse(self.wc.WM_LBUTTONDOWN)
        self.guard.submit("cancel", None)
        self.guard.submit("offer", None)
        self.guard._commands()
        self.assertTrue(self.guard.handle)
        self.assertTrue(self.guard.gesture["cancelled"])
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 1)
        self.assertEqual(self.events()[-1], ("end", 1, self.offer, False))
        self.guard._commands()  # Maintenance wake, with no queued command.
        self.assertIsNone(self.guard.handle)

    def test_revision_change_cannot_open_new_fact_from_old_press(self):
        self.admit()
        self.mouse(self.wc.WM_LBUTTONDOWN)
        self.guard.submit("offer", replace(self.offer, target=("new",), generation=2))
        self.guard._commands()
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 1)
        self.assertEqual(self.events()[-1], ("end", 1, self.offer, False))

    def test_revoke_reoffer_aba_needs_its_own_admission_ack(self):
        native = self.bridge()
        native.present_entry(True)
        self.guard._commands()
        native.present_entry(True)
        self.assertTrue(native.host.entry.isVisible())
        previous = self.guard.ready_offer
        native.hide_entry()
        native.present_entry(True)
        self.assertFalse(native.host.entry.isVisible())
        self.assertNotEqual(native.offer.generation, previous.generation)
        self.guard._commands()
        native.present_entry(True)
        self.assertTrue(native.host.entry.isVisible())

    def test_failed_hook_cannot_admit_entry(self):
        native = self.bridge()
        self.user32.SetWindowsHookExW.return_value = 0
        native.present_entry(True)
        self.guard._commands()
        native.present_entry(True)
        self.assertFalse(native.host.entry.isVisible())

    def test_foreign_down_during_hook_install_does_not_admit_new_hit_zone(self):
        native = self.bridge()
        def install(*args):
            self.api.GetAsyncKeyState.return_value = 0x8000
            return 88
        self.user32.SetWindowsHookExW.side_effect = install
        native.present_entry(True)
        self.guard._commands()
        native.present_entry(True)
        self.assertTrue(self.guard.handle)
        self.assertFalse(native.host.entry.isVisible())
        self.assertIsNone(self.guard.gesture)

    def test_close_waits_for_window_owned_up_even_after_tail_expiry(self):
        native = self.bridge()
        self.api.GetAsyncKeyState.return_value = 0x8000
        self.fence(native)
        native.drain()
        native.host.complete_close.assert_not_called()
        self.assertTrue(self.guard.closing_wait)
        self.guard.tail = (self.guard.tail[0], 0, *self.guard.tail[2:])
        self.guard._expire()
        self.assertTrue(self.guard.handle, "Pending close lost protection on tail expiry")
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 9)
        self.guard.notify("fence_ready", native.pending_close, True)
        native.drain()
        native.host.complete_close.assert_not_called()
        self.window_up(native)
        native.host.complete_close.assert_called_once()

    def test_newer_foreign_down_invalidates_queued_close_ack(self):
        native = self.bridge()
        self.fence(native)
        self.gui.WindowFromPoint.return_value = 99
        self.gui.GetForegroundWindow.return_value = 99
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN), 9)
        native.drain()
        native.host.complete_close.assert_not_called()
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 9)
        native.cancel_close()
        self.guard._commands()
        self.assertIsNone(self.guard.closing)

    def test_new_command_down_during_close_is_owned_through_hidden_release(self):
        native = self.bridge()
        self.fence(native)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN, (250, 250)), 1)
        native.drain()
        native.host.complete_close.assert_called_once()
        self.guard._commands()
        self.gui.WindowFromPoint.return_value = 22
        self.gui.GetForegroundWindow.return_value = 22
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP, (250, 250)), 1)

    def test_layout_cancel_during_completed_close_preserves_finite_fence(self):
        native = self.bridge()
        native.host.complete_close.side_effect = native.cancel
        self.fence(native)
        native.drain()
        self.guard._commands()
        self.assertIsNone(self.guard.closing)
        self.assertEqual(self.guard.tail[2], -1)
        self.assertTrue(self.guard.handle)

    def test_context_revoke_during_close_discards_fence_and_continuation(self):
        native = self.bridge()
        native.host.complete_close.side_effect = lambda: native.cancel(context=True)
        self.fence(native)
        native.drain()
        self.guard._commands()
        self.assertIsNone(self.guard.tail)
        self.assertIsNone(self.guard.closing)
        self.assertIsNone(self.guard.handle)

    def test_main_handoff_retains_only_completed_close_tail_until_disable(self):
        native = self.bridge()
        self.fence(native)
        native.drain()
        self.guard._commands()
        self.gui.GetForegroundWindow.return_value = 77
        native.cancel(context=True, preserve_close=True)
        self.guard._commands()
        self.assertEqual(self.guard.tail[2], -1)
        native.cancel(context=True)
        self.guard._commands()
        self.assertIsNone(self.guard.tail)
        self.assertIsNone(self.guard.handle)

    def test_escape_held_barrier_has_no_post_close_hit_zone(self):
        native = self.bridge()
        self.api.GetAsyncKeyState.return_value = 0x8000
        self.fence(native, keyboard=True)
        native.drain()
        native.host.complete_close.assert_not_called()
        self.assertIsNone(self.guard.tail)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 9)
        self.window_up(native)
        native.host.complete_close.assert_called_once()
        self.guard._commands()
        self.assertIsNone(self.guard.handle)
        self.assertIsNone(self.guard.tail)

    def test_disable_revokes_inactive_tail_but_keeps_already_owned_second_up(self):
        self.admit()
        self.mouse(self.wc.WM_LBUTTONDOWN)
        self.mouse(self.wc.WM_LBUTTONUP)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONDOWN), 1)
        self.guard.submit("cancel", None)
        self.guard.submit("offer", None)
        self.guard._commands()
        self.assertIsNone(self.guard.tail)
        self.assertTrue(self.guard.handle)
        self.assertEqual(self.mouse(self.wc.WM_LBUTTONUP), 1)
        self.guard._commands()
        self.assertIsNone(self.guard.handle)


if __name__ == "__main__":
    unittest.main()

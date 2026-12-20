"""Win32 game identity and an assigned Command hotkey; no input hooks.

HUD is passive. Command completes its own keyboard/mouse input before returning
focus; a short Qt timer exists only while an explicit handoff is pending.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

import win32api
import win32gui as gui
import win32process
import pywintypes
from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, QRect, QTimer
from PySide6.QtGui import QPlatformSurfaceEvent

from .flight_hotkey import KEYS, chord_keys, parse_hotkey
from .placement import screen_for_monitor


@dataclass(frozen=True)
class GameWindow:
    hwnd: int
    pid: int
    started: int
    screen: object
    area: QRect
    physical: tuple

    @property
    def identity(self):
        return self.hwnd, self.pid, self.started


class NativeDesktop:
    def __init__(self, app):
        self.app = app
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4

    def foreground(self):
        return gui.GetForegroundWindow()

    def same_process(self, target):
        # Alt+Tab may minimize an exclusive game. Keep its identity while it
        # is iconic, but never carry the reading session across process exit.
        try:
            if not gui.IsWindow(target.hwnd) or win32process.GetWindowThreadProcessId(target.hwnd)[1] != target.pid:
                return False
            process = self.kernel.OpenProcess(0x1000, False, target.pid)
            if not process:
                return False
            try:
                return self._created(process) == target.started
            finally:
                self.kernel.CloseHandle(process)
        except (pywintypes.error, OSError):
            return False

    def _created(self, process):
        stamps = [wintypes.FILETIME() for _ in range(4)]
        if self.kernel.GetProcessTimes(process, *(ctypes.byref(s) for s in stamps)):
            return stamps[0].dwHighDateTime << 32 | stamps[0].dwLowDateTime
        return None

    def game(self, hwnd=None, *, any_process=False):
        hwnd = hwnd or self.foreground()
        try:
            if not hwnd or not gui.IsWindow(hwnd) or not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd):
                return None
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            process = self.kernel.OpenProcess(0x1000, False, pid)
            if not process:
                return None
            try:
                name, count = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
                if not self.kernel.QueryFullProcessImageNameW(process, 0, name, ctypes.byref(count)):
                    return None
                if not any_process and name.value.rsplit("\\", 1)[-1].casefold() not in {"elitedangerous64.exe", "elitedangerous.exe"}:
                    return None
                started = self._created(process)
                if started is None:
                    return None
            finally:
                self.kernel.CloseHandle(process)
            monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
            screen = screen_for_monitor(self.app.screens(), monitor)
            if screen is None:
                return None
            left, top = gui.ClientToScreen(hwnd, (0, 0))
            _, _, width, height = gui.GetClientRect(hwnd)
            right, bottom = gui.ClientToScreen(hwnd, (width, height))
            width, height = right - left, bottom - top
            ratio = screen.devicePixelRatio()
            origin = screen.geometry().topLeft()
            area = QRect(origin.x() + round((left - monitor["Monitor"][0]) / ratio),
                         origin.y() + round((top - monitor["Monitor"][1]) / ratio),
                         round(width / ratio), round(height / ratio)).intersected(screen.availableGeometry())
            if area.width() < 240 or area.height() < 160:
                return None
            return GameWindow(hwnd, pid, started, screen, area, (left, top, right, bottom))
        except (pywintypes.error, OSError):
            return None

    def restore(self, target, command, *, any_process=False):
        # Closing a stale/hidden Command must never steal another app's focus.
        if not target:
            return False
        current = self.game(target.hwnd, any_process=any_process)
        if current and current.identity == target.identity and self.foreground() == int(command.winId()):
            try:
                gui.SetForegroundWindow(current.hwnd)
                return True
            except pywintypes.error:
                pass
        return False


_MOUSE_KEYS = (0x01, 0x02, 0x04, 0x05, 0x06)
_DOWN = {0x201: 1, 0x203: 1, 0x204: 2, 0x206: 2, 0x207: 4, 0x209: 4}
_UP = {0x202: 1, 0x205: 2, 0x208: 4}


class FlightSurface(QObject):
    """Cache only an existing platform surface, never create one from Win32."""

    def __init__(self, window, native, attribute):
        super().__init__(window)
        self.native, self.attribute = native, attribute

    def eventFilter(self, window, event):
        if not self.native.disposed and event.type() == QEvent.Type.PlatformSurface:
            if event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceEventType.SurfaceCreated:
                setattr(self.native, self.attribute, int(window.winId()))
            else:
                setattr(self.native, self.attribute, 0)
                if self.attribute == "command_hwnd":
                    self.native.cancel_context()
                    self.native.host.close_intent = None
                else:
                    self.native.clear_capture()
                    self.native.host.panel.cancelFlightHotkeyCapture()
        return False


class FlightNative(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.api.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self.api.RegisterHotKey.restype = wintypes.BOOL
        self.api.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self.api.UnregisterHotKey.restype = wintypes.BOOL
        self.identifier = None
        self.next_identifier = 0x4105  # EmergencyKey owns 0x4104.
        self.active_hotkey = ""
        self.modifiers = self.key = 0
        self.quarantine = ()
        self.pending_toggle = None
        self.waiting_close = False
        self.close_keys = ()
        self.buttons, self.keys = set(), set()
        self.capture_keys = set()
        self.disposed = False
        self.timer = QTimer(host)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.poll)
        # winId() creates a platform window. Complete that creation before our
        # native filter can receive its WM_NCCREATE / WM_CREATE callbacks.
        self.command_hwnd = int(host.command.winId())
        self.main_hwnd = int(host.panel.window.winId())
        self.command_surface = FlightSurface(host.command, self, "command_hwnd")
        self.main_surface = FlightSurface(host.panel.window, self, "main_hwnd")
        host.command.installEventFilter(self.command_surface)
        host.panel.window.installEventFilter(self.main_surface)
        host.panel.flightHotkeyCapturingChanged.connect(self.clear_capture)
        host.panel.app.installNativeEventFilter(self)
        # This observes foreground changes; it never intercepts input.
        self.event_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                           ctypes.c_long, ctypes.c_long, wintypes.DWORD, wintypes.DWORD)
        self.event_callback = self.event_type(lambda *_: QTimer.singleShot(0, self.foreground_changed))
        self.api.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                           self.event_type, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        self.api.SetWinEventHook.restype = wintypes.HANDLE
        self.api.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        self.foreground_hook = self.api.SetWinEventHook(3, 3, None, self.event_callback, 0, 0, 0)

    def configure_hotkey(self, value):
        try:
            modifiers, key, canonical = parse_hotkey(value)
        except ValueError as exc:
            return str(exc)
        if self.identifier is not None and canonical == self.active_hotkey:
            return ""
        identifier = self.next_identifier
        if identifier == self.identifier:
            identifier = 0x4105 if identifier == 0xBFFF else identifier + 1
        self.next_identifier = 0x4105 if identifier == 0xBFFF else identifier + 1
        if not self.api.RegisterHotKey(None, identifier, modifiers | 0x4000, key):
            error = ctypes.get_last_error()
            if error == 1409:
                return f"{canonical} уже занято другим приложением или действием Marvin. Выберите другое сочетание."
            return f"Не удалось зарегистрировать {canonical}: ошибка Windows {error}."
        previous = self.identifier
        if previous is not None and not self.api.UnregisterHotKey(None, previous):
            error = ctypes.get_last_error()
            self.api.UnregisterHotKey(None, identifier)
            return f"Не удалось заменить сочетание: ошибка Windows {error}. Предыдущее назначение сохранено."
        self.identifier, self.active_hotkey = identifier, canonical
        self.modifiers, self.key = modifiers, key
        self.pending_toggle = None
        self.quarantine = chord_keys(modifiers, key)
        self._schedule()
        return ""

    @staticmethod
    def down(keys):
        return any(win32api.GetAsyncKeyState(key) & 0x8000 for key in keys)

    def _schedule(self):
        needed = self.pending_toggle is not None or self.waiting_close or bool(self.quarantine)
        if needed and not self.timer.isActive():
            self.timer.start()
        elif not needed:
            self.timer.stop()

    def foreground_changed(self):
        if self.disposed:
            return
        if gui.GetForegroundWindow() != self.command_hwnd:
            self.keys.clear()
            self.buttons.clear()
        self.host.sync()
        self.poll()

    def queue_toggle(self):
        if self.quarantine or self.pending_toggle is not None:
            return
        context = self.host.toggle_context()
        if context is not None:
            self.pending_toggle = context, chord_keys(self.modifiers, self.key)
            self._schedule()

    def request_close(self, *, keyboard=False):
        self.pending_toggle = None
        self.waiting_close = True
        self.close_keys = chord_keys(self.modifiers, self.key) if keyboard and self.identifier is not None else ()
        self._schedule()

    def owns_input(self):
        return bool(self.buttons or self.keys or self.down(_MOUSE_KEYS))

    def cancel_close(self):
        self.waiting_close = False
        self.close_keys = ()
        self._schedule()

    def cancel_context(self):
        self.pending_toggle = None
        self.cancel_close()
        if gui.GetForegroundWindow() != self.command_hwnd:
            self.keys.clear()
            self.buttons.clear()

    def poll(self):
        if self.disposed:
            return
        foreground = gui.GetForegroundWindow()
        if self.quarantine and not self.down(self.quarantine):
            self.quarantine = ()
        if self.pending_toggle is not None:
            context, keys = self.pending_toggle
            expected = context[1][0] if context[0] == "game" else context[1]
            if foreground != expected or context[2] != self.host.state.scope:
                self.pending_toggle = None
            elif not self.down((*keys, *_MOUSE_KEYS)) and not (context[0] == "command" and (self.keys or self.buttons)):
                self.pending_toggle = None
                self.host.toggle(expected=context)
        if self.waiting_close:
            if not self.host.command.isVisible() or foreground != self.command_hwnd:
                self.waiting_close = False
                self.host.close_intent = None
                self.host.sync()
            elif not self.buttons and not self.keys and not self.down((*self.close_keys, *_MOUSE_KEYS)):
                self.waiting_close = False
                self.host.complete_close()
        self._schedule()

    def clear_capture(self):
        self.capture_keys.clear()

    def capture_key(self, event):
        if (not self.main_hwnd or event.hWnd != self.main_hwnd
                or not getattr(self.host.panel, "flightHotkeyCapturing", False)
                or gui.GetForegroundWindow() != self.main_hwnd):
            return False
        if event.message in (0x100, 0x104):
            self.capture_keys.add(event.wParam)
        elif event.message in (0x101, 0x105):
            seen_down = event.wParam in self.capture_keys
            self.capture_keys.discard(event.wParam)
            key = next((name for name, code in KEYS.items() if code == event.wParam), None)
            if key and not seen_down:
                # RegisterHotKey can consume DOWN. Qt then drops the orphan UP,
                # so complete this explicit local edit before its key mapper.
                # Queue state survives even when physical keys are already up.
                names = [name for name, vk in (("Ctrl", 0x11), ("Alt", 0x12), ("Shift", 0x10))
                         if win32api.GetKeyState(vk) & 0x8000]
                if any(win32api.GetKeyState(vk) & 0x8000 for vk in (0x5B, 0x5C)):
                    names.append("Win")
                try:
                    _, _, candidate = parse_hotkey("+".join((*names, key)),
                                                   allow_function=getattr(self.host.panel, "assistant_key_capture", False))
                except ValueError:
                    return False
                self.host.panel.captureRegisteredFlightHotkey(candidate)
                return True
        return False

    def nativeEventFilter(self, kind, pointer):
        if not bytes(kind).startswith(b"windows") or self.disposed:
            return False, 0
        event = wintypes.MSG.from_address(int(pointer))
        if event.message == 0x0312 and event.wParam == self.identifier:
            if (event.lParam & 0xF) != self.modifiers or (event.lParam >> 16) & 0xFFFF != self.key:
                return True, 0
            if getattr(self.host.panel, "flightHotkeyCapturing", False):
                self.pending_toggle = None
                self.quarantine = chord_keys(self.modifiers, self.key)
                self._schedule()
                self.host.panel.captureRegisteredFlightHotkey(self.active_hotkey)
            else:
                self.queue_toggle()
            return True, 0
        if self.capture_key(event):
            return True, 0
        if event.hWnd != self.command_hwnd:
            return False, 0
        if event.message in _DOWN:
            self.buttons.add(_DOWN[event.message])
        elif event.message in _UP:
            self.buttons.discard(_UP[event.message])
        elif event.message in (0x20B, 0x20D, 0x20C):
            button = 0x05 if (event.wParam >> 16) == 1 else 0x06
            if event.message == 0x20C:
                self.buttons.discard(button)
            else:
                self.buttons.add(button)
        elif event.message in (0x100, 0x104):
            self.keys.add(event.wParam)
        elif event.message in (0x101, 0x105):
            self.keys.discard(event.wParam)
        elif event.message in (0x1F, 0x215):  # WM_CANCELMODE / WM_CAPTURECHANGED
            self.buttons.clear()
        elif event.message == 0x08:  # WM_KILLFOCUS: never restore a different app.
            QTimer.singleShot(0, self.foreground_changed)
        # Qt keeps its normal grab and receives all of Command's own input.
        return False, 0

    def close(self):
        if self.disposed:
            return
        self.disposed = True
        self.timer.stop()
        self.pending_toggle = None
        self.waiting_close = False
        if self.identifier is not None:
            self.api.UnregisterHotKey(None, self.identifier)
            self.identifier = None
        if self.foreground_hook:
            self.api.UnhookWinEvent(self.foreground_hook)
        self.host.panel.app.removeNativeEventFilter(self)
        self.host.command.removeEventFilter(self.command_surface)
        self.command_surface.deleteLater()
        self.host.panel.window.removeEventFilter(self.main_surface)
        self.main_surface.deleteLater()
        self.host.panel.flightHotkeyCapturingChanged.disconnect(self.clear_capture)
        self.clear_capture()

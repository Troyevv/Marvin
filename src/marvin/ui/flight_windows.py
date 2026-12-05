"""Win32 ownership, foreground identity and bounded explicit mouse gestures.

No input is generated. The short mouse hook exists only between an explicit
button press/release (and its double-click tail). It prevents an orphan release
from reaching the game when a nonactivating button loses capture or is hidden.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import time

import win32api
import win32con as wc
import win32gui as gui
import win32process
import pywintypes
from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QPoint, QRect, QTimer, Signal, Qt

from .placement import screen_for_monitor


class TrackMouse(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("window", wintypes.HWND), ("hover", wintypes.DWORD)]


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

    def button_down(self):
        return bool(win32api.GetAsyncKeyState(wc.VK_LBUTTON) & 0x8000)

    def game(self, hwnd=None):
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
                if name.value.rsplit("\\", 1)[-1].casefold() not in {"elitedangerous64.exe", "elitedangerous.exe"}:
                    return None
                stamps = [wintypes.FILETIME() for _ in range(4)]
                if not self.kernel.GetProcessTimes(process, *(ctypes.byref(s) for s in stamps)):
                    return None
                started = stamps[0].dwHighDateTime << 32 | stamps[0].dwLowDateTime
            finally:
                self.kernel.CloseHandle(process)
            monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
            screen = screen_for_monitor(self.app.screens(), monitor)
            if screen is None:
                return None
            left, top = gui.ClientToScreen(hwnd, (0, 0))
            _, _, width, height = gui.GetClientRect(hwnd)
            ratio = screen.devicePixelRatio()
            origin = screen.geometry().topLeft()
            area = QRect(origin.x() + round((left - monitor["Monitor"][0]) / ratio),
                         origin.y() + round((top - monitor["Monitor"][1]) / ratio),
                         round(width / ratio), round(height / ratio)).intersected(screen.availableGeometry())
            if area.width() < 240 or area.height() < 160:
                return None
            return GameWindow(hwnd, pid, started, screen, area, (left, top, left + width, top + height))
        except (pywintypes.error, OSError):
            return None

    def restore(self, target, command):
        # Closing a stale/hidden Command must never steal another app's focus.
        current = self.game(target.hwnd) if target else None
        if current and current.identity == target.identity and self.foreground() == int(command.winId()):
            try:
                gui.SetForegroundWindow(current.hwnd)
                return True
            except pywintypes.error:
                pass
        return False


class MouseGuard(QObject):
    released = Signal(int, int, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        self.api.SetWindowsHookExW.argtypes = [ctypes.c_int, self.callback_type, wintypes.HINSTANCE, wintypes.DWORD]
        self.api.SetWindowsHookExW.restype = wintypes.HANDLE
        self.api.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        self.api.CallNextHookEx.restype = ctypes.c_ssize_t
        self.api.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        self.api.GetDoubleClickTime.restype = wintypes.UINT
        self.callback = self.callback_type(self._mouse)
        self.handle = None
        self.phase = ""
        self.box = (0, 0, 0, 0)
        self.cut = 0
        self.cancelled = False
        self.tail_down = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)

    def _install(self):
        if not self.handle:
            self.handle = self.api.SetWindowsHookExW(14, self.callback, None, 0)
        return bool(self.handle)

    def arm(self, box, cut=0):
        self.stop()
        if not self._install():
            return False
        self.box, self.cut, self.phase, self.cancelled = box, cut, "held", False
        # A stuck physical button may not keep an input hook alive indefinitely.
        self.timer.start(10000)
        return True

    def fence(self, box):
        if not self._install():
            return
        self.phase, self.box, self.cut, self.tail_down = "tail", box, 0, False
        self.timer.start(self.api.GetDoubleClickTime() + 40)

    def stop(self):
        self.timer.stop()
        if self.handle:
            self.api.UnhookWindowsHookEx(self.handle)
        self.handle, self.phase, self.tail_down = None, "", False

    def _timeout(self):
        if self.phase == "held" or self.tail_down:
            if win32api.GetAsyncKeyState(wc.VK_LBUTTON) & 0x8000:
                self.cancelled = True
                self.timer.start(1000)
                return  # Still absorb the matching release, even after cancellation.
        if self.phase == "held":
            self.released.emit(0, 0, False)
        self.stop()

    def _inside(self, x, y):
        l, t, r, b = self.box
        return (l <= x < r and t <= y < b
                and x - l + y - t >= self.cut
                and r - x + y - t >= self.cut
                and r - x + b - y >= self.cut
                and x - l + b - y >= self.cut)

    def _mouse(self, code, message, pointer):
        # MSLLHOOKSTRUCT begins with POINT. No IO, drawing, or game queries here.
        if code >= 0 and self.phase:
            point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
            inside = self._inside(point.x, point.y)
            if self.phase == "held":
                if message == wc.WM_MOUSEMOVE and not inside:
                    self.cancelled = True
                if message == wc.WM_LBUTTONUP:
                    valid = inside and not self.cancelled
                    self.phase = "releasing"
                    self.released.emit(point.x, point.y, valid)
                    return 1
                if message in (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONDBLCLK):
                    return 1
            elif self.phase == "tail":
                if message == wc.WM_LBUTTONDOWN and inside:
                    self.tail_down = True
                    return 1
                if message == wc.WM_LBUTTONUP and self.tail_down:
                    self.tail_down = False
                    return 1
        return self.api.CallNextHookEx(self.handle, code, message, pointer)


class FlightNative(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.entry = int(host.entry.winId())
        self.command = int(host.command.winId())
        self.releasing = False
        self.guard = MouseGuard(host)
        self.guard.released.connect(self.finish, Qt.ConnectionType.QueuedConnection)
        host.entry.setProperty("nativeInput", True)
        host.panel.app.installNativeEventFilter(self)
        # Foreground changes hide a flight surface without waiting for the IPC tick.
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.event_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, ctypes.c_long, ctypes.c_long, wintypes.DWORD, wintypes.DWORD)
        self.event_callback = self.event_type(lambda *_: QTimer.singleShot(0, host.sync))
        self.api.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, self.event_type, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        self.api.SetWinEventHook.restype = wintypes.HANDLE
        self.api.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        self.api.TrackMouseEvent.argtypes = [ctypes.POINTER(TrackMouse)]
        self.foreground_hook = self.api.SetWinEventHook(3, 3, None, self.event_callback, 0, 0, 0)
        self.last_command_release = 0.0
        self.last_command_point = None

    def nativeEventFilter(self, kind, pointer):
        if not bytes(kind).startswith(b"windows"):
            return False, 0
        event = wintypes.MSG.from_address(int(pointer))
        if event.hWnd == self.command and event.message == wc.WM_LBUTTONUP:
            self.last_command_release = time.monotonic()
            self.last_command_point = gui.GetCursorPos()
        if event.hWnd != self.entry:
            return False, 0
        if event.message == wc.WM_MOUSEACTIVATE:
            return True, wc.MA_NOACTIVATE
        if event.message == wc.WM_MOUSEMOVE:
            self.host.entry.setProperty("nativeHovered", True)
            tracking = TrackMouse(ctypes.sizeof(TrackMouse), 2, self.entry, 0)
            self.api.TrackMouseEvent(ctypes.byref(tracking))
        if event.message == wc.WM_MOUSELEAVE:
            self.host.entry.setProperty("nativeHovered", False)
        if event.message in (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONDBLCLK):
            box = gui.GetWindowRect(self.entry)
            cut = round(7 * self.host.entry.property("contentScale")
                        * (box[2] - box[0]) / max(1, self.host.entry.width()))
            # Even a newly invalid target owns the release of this down. It
            # must not leak into Elite while the stale entry is being hidden.
            if not self.guard.arm(box, cut):
                return True, 0
            if self.host.begin():
                gui.SetCapture(self.entry)
            else:
                self.guard.cancelled = True
            return True, 0
        if event.message == wc.WM_LBUTTONUP:
            # Normally consumed by the guard before it enters the window queue.
            self.finish(*gui.GetCursorPos(), False)
            return True, 0
        if event.message in (wc.WM_CAPTURECHANGED, wc.WM_CANCELMODE) and not self.releasing:
            self.guard.cancelled = True
            self.host.cancel()
        return False, 0

    def finish(self, x, y, inside):
        self.releasing = True
        try:
            if gui.GetCapture() == self.entry:
                gui.ReleaseCapture()
        finally:
            self.releasing = False
        opened = self.host.end(inside)
        if opened:
            # Only a completed opening changes the window below the pointer.
            self.guard.fence(self.guard.box)
        else:
            self.guard.stop()

    def closing_fence(self):
        if self.last_command_point and time.monotonic() - self.last_command_release < .15:
            x, y = self.last_command_point
            dx, dy = max(4, win32api.GetSystemMetrics(36)), max(4, win32api.GetSystemMetrics(37))
            self.guard.fence((x - dx, y - dy, x + dx + 1, y + dy + 1))

    def close(self):
        self.guard.stop()
        if self.foreground_hook:
            self.api.UnhookWinEvent(self.foreground_hook)
        self.host.panel.app.removeNativeEventFilter(self)

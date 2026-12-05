"""Win32 ownership, foreground identity and bounded explicit mouse gestures.

No input is generated. A dedicated thread owns the mouse hook while Entry is
admitted, or until its owned release / finite double-click tail completes. Both
down and up are intercepted before they can enter the game or its async state.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, replace
import time
import queue
import threading

import win32api
import win32con as wc
import win32gui as gui
import win32process
import pywintypes
from PySide6.QtCore import QAbstractNativeEventFilter, QRect, QTimer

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


# These messages only drain our private in-process queues. They carry no action
# or telemetry supplied by another process.
_WAKE = 0x8000 + 213
_COMMAND = 0x8000 + 214


@dataclass(frozen=True)
class EntryOffer:
    hwnd: int
    box: tuple
    cut: int
    target: tuple
    game: tuple
    layout: tuple
    generation: int
    command: int

    def inside(self, x, y):
        l, t, r, b = self.box
        return (l <= x < r and t <= y < b
                and x - l + y - t >= self.cut
                and r - x + y - t >= self.cut
                and r - x + b - y >= self.cut
                and x - l + b - y >= self.cut)


class MouseGuard(threading.Thread):
    """A dedicated Win32 pump; the hook never calls Qt or a domain service.

    Admission installs the hook before the entry can appear. Both halves of an
    owned click are suppressed, so neither a queued fast click nor polling
    GetAsyncKeyState can expose its down to the game. Other input is passed on.
    """

    def __init__(self, dispatch):
        super().__init__(name="covas-input", daemon=True)
        self.dispatch = dispatch
        self.commands = queue.SimpleQueue()
        self.events = queue.SimpleQueue()
        self.thread_id = 0
        self.handle = None
        self.offer = self.ready_offer = None
        self.gesture = None
        self.tail = None
        self.closing = None
        self.closing_wait = False
        self.phase = ""
        self.physical_down = False
        self.sequence = 0
        self.stopping = False
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        self.api.SetWindowsHookExW.argtypes = [ctypes.c_int, self.callback_type, wintypes.HINSTANCE, wintypes.DWORD]
        self.api.SetWindowsHookExW.restype = wintypes.HANDLE
        self.api.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        self.api.CallNextHookEx.restype = ctypes.c_ssize_t
        self.api.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        self.api.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.api.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.api.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self.api.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        self.api.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        self.api.DispatchMessageW.restype = ctypes.c_ssize_t
        self.api.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        self.api.SetTimer.restype = ctypes.c_size_t
        self.api.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        self.api.GetDoubleClickTime.restype = wintypes.UINT
        self.api.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        self.api.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        self.callback = self.callback_type(self._mouse)
        self.timer = 0

    def submit(self, *command):
        self.commands.put(command)
        if self.thread_id:
            self.api.PostThreadMessageW(self.thread_id, _COMMAND, 0, 0)

    def notify(self, *event):
        self.events.put(event)
        self.api.PostMessageW(self.dispatch, _WAKE, 0, 0)

    def run(self):
        self.api.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        message = wintypes.MSG()
        self.api.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
        self.thread_id = self.kernel.GetCurrentThreadId()
        self.api.PostThreadMessageW(self.thread_id, _COMMAND, 0, 0)
        try:
            while not self.stopping and self.api.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == _COMMAND:
                    self._commands()
                elif message.message == wc.WM_TIMER:
                    self._expire()
                else:
                    self.api.DispatchMessageW(ctypes.byref(message))
        finally:
            self.offer = self.ready_offer = None
            self._unhook()
            self.thread_id = 0

    def _unhook(self):
        if self.timer:
            self.api.KillTimer(None, self.timer)
            self.timer = 0
        if self.handle:
            self.api.UnhookWindowsHookEx(self.handle)
            self.handle = None

    def _refresh(self):
        needed = self.offer is not None or self.gesture is not None or self.tail is not None or self.closing is not None
        if needed and not self.handle:
            self.handle = self.api.SetWindowsHookExW(14, self.callback, None, 0)
            if not self.gesture:
                # Sample after installation: a down in the installation gap
                # already belongs to its normal window, never to a new Entry.
                self.physical_down = bool(win32api.GetAsyncKeyState(wc.VK_LBUTTON) & 0x8000)
        elif not needed:
            self._unhook()
        self.ready_offer = self.offer if self.handle else None
        self.phase = "held" if self.gesture else "tail" if self.tail else ""
        if self.timer:
            self.api.KillTimer(None, self.timer)
            self.timer = 0
        deadlines = ([self.tail[1]] if self.tail else [])
        if self.gesture and not self.gesture["cancelled"]:
            deadlines.append(self.gesture["deadline"])
        if deadlines and self.handle:
            delay = max(1, round((min(deadlines) - time.monotonic()) * 1000))
            self.timer = self.api.SetTimer(None, 0, delay, None)

    def _commands(self):
        while not self.commands.empty():
            command = self.commands.get()
            kind = command[0]
            if kind == "offer":
                offer = command[1]
                if offer != self.offer and self.gesture:
                    self.gesture["cancelled"] = True
                self.offer = offer
                self._refresh()
                self.notify("ready", offer, bool(self.handle), ctypes.get_last_error() if not self.handle else 0)
            elif kind == "cancel":
                if command[1] is None:
                    keep_close = (len(command) > 2 and command[2] and self.tail is not None
                                  and self.tail[2] < 0 and gui.GetForegroundWindow() == self.dispatch
                                  and self.dispatch in self.tail[3])
                    if not keep_close:
                        self.tail = None
                    self.closing = None
                    self.closing_wait = False
                if self.gesture and (command[1] is None or command[1] == self.gesture["id"]):
                    self.gesture["cancelled"] = True
            elif kind == "complete":
                if not command[2] and self.tail and self.tail[2] == command[1]:
                    self.tail = None
                if not command[2] and self.closing and self.closing[0] == command[1]:
                    self.closing = None
                    self.closing_wait = False
            elif kind == "fence":
                self.closing = command[1:]
                self._close_tail()
                self._refresh()
                self.closing_wait = self.physical_down and self.gesture is None
                self.notify("fence_ready", command[1], bool(self.handle))
            elif kind == "fence_release" and self.closing and command[1] == self.closing[0]:
                # Only the GUI's actual Command WM_UP can acknowledge an up
                # whose down preceded hook installation. LL_UP alone runs
                # before the normal window message has been delivered.
                self._close_tail()
                self.closing_wait = self.physical_down and self.gesture is None
                self.notify("fence_ready", command[1], bool(self.handle))
            elif kind == "closed" and self.closing and command[1] == self.closing[0]:
                self._close_tail()
                self.closing = None
                self.closing_wait = False
            elif kind == "close":
                self.stopping = True
                self.offer = self.tail = self.gesture = self.closing = None
            self._refresh()
        self._refresh()

    def _close_tail(self):
        cookie, box, foregrounds = self.closing
        self.tail = (box, time.monotonic() + self.api.GetDoubleClickTime() / 1000 + .04, cookie, foregrounds) if box is not None else None

    def _expire(self):
        now = time.monotonic()
        if self.tail and self.tail[1] <= now:
            self.tail = None
        if self.gesture and self.gesture["deadline"] <= now:
            # Losing opening intent does not surrender the matching release.
            self.gesture["cancelled"] = True
            self.notify("cancel", self.gesture["id"])
        self._refresh()

    def _mouse(self, code, message, pointer):
        if code < 0:
            return self.api.CallNextHookEx(self.handle, code, message, pointer)
        # Do not parse or enqueue ordinary movement. The game owns that traffic.
        if message not in (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP, wc.WM_MOUSEMOVE):
            return self.api.CallNextHookEx(self.handle, code, message, pointer)
        if message == wc.WM_MOUSEMOVE and not self.gesture:
            return self.api.CallNextHookEx(self.handle, code, message, pointer)
        point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
        x, y = point.x, point.y
        if message == wc.WM_LBUTTONDOWN:
            self.physical_down = True
            if self.gesture:
                return 1
            now = time.monotonic()
            tail = self.tail
            foreground = gui.GetForegroundWindow()
            if tail and foreground not in tail[3]:
                self.tail = tail = None
                self.api.PostThreadMessageW(self.thread_id, _COMMAND, 0, 0)
            in_tail = tail and now < tail[1] and tail[0][0] <= x < tail[0][2] and tail[0][1] <= y < tail[0][3]
            offer = self.offer
            own = (offer is not None and foreground == offer.game[0] and offer.inside(x, y)
                   and gui.IsWindowVisible(offer.hwnd) and gui.WindowFromPoint((x, y)) == offer.hwnd)
            closing = self.closing
            closing_hit = (closing is not None and foreground in closing[2]
                           and gui.IsWindowVisible(closing[2][0]) and gui.WindowFromPoint((x, y)) == closing[2][0])
            if own or in_tail or closing_hit:
                self.sequence += 1
                self.gesture = {"id": self.sequence, "offer": offer if own and not in_tail and not closing_hit else None,
                                "cancelled": not own or bool(in_tail) or bool(closing_hit),
                                "deadline": now + 10}
                self.phase = "held"
                if self.gesture["offer"] is not None:
                    self.notify("begin", self.sequence, offer)
                self.api.PostThreadMessageW(self.thread_id, _COMMAND, 0, 0)
                return 1
            if closing:
                self.closing_wait = True
        elif message == wc.WM_LBUTTONUP:
            self.physical_down = False
            gesture, self.gesture = self.gesture, None
            if gesture:
                offer = gesture["offer"]
                valid = (not gesture["cancelled"] and offer is not None and offer == self.offer
                         and offer.inside(x, y) and gui.IsWindowVisible(offer.hwnd)
                         and gui.WindowFromPoint((x, y)) == offer.hwnd and gui.GetForegroundWindow() == offer.game[0])
                if valid:
                    self.tail = (offer.box, time.monotonic() + self.api.GetDoubleClickTime() / 1000 + .04, gesture["id"], (offer.game[0], offer.command))
                if offer is not None:
                    self.notify("end", gesture["id"], offer, valid)
                self.phase = "tail" if self.tail else ""
                if self.closing:
                    self.notify("fence_ready", self.closing[0], bool(self.handle))
                self.api.PostThreadMessageW(self.thread_id, _COMMAND, 0, 0)
                return 1
        elif self.gesture:
            offer = self.gesture["offer"]
            if offer is not None and not offer.inside(x, y) and not self.gesture["cancelled"]:
                self.gesture["cancelled"] = True
                self.notify("cancel", self.gesture["id"])
        return self.api.CallNextHookEx(self.handle, code, message, pointer)


class FlightNative(QAbstractNativeEventFilter):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.entry = int(host.entry.winId())
        self.command = int(host.command.winId())
        self.dispatch = int(host.panel.window.winId())
        self.guard = MouseGuard(self.dispatch)
        self.offer = None
        self.admission = 0
        self.active_gesture = None
        self.dispatching_gesture = None
        self.close_sequence = 0
        self.pending_close = None
        self.draining = False
        host.entry.setProperty("nativeInput", True)
        host.panel.app.installNativeEventFilter(self)
        self.guard.start()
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

    def target(self):
        target = self.host.target
        if target is None:
            return None
        self.entry = int(self.host.entry.winId())
        box = gui.GetWindowRect(self.entry)
        cut = round(7 * self.host.entry.property("contentScale") * (box[2] - box[0]) / max(1, self.host.entry.width()))
        return EntryOffer(self.entry, box, cut, self.host.state.target(), target.identity, self.host.layout_key, self.admission, int(self.host.command.winId()))

    def present_entry(self, allowed):
        if not allowed:
            self.hide_entry()
            return
        offer = self.target()
        if offer != self.offer:
            self.admission += 1
            offer = replace(offer, generation=self.admission) if offer is not None else None
            self.offer = offer
            self.guard.submit("offer", offer)
        ready = offer is not None and self.guard.ready_offer == offer
        foreign = self.guard.physical_down and self.guard.phase != "held"
        self.host.entry.setVisible(ready and not (foreign and not self.host.entry.isVisible()))

    def hide_entry(self):
        self.host.entry.hide()
        if self.offer is not None:
            self.admission += 1
            self.offer = None
            self.guard.submit("offer", None)

    def cancel(self, *, context=False, preserve_close=False):
        self.guard.submit("cancel", None if context else self.dispatching_gesture, preserve_close)

    def drain(self):
        if self.draining:
            return
        self.draining = True
        sync = False
        try:
            while not self.guard.events.empty():
                event = self.guard.events.get()
                kind = event[0]
                if kind == "ready":
                    sync = True
                elif kind in {"begin", "cancel", "end"}:
                    identifier = event[1]
                    self.dispatching_gesture = identifier
                    try:
                        if kind == "begin":
                            self.active_gesture = identifier
                            if event[2] != self.target() or not self.host.begin():
                                self.host.cancel()
                        elif kind == "cancel" and identifier == self.active_gesture:
                            self.host.cancel()
                        elif kind == "end":
                            valid = identifier == self.active_gesture and event[2] == self.target() and event[3]
                            opened = self.host.end(valid) if identifier == self.active_gesture else False
                            self.active_gesture = None
                            self.guard.submit("complete", identifier, opened)
                    finally:
                        self.dispatching_gesture = None
                elif kind == "fence_ready" and event[1] == self.pending_close:
                    if event[2] and (self.guard.closing_wait or (self.guard.physical_down and self.guard.phase != "held")):
                        # A newer window-owned down may have arrived after the
                        # worker queued its ack. Keep Command until its WM_UP;
                        # an already guard-owned gesture retains its own up.
                        continue
                    if event[2] and (self.guard.closing is None or self.guard.closing[0] != event[1] or not self.guard.handle):
                        continue
                    self.pending_close = None
                    if event[2]:
                        self.dispatching_gesture = event[1]
                        try:
                            self.host.complete_close()
                        finally:
                            self.dispatching_gesture = None
                        self.guard.submit("closed", event[1])
        finally:
            self.draining = False
        if sync:
            self.host.sync()

    def nativeEventFilter(self, kind, pointer):
        if not bytes(kind).startswith(b"windows"):
            return False, 0
        event = wintypes.MSG.from_address(int(pointer))
        if event.hWnd == self.dispatch and event.message == _WAKE:
            self.drain()
            return True, 0
        if event.message == wc.WM_LBUTTONUP and event.hWnd == int(self.host.command.winId()):
            self.last_command_release = time.monotonic()
            self.last_command_point = gui.GetCursorPos()
            if self.pending_close is not None:
                self.guard.submit("fence_release", self.pending_close)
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
        # An entry click is owned before either message enters a window queue.
        # A legacy/unpaired window message can never start a Command action.
        if event.message in (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONDBLCLK, wc.WM_LBUTTONUP):
            return True, 0
        return False, 0

    def cancel_close(self):
        cookie, self.pending_close = self.pending_close, None
        if cookie is not None:
            self.guard.submit("complete", cookie, False)

    def closing_fence(self, *, keyboard=False):
        if self.pending_close is not None:
            return True
        box = None
        if not keyboard and self.last_command_point and time.monotonic() - self.last_command_release < .15:
            x, y = self.last_command_point
            dx, dy = max(4, win32api.GetSystemMetrics(36)), max(4, win32api.GetSystemMetrics(37))
            box = (x - dx, y - dy, x + dx + 1, y + dy + 1)
        self.close_sequence -= 1
        self.pending_close = self.close_sequence
        foregrounds = (int(self.host.command.winId()), self.host.target.hwnd if self.host.target else 0, self.dispatch)
        self.guard.submit("fence", self.pending_close, box, foregrounds)
        return True

    def close(self):
        self.guard.submit("close")
        if self.foreground_hook:
            self.api.UnhookWinEvent(self.foreground_hook)
        self.host.panel.app.removeNativeEventFilter(self)

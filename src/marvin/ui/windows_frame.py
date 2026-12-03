"""Delegate the main window's caption and resize gestures to the Windows shell."""

import ctypes
from ctypes import wintypes

import win32api
import win32con as wc
import win32gui
from PySide6.QtCore import QAbstractNativeEventFilter


class WindowsFrame(QAbstractNativeEventFilter):
    def __init__(self, app, window):
        super().__init__()
        self.window = window
        self.hwnd = int(window.winId())
        app.installNativeEventFilter(self)
        style = win32gui.GetWindowLong(self.hwnd, wc.GWL_STYLE)
        # Qt draws our caption. Windows still needs an overlapped frame to use
        # DWM transitions, the taskbar system menu and Snap Assist.
        style = (style & ~wc.WS_POPUP) | wc.WS_OVERLAPPEDWINDOW
        win32gui.SetWindowLong(self.hwnd, wc.GWL_STYLE, style)
        win32gui.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, wc.SWP_FRAMECHANGED |
                              wc.SWP_NOMOVE | wc.SWP_NOSIZE | wc.SWP_NOZORDER | wc.SWP_NOACTIVATE)

    def nativeEventFilter(self, event_type, message):
        if not bytes(event_type).startswith(b"windows"):
            return False, 0
        event = wintypes.MSG.from_address(int(message))
        if event.hWnd != self.hwnd:
            return False, 0
        if event.message == wc.WM_NCCALCSIZE and event.wParam:
            # Keep the custom title inside the client area. Maximized windows
            # use the shell's work area in physical pixels on their own monitor.
            if win32gui.GetWindowPlacement(self.hwnd)[1] == wc.SW_SHOWMAXIMIZED:
                monitor = win32api.MonitorFromWindow(self.hwnd, 2)
                rect = wintypes.RECT.from_address(event.lParam)
                rect.left, rect.top, rect.right, rect.bottom = win32api.GetMonitorInfo(monitor)["Work"]
            return True, 0
        if event.message != wc.WM_NCHITTEST:
            return False, 0
        screen_point = (ctypes.c_short(event.lParam & 0xffff).value,
                        ctypes.c_short((event.lParam >> 16) & 0xffff).value)
        x, y = win32gui.ScreenToClient(self.hwnd, screen_point)
        _, _, width, height = win32gui.GetClientRect(self.hwnd)
        dpi = self.window.devicePixelRatio()
        if win32gui.GetWindowPlacement(self.hwnd)[1] != wc.SW_SHOWMAXIMIZED:
            border = max(1, round(5 * dpi))
            left, right = x < border, x >= width - border
            if y < border:
                return True, wc.HTTOPLEFT if left else wc.HTTOPRIGHT if right else wc.HTTOP
            if y >= height - border:
                return True, wc.HTBOTTOMLEFT if left else wc.HTBOTTOMRIGHT if right else wc.HTBOTTOM
            if left or right:
                return True, wc.HTLEFT if left else wc.HTRIGHT
        if self.window.property("booting"):
            return False, 0
        scale = dpi * self.window.property("zoom")
        if 0 <= y < self.window.property("captionHeight") * scale:
            button = self.window.property("captionButtonWidth") * scale
            margin = width - x
            if 0 < margin <= button:
                return True, wc.HTCLOSE
            if button < margin <= 2 * button:
                return True, wc.HTMAXBUTTON
            if 2 * button < margin <= 3 * button:
                return True, wc.HTMINBUTTON
            return True, wc.HTCAPTION
        return False, 0

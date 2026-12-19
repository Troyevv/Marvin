"""Delegate the main window's caption and resize gestures to the Windows shell."""

import ctypes
from ctypes import wintypes

import win32api
import win32con as wc
import win32gui
from PySide6.QtCore import QAbstractNativeEventFilter


class WindowsFrame(QAbstractNativeEventFilter):
    def __init__(self, app, window, pets):
        super().__init__()
        self.window = window
        self.tracking_maximize = False
        self.hwnd = int(window.winId())
        self.pets = pets
        self.wts = ctypes.WinDLL("wtsapi32")
        self.wts.WTSRegisterSessionNotification(wintypes.HWND(self.hwnd), 0)
        app.installNativeEventFilter(self)
        style = win32gui.GetWindowLong(self.hwnd, wc.GWL_STYLE)
        # Qt draws our caption. Windows still needs an overlapped frame to use
        # DWM transitions, the taskbar system menu and Snap Assist.
        style = (style & ~wc.WS_POPUP) | wc.WS_OVERLAPPEDWINDOW
        win32gui.SetWindowLong(self.hwnd, wc.GWL_STYLE, style)
        # CustomizeWindowHint suppresses Qt's caption glyphs and disables Close
        # in the system menu. Keep the native taskbar/Alt+Space command usable.
        menu = win32gui.GetSystemMenu(self.hwnd, False)
        if menu:
            win32gui.EnableMenuItem(menu, wc.SC_CLOSE, wc.MF_BYCOMMAND | wc.MF_ENABLED)
        win32gui.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, wc.SWP_FRAMECHANGED |
                              wc.SWP_NOMOVE | wc.SWP_NOSIZE | wc.SWP_NOZORDER | wc.SWP_NOACTIVATE)

    def nativeEventFilter(self, event_type, message):
        if not bytes(event_type).startswith(b"windows"):
            return False, 0
        event = wintypes.MSG.from_address(int(message))
        if event.hWnd != self.hwnd:
            return False, 0
        if event.message == 0x02B1 and event.wParam in (7, 8):  # WM_WTSSESSION_CHANGE
            self.pets.locked = event.wParam == 7
            self.pets.exposure()
        elif event.message == 0x0218 and event.wParam in (4, 7, 18):
            self.pets.suspended = event.wParam == 4
            self.pets.exposure()
        elif event.message == wc.WM_DESTROY:
            self.wts.WTSUnRegisterSessionNotification(wintypes.HWND(self.hwnd))
        if event.message == wc.WM_NCLBUTTONDOWN and event.wParam == wc.HTMAXBUTTON:
            self.tracking_maximize = True
            win32gui.SetCapture(self.hwnd)
            return True, 0
        if event.message == wc.WM_CAPTURECHANGED:
            self.tracking_maximize = False
        if self.tracking_maximize and event.message == wc.WM_LBUTTONUP:
            self.tracking_maximize = False
            win32gui.ReleaseCapture()
            if self.hit_test(win32gui.GetCursorPos()) == wc.HTMAXBUTTON:
                maximized = win32gui.GetWindowPlacement(self.hwnd)[1] == wc.SW_SHOWMAXIMIZED
                win32gui.PostMessage(self.hwnd, wc.WM_SYSCOMMAND,
                                     wc.SC_RESTORE if maximized else wc.SC_MAXIMIZE, 0)
            return True, 0
        if event.message != wc.WM_NCHITTEST:
            return False, 0
        screen_point = (ctypes.c_short(event.lParam & 0xffff).value,
                        ctypes.c_short((event.lParam >> 16) & 0xffff).value)
        return True, self.hit_test(screen_point)

    def hit_test(self, screen_point):
        x, y = win32gui.ScreenToClient(self.hwnd, screen_point)
        _, _, width, height = win32gui.GetClientRect(self.hwnd)
        dpi = self.window.devicePixelRatio()
        if win32gui.GetWindowPlacement(self.hwnd)[1] != wc.SW_SHOWMAXIMIZED:
            border = max(1, round(5 * dpi))
            left, right = x < border, x >= width - border
            if y < border:
                return wc.HTTOPLEFT if left else wc.HTTOPRIGHT if right else wc.HTTOP
            if y >= height - border:
                return wc.HTBOTTOMLEFT if left else wc.HTBOTTOMRIGHT if right else wc.HTBOTTOM
            if left or right:
                return wc.HTLEFT if left else wc.HTRIGHT
        if self.window.property("booting"):
            return wc.HTCLIENT
        scale = dpi * self.window.property("zoom")
        if 0 <= y < self.window.property("captionHeight") * scale:
            button = self.window.property("captionButtonWidth") * scale
            margin = width - x
            if 0 < margin <= button:
                return wc.HTCLIENT
            if button < margin <= 2 * button:
                return wc.HTMAXBUTTON
            if 2 * button < margin <= 3 * button + self.window.property("updateCaptionWidth") * scale:
                return wc.HTCLIENT
            return wc.HTCAPTION
        return wc.HTCLIENT

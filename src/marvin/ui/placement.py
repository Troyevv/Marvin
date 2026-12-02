"""Popup placement in the selected QScreen's logical work area."""

import sys

from PySide6.QtCore import QPoint, QRect


def foreground_screen(app):
    if sys.platform == "win32" and app.platformName() == "windows":
        import pywintypes
        import win32api
        import win32gui

        try:
            hwnd = win32gui.GetForegroundWindow()
            if hwnd:
                monitor = win32api.MonitorFromWindow(hwnd, 2)
                device = win32api.GetMonitorInfo(monitor)["Device"]
                return next((s for s in app.screens() if s.name().casefold() == device.casefold()), None)
        except pywintypes.error:
            pass  # The foreground window can close between the two Win32 calls.
        return None
    focus = app.focusWindow()
    return focus.screen() if focus else None


def anchor_point(area, size, anchor):
    row, col = divmod(anchor, 3)
    return area.topLeft() + QPoint(max(0, area.width() - size.width()) * col // 2,
                                   max(0, area.height() - size.height()) * row // 2)


def notification_point(area, size, anchor, occupied):
    point = anchor_point(area, size, anchor)
    if occupied is None or not occupied.intersects(QRect(point, size)):
        return point
    above = QPoint(point.x(), occupied.y() - size.height() - 8)
    below = QPoint(point.x(), occupied.bottom() + 9)
    vertical = (above, below) if anchor // 3 == 2 else (below, above)
    for candidate in (*vertical, QPoint(occupied.right() + 9, point.y()),
                      QPoint(occupied.x() - size.width() - 8, point.y())):
        if area.contains(QRect(candidate, size)):
            return candidate
    return point

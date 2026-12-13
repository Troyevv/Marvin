"""Popup placement in the selected QScreen's logical work area."""

import sys

from PySide6.QtCore import QPoint, QRect


def screen_for_monitor(screens, info):
    # Qt on Windows preserves native monitor origins in its mixed-DPI desktop.
    # QScreen.name() can be the EDID product name rather than the Win32 device.
    origin = QPoint(*info["Monitor"][:2])
    return next((screen for screen in screens if screen.geometry().topLeft() == origin), None)


def display_keys(app):
    screens = app.screens()
    keys = {screen: screen.name() for screen in screens}
    if sys.platform != "win32" or app.platformName() != "windows":
        return keys
    import pywintypes
    import win32api

    try:
        for handle, _, _ in win32api.EnumDisplayMonitors():
            info = win32api.GetMonitorInfo(handle)
            screen = screen_for_monitor(screens, info)
            if screen:
                device = info["Device"].rsplit(chr(92), 1)[-1]
                keys[screen] = f"{screen.name()} · {device}"
    except pywintypes.error:
        pass  # A monitor may disappear during enumeration.
    return keys


def defer_update_panel():
    """The Windows shell reports full-screen games, presentations and busy desktops."""
    if sys.platform != "win32":
        return False
    import ctypes

    state = ctypes.c_int()
    result = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    # Unknown shell state is possible on an unattended desktop. Showing a
    # nonactivating window is safe unless Windows reports an actual conflict.
    return result == 0 and state.value in {1, 2, 3, 4, 7}


def foreground_screen(app):
    if sys.platform == "win32" and app.platformName() == "windows":
        import pywintypes
        import win32api
        import win32gui

        try:
            hwnd = win32gui.GetForegroundWindow()
            if hwnd:
                monitor = win32api.MonitorFromWindow(hwnd, 2)
                return screen_for_monitor(app.screens(), win32api.GetMonitorInfo(monitor))
        except pywintypes.error:
            pass  # The foreground window can close between the two Win32 calls.
        return None
    focus = app.focusWindow()
    return focus.screen() if focus else None


def game_client_area(app):
    if sys.platform != "win32" or app.platformName() != "windows":
        return None
    import psutil
    import pywintypes
    import win32api
    import win32gui
    import win32process

    try:
        window = win32gui.GetForegroundWindow()
        if not window or win32gui.IsIconic(window):
            return None
        process = psutil.Process(win32process.GetWindowThreadProcessId(window)[1])
        if process.name().casefold() not in {"elitedangerous64.exe", "elitedangerous.exe"}:
            return None
        monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(window, 2))
        screen = screen_for_monitor(app.screens(), monitor)
        if screen:
            left, top = win32gui.ClientToScreen(window, (0, 0))
            _, _, width, height = win32gui.GetClientRect(window)
            ratio = screen.devicePixelRatio()
            origin = screen.geometry().topLeft()
            bounds = QRect(origin.x() + round((left-monitor["Monitor"][0])/ratio),
                           origin.y() + round((top-monitor["Monitor"][1])/ratio),
                           round(width/ratio), round(height/ratio)).intersected(screen.availableGeometry())
            if not bounds.isEmpty():
                return screen, bounds
    except (pywintypes.error, psutil.Error):
        pass
    return None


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


def present_without_focus(window):
    """A single nonactivating raise at handoff, with a taskbar cue."""
    if sys.platform != "win32" or not window.isVisible():
        return
    import win32con
    import win32gui
    import pywintypes

    try:
        hwnd = int(window.winId())
        if not win32gui.IsIconic(hwnd):
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, 0, 0, 0, 0,
                                  win32con.SWP_NOACTIVATE | win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
            window.alert(3000)
    except pywintypes.error:
        pass

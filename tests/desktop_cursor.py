"""Move the mouse on the disposable interactive desktop, including secondary logons."""

import ctypes
import time


def position(point):
    import win32api
    import win32con

    # SetCursorPos requires WINSTA_WRITEATTRIBUTES, absent on a secondary
    # logon. Use the same input stream as the subsequent real button events.
    x, y = point
    left, top, width, height = (ctypes.windll.user32.GetSystemMetrics(k) for k in (76, 77, 78, 79))
    assert left <= x < left + width and top <= y < top + height
    win32api.mouse_event(win32con.MOUSEEVENTF_MOVE | win32con.MOUSEEVENTF_ABSOLUTE | 0x4000,
                         int((x - left + .5) * 65536 / width), int((y - top + .5) * 65536 / height))
    until = time.monotonic() + 1
    while win32api.GetCursorPos() != tuple(point):
        if time.monotonic() >= until:
            raise AssertionError(("Cursor did not reach the control", point, win32api.GetCursorPos()))
        time.sleep(.01)

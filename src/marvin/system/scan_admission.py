"""Cheap local admission signals, sampled only while analysis work needs them.

No paths, process names, persistent state or discovery. Explicit requests bypass
idle/load gating; their separate local permission is checked by the owner.
"""

import ctypes as c
import os
import time

import psutil


def foreground_window():
    from ctypes import wintypes as w

    user = c.windll.user32
    user.GetForegroundWindow.restype = w.HWND
    return user.GetForegroundWindow()


def activity():
    if os.name != "nt":
        return None, None
    from ctypes import wintypes as w

    class LastInput(c.Structure):
        _fields_ = [("size", w.UINT), ("tick", w.DWORD)]

    class Monitor(c.Structure):
        _fields_ = [("size", w.DWORD), ("screen", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]

    user, kernel = c.windll.user32, c.windll.kernel32
    value = LastInput(c.sizeof(LastInput), 0)
    if not user.GetLastInputInfo(c.byref(value)):
        return None, None
    idle = ((kernel.GetTickCount() & 0xFFFFFFFF) - value.tick) & 0xFFFFFFFF
    state = c.c_int()
    full = c.windll.shell32.SHQueryUserNotificationState(c.byref(state)) == 0 and state.value in (3, 4)
    # Borderless fullscreen games are not all reported as exclusive Direct3D.
    window = foreground_window()
    user.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
    user.MonitorFromWindow.restype = w.HANDLE
    user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
    user.GetMonitorInfoW.argtypes = [w.HANDLE, c.POINTER(Monitor)]
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    if window:
        rect, monitor = w.RECT(), Monitor()
        monitor.size = c.sizeof(monitor)
        name = c.create_unicode_buffer(128)
        user.GetClassNameW(window, name, len(name))
        if (name.value not in {"Progman", "WorkerW", "Shell_TrayWnd"}
                and user.GetWindowRect(window, c.byref(rect))
                and user.GetMonitorInfoW(user.MonitorFromWindow(window, 2), c.byref(monitor))):
            full = full or (rect.left <= monitor.screen.left and rect.top <= monitor.screen.top
                            and rect.right >= monitor.screen.right and rect.bottom >= monitor.screen.bottom)
    return idle / 1000, full


class Admission:
    def __init__(self):
        self.reason = "load_unavailable"
        self.sampled = 0.0
        self.available = 0
        self._disk = None
        self._cpu_ready = False

    def sample(self, hardware=None):
        hardware = hardware or {}
        stamp = time.monotonic()
        idle, fullscreen = activity()
        memory = psutil.virtual_memory()
        cpu = hardware.get("cpu")
        if cpu is None:
            measured = psutil.cpu_percent(interval=None)
            cpu = measured if self._cpu_ready else None
            self._cpu_ready = True
        disk = psutil.disk_io_counters()
        rate = 0
        if disk is not None and self._disk and stamp > self._disk[0]:
            rate = max(0, disk.read_bytes + disk.write_bytes - self._disk[1]) / (stamp - self._disk[0])
        self._disk = (stamp, disk.read_bytes + disk.write_bytes) if disk else None
        self.available = memory.available
        reason = None
        if idle is None or fullscreen is None or cpu is None:
            reason = "load_unavailable"
        elif fullscreen:
            reason = "fullscreen"
        elif idle < 60:
            reason = "user_active"
        elif memory.available < max(256 * 1024**2, memory.total // 10):
            reason = "memory_pressure"
        elif cpu >= 75 or rate >= 80 * 1024**2:
            reason = "system_load"
        self.reason, self.sampled = reason, stamp
        return reason

    def current(self):
        return self.reason if time.monotonic() - self.sampled <= 10 else "load_unavailable"

    @staticmethod
    def budget(retained=0, target=1024**3):
        available = psutil.virtual_memory().available
        budget = min(target - retained, available // 4)
        if budget < 32 * 1024**2:
            raise ValueError("resource_limit")
        return budget

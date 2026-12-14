"""Native target inventory in the interactive Windows session. No pixel reads."""

from marvin.core.language import tr

import ctypes as C
import json
import secrets
import sys
from contextlib import contextmanager
from ctypes import wintypes as W

import psutil

from .contracts import Display, Inventory, Rect, Window
from .targets import identifier


def api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = args
    return fn


def ensure_interactive():
    if sys.platform != "win32":
        raise ValueError("unsupported")
    # WTSInfoEx level 1 on supported x64 Windows. Its union is 8-byte aligned.
    wts = C.windll.wtsapi32
    buf, size = C.c_void_p(), W.DWORD()
    query = api(
        wts,
        "WTSQuerySessionInformationW",
        W.BOOL,
        W.HANDLE,
        W.DWORD,
        C.c_int,
        C.POINTER(C.c_void_p),
        C.POINTER(W.DWORD),
    )
    if not query(None, 0xFFFFFFFF, 25, C.byref(buf), C.byref(size)):
        raise ValueError("source_unavailable")
    try:
        if size.value < 20:
            raise ValueError("source_unavailable")
        level, _, _, state, flags = (W.DWORD * 5).from_address(buf.value)
        if level != 1 or state != 0 or flags != 1:  # WTSActive, WTS_SESSIONSTATE_UNLOCK
            raise ValueError("source_unavailable")
    finally:
        api(wts, "WTSFreeMemory", None, C.c_void_p)(buf)
    user = C.windll.user32
    desktop = api(user, "OpenInputDesktop", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)(
        0, False, 1
    )
    if not desktop:
        raise ValueError("source_unavailable")
    try:
        name = C.create_unicode_buffer(128)
        read = api(
            user,
            "GetUserObjectInformationW",
            W.BOOL,
            W.HANDLE,
            C.c_int,
            C.c_void_p,
            W.DWORD,
            C.POINTER(W.DWORD),
        )
        if (
            not read(desktop, 2, name, C.sizeof(name), C.byref(size))
            or name.value.casefold() != "default"
        ):
            raise ValueError("source_unavailable")
    finally:
        api(user, "CloseDesktop", W.BOOL, W.HANDLE)(desktop)


@contextmanager
def physical_pixels():
    ensure_interactive()
    switch = api(C.windll.user32, "SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE)
    old = switch(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    if not old:
        raise ValueError("unsupported")
    try:
        yield
    finally:
        switch(old)


def rectangle(coords):
    left, top, right, bottom = coords
    return Rect(x=left, y=top, width=right - left, height=bottom - top)


def monitors(active):
    import win32api

    rows = []
    handles = {}
    for handle, _, _ in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        device = info["Device"]
        # EDD_GET_DEVICE_INTERFACE_NAME. Device paths stay local.
        identity = win32api.EnumDisplayDevices(device, 0, 1).DeviceID
        if not identity:
            raise ValueError("source_unavailable")
        key = identifier(identity)
        if key in handles:
            raise ValueError("source_unavailable")
        handles[key] = int(handle)
        x, y = W.UINT(), W.UINT()
        dpi = api(
            C.windll.shcore,
            "GetDpiForMonitor",
            C.c_long,
            W.HANDLE,
            C.c_int,
            C.POINTER(W.UINT),
            C.POINTER(W.UINT),
        )
        if dpi(int(handle), 0, C.byref(x), C.byref(y)) != 0:
            raise ValueError("source_unavailable")
        mode = win32api.EnumDisplaySettings(device, -1)
        rows.append(
            {
                "display_id": key,
                "name": tr("desktop.windows", "Monitor ") + device.split("DISPLAY")[-1],
                "primary": bool(info["Flags"] & 1),
                "bounds": rectangle(info["Monitor"]),
                "work_area": rectangle(info["Work"]),
                "dpi": x.value,
                "orientation_degrees": 90 * mode.DisplayOrientation,
            }
        )
    rows.sort(key=lambda d: d["display_id"])
    revision = identifier(
        json.dumps(
            [(handles[r["display_id"]], r) for r in rows],
            default=lambda v: v.model_dump(),
            sort_keys=True,
        )
    )
    return [
        Display(
            **r,
            revision=revision,
            active_window_display=handles[r["display_id"]] == active,
        )
        for r in rows
    ], handles


def window_row(hwnd, foreground, monitor_ids):
    import win32api
    import win32gui
    import win32process

    if not win32gui.IsWindowVisible(hwnd):
        return None
    cloaked = W.DWORD()
    attr = api(
        C.windll.dwmapi,
        "DwmGetWindowAttribute",
        C.c_long,
        W.HWND,
        W.DWORD,
        C.c_void_p,
        W.DWORD,
    )
    if attr(hwnd, 14, C.byref(cloaked), C.sizeof(cloaked)):
        raise ValueError("window_unavailable")
    if cloaked.value:
        return None
    affinity = W.DWORD()
    affinity_fn = api(
        C.windll.user32, "GetWindowDisplayAffinity", W.BOOL, W.HWND, C.POINTER(W.DWORD)
    )
    if affinity_fn(hwnd, C.byref(affinity)) and affinity.value:
        return None
    tid, pid = win32process.GetWindowThreadProcessId(hwnd)
    process = psutil.Process(pid)
    rect = W.RECT()
    if attr(hwnd, 9, C.byref(rect), C.sizeof(rect)):
        raise ValueError("window_unavailable")
    bounds = rectangle((rect.left, rect.top, rect.right, rect.bottom))
    monitor = int(win32api.MonitorFromWindow(hwnd, 2))
    dpi = api(C.windll.user32, "GetDpiForWindow", W.UINT, W.HWND)(hwnd)
    if not dpi or monitor not in monitor_ids:
        raise ValueError("window_unavailable")
    # HWND and PID may both be recycled, including within the same process.
    # A window property belongs to this HWND lifetime. UIPI failure excludes it.
    prop = "Marvin.Desktop.WindowGeneration.v1"
    get = api(C.windll.user32, "GetPropW", W.HANDLE, W.HWND, W.LPCWSTR)
    generation = get(hwnd, prop)
    if not generation:
        generation = secrets.randbits(62) + 1
        put = api(C.windll.user32, "SetPropW", W.BOOL, W.HWND, W.LPCWSTR, W.HANDLE)
        if not put(hwnd, prop, generation) or get(hwnd, prop) != generation:
            raise ValueError("window_unavailable")
    if tuple(win32process.GetWindowThreadProcessId(hwnd)) != (tid, pid):
        raise ValueError("window_unavailable")
    key = identifier(f"{hwnd}/{pid}/{process.create_time()}/{tid}/{generation}")
    return Window(
        window_id=key,
        pid=pid,
        process=process.name(),
        bounds=bounds,
        dpi=dpi,
        display_id=monitor_ids[monitor],
        visible=True,
        minimized=bool(win32gui.IsIconic(hwnd)),
        foreground=hwnd == foreground,
    )


def inventory(include_windows=True):
    with physical_pixels():
        import pywintypes
        import win32api
        import win32gui

        foreground = win32gui.GetForegroundWindow()
        monitor = win32api.MonitorFromWindow(foreground, 0) if foreground else None
        displays, handles = monitors(int(monitor) if monitor else None)
        by_monitor = {v: k for k, v in handles.items()}
        windows = []
        hwnds = {}

        skipped = 0

        def visit(hwnd, _):
            nonlocal skipped
            try:
                row = window_row(hwnd, foreground, by_monitor)
                if row:
                    hwnds[row.window_id] = hwnd
                    windows.append(row)
            except (psutil.Error, ValueError, pywintypes.error, OSError):
                skipped += 1  # Inaccessible or destroyed during enumeration.
            return True

        if include_windows:
            win32gui.EnumWindows(visit, None)
        return Inventory(displays=displays, windows=windows, skipped_windows=skipped), handles, hwnds


def protect_consent(hwnd):
    if sys.platform != "win32":
        return False
    set_affinity = api(
        C.windll.user32, "SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD
    )
    return bool(set_affinity(hwnd, 0x11))  # WDA_EXCLUDEFROMCAPTURE

"""Graceful Windows shutdown of one registered process, bound to its FILETIME.

Restart Manager delivers the end-session request. It can address the process
identity directly, avoiding a check-then-send race on a recycled HWND.
"""

import ctypes
from ctypes import wintypes as w


class UniqueProcess(ctypes.Structure):
    _fields_ = [("pid", w.DWORD), ("created", w.FILETIME)]


class ProcessInfo(ctypes.Structure):
    # RM_PROCESS_INFO from restartmanager.h
    _fields_ = [
        ("process", UniqueProcess),
        ("app_name", w.WCHAR * 256),
        ("service", w.WCHAR * 64),
        ("app_type", ctypes.c_int),
        ("status", w.ULONG),
        ("session", w.DWORD),
        ("restartable", w.BOOL),
    ]


def close_application(step, authorize):
    api = ctypes.WinDLL("rstrtmgr")
    session = w.DWORD()
    key = ctypes.create_unicode_buffer(33)
    if api.RmStartSession(ctypes.byref(session), 0, key):
        raise ValueError("source_unavailable")
    try:
        ticks = int(step.created_ticks)
        identity = UniqueProcess(step.pid, w.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32))
        if api.RmRegisterResources(
            session, 0, None, 1, ctypes.byref(identity), 0, None
        ):
            raise ValueError("stale_target")
        needed, count, reason = w.UINT(), w.UINT(1), w.DWORD()
        info = ProcessInfo()
        status = api.RmGetList(
            session,
            ctypes.byref(needed),
            ctypes.byref(count),
            ctypes.byref(info),
            ctypes.byref(reason),
        )
        if (
            status
            or reason.value
            or count.value != 1
            or info.service
            or info.app_type in (3, 1000)
        ):
            raise ValueError("unsupported")
        if bytes(info.process) != bytes(identity):
            raise ValueError("stale_target")
        authorize()
        # Flags=0: never force unresponsive applications. No restart is requested.
        status = api.RmShutdown(session, 0, None)
        if status:
            raise ValueError("local_action_required")
    finally:
        api.RmEndSession(session)

"""Run the official-protocol suite with a genuinely non-admin Windows token.

Actions runs elevated. Disable the administrator SID and privileges on a copy of
that token, set medium integrity, and launch only the fixed regression suite.
No account, service, ACL, scheduled task or machine setting is changed.
"""

import ctypes
import msvcrt
import os
import subprocess
import sys
import tempfile
import unittest
from ctypes import wintypes
from pathlib import Path

import pywintypes
import win32api
import win32con
import win32event
import win32process
import win32security


def standard_suite():
    os.environ["MARVIN_REQUIRE_STANDARD_CODEX"] = "1"
    suite = unittest.defaultTestLoader.loadTestsFromName("test_codex.OfficialProtocol")
    return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


def launch():
    class SidAttributes(ctypes.Structure):
        _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    restrict = advapi.CreateRestrictedToken
    restrict.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SidAttributes),
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    set_info = advapi.SetTokenInformation
    set_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]

    def sid_buffer(sid):
        return ctypes.create_string_buffer(
            bytes(memoryview(win32security.ConvertStringSidToSid(sid)))
        )

    admin = sid_buffer("S-1-5-32-544")
    medium = sid_buffer("S-1-16-8192")
    disabled = SidAttributes(ctypes.addressof(admin), 0)
    integrity = SidAttributes(ctypes.addressof(medium), 0x20)  # SE_GROUP_INTEGRITY
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(),
        win32con.TOKEN_DUPLICATE
        | win32con.TOKEN_QUERY
        | win32con.TOKEN_ADJUST_DEFAULT
        | win32con.TOKEN_ASSIGN_PRIMARY,
    )
    handle = wintypes.HANDLE()
    if not restrict(
        int(token), 1, 1, ctypes.byref(disabled), 0, None, 0, None, ctypes.byref(handle)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    restricted = pywintypes.HANDLE(handle.value)
    if not set_info(
        int(restricted),
        25,
        ctypes.byref(integrity),
        ctypes.sizeof(integrity) + len(medium.raw),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    # Preserve child diagnostics even if the restricted interpreter cannot import tests.
    with tempfile.TemporaryFile() as output, open(os.devnull, "rb") as empty:
        info = win32process.STARTUPINFO()
        info.dwFlags = win32con.STARTF_USESTDHANDLES
        info.hStdOutput = info.hStdError = msvcrt.get_osfhandle(output.fileno())
        info.hStdInput = msvcrt.get_osfhandle(empty.fileno())
        os.set_handle_inheritable(info.hStdOutput, True)
        os.set_handle_inheritable(info.hStdInput, True)
        command = subprocess.list2cmdline(
            [sys.executable, str(Path(__file__).resolve()), "--child"]
        )
        process, thread, _, _ = win32process.CreateProcessAsUser(
            restricted,
            sys.executable,
            command,
            None,
            None,
            True,
            win32con.CREATE_NO_WINDOW,
            None,
            os.getcwd(),
            info,
        )
        thread.Close()
        if win32event.WaitForSingleObject(process, 120000) != win32event.WAIT_OBJECT_0:
            win32process.TerminateProcess(process, 1)
            raise TimeoutError("standard-token regression")
        output.seek(0)
        print(output.read().decode("utf-8", errors="replace"))
        return win32process.GetExitCodeProcess(process)


if __name__ == "__main__":
    sys.exit(int(not standard_suite()) if "--child" in sys.argv else launch())

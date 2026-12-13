"""Use the interactive user's ordinary Windows authority for non-admin work."""

import asyncio
from contextlib import ExitStack, contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
import subprocess
import threading


def elevated():
    # Process creation uses the primary token, even during impersonation.
    if os.name != "nt":
        return False
    import win32api
    import win32security as security
    process = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    try:
        return bool(security.GetTokenInformation(process, security.TokenElevation))
    finally:
        process.Close()


def _filtered(process):
    """UAC linked token, or Windows' normal-user restriction on non-split accounts."""
    import win32security as security
    api = c.WinDLL("advapi32", use_last_error=True, winmode=0x800)
    result = w.HANDLE()
    if security.GetTokenInformation(process, security.TokenElevationType) == 2:
        count = w.DWORD()
        if not api.GetTokenInformation(w.HANDLE(int(process)), 19, c.byref(result), c.sizeof(result), c.byref(count)):
            raise PermissionError("permission_denied")
    else:
        # No split token (e.g. Windows Server CI). Never fall back to the
        # parent token. SAFER_LEVELID_NORMALUSER removes admin SIDs/privileges.
        level = w.HANDLE()
        if not api.SaferCreateLevel(1, 0x20000, 1, c.byref(level), None):
            raise PermissionError("permission_denied")
        try:
            if not api.SaferComputeTokenFromLevel(level, w.HANDLE(int(process)), c.byref(result), 0, None):
                raise PermissionError("permission_denied")
        finally:
            api.SaferCloseLevel(level)
    return result.value


@contextmanager
def primary():
    import pywintypes
    import win32api
    import win32security as security

    with ExitStack() as handles:
        process = security.OpenProcessToken(win32api.GetCurrentProcess(), 0x0A)  # QUERY | DUPLICATE
        handles.callback(process.Close)
        try:
            token = _filtered(process)
        except pywintypes.error as exc:
            raise PermissionError("permission_denied") from exc
        handles.callback(win32api.CloseHandle, token)
        info = security.GetTokenInformation
        sid, _ = info(token, security.TokenIntegrityLevel)
        if sid.GetSubAuthority(sid.GetSubAuthorityCount()-1) > 0x2000:
            # Windows can retain High integrity on a SAFER token.
            class Label(c.Structure):
                _fields_ = [("sid", w.LPVOID), ("attributes", w.DWORD)]
            medium = c.create_string_buffer(b"\x01\x01" + (16).to_bytes(6, "big") + (8192).to_bytes(4, "little"))
            label = Label(c.addressof(medium), 0x20)
            if not c.windll.advapi32.SetTokenInformation(w.HANDLE(token), 25, c.byref(label), c.sizeof(label) + 12):
                raise PermissionError("permission_denied")
        sid, _ = info(token, security.TokenIntegrityLevel)
        if (sid.GetSubAuthority(sid.GetSubAuthorityCount()-1) > 0x2000
                or info(token, security.TokenUser)[0] != info(process, security.TokenUser)[0]
                or info(token, security.TokenSessionId) != info(process, security.TokenSessionId)
                or any(flags & 4 and security.ConvertSidToStringSid(group) == "S-1-5-32-544"
                       for group, flags in info(token, security.TokenGroups))):
            raise PermissionError("permission_denied")
        yield token


_thread = threading.local()


@contextmanager
def ordinary_access():
    """Synchronous calls only. Never impersonate across an asyncio suspension."""
    if not elevated() or getattr(_thread, "limited", False):
        yield
        return
    import win32security
    with primary() as token:
        win32security.ImpersonateLoggedOnUser(token)
        _thread.limited = True
        try:
            yield
        finally:
            _thread.limited = False
            win32security.RevertToSelf()


def create_process(*args):
    import win32process
    import pywintypes
    if not elevated():
        return win32process.CreateProcess(*args)
    with primary() as token:
        try:
            return win32process.CreateProcessAsUser(token, *args)
        except pywintypes.error as exc:
            raise PermissionError("permission_denied") from exc


_spawn = threading.Lock()


class OrdinaryChild:
    """Fixed provider argument lists only. No shell or public launch operation."""

    def __init__(self, argv, env, cwd, *, stderr=False):
        import msvcrt
        import win32process

        with _spawn, ExitStack() as stack:
            read, write = os.pipe()
            self.stdout = os.fdopen(read, "rb")
            try:
                stack.callback(os.close, write)
                null = stack.enter_context(open(os.devnull, "r+b"))
                startup = win32process.STARTUPINFO()
                startup.dwFlags = subprocess.STARTF_USESTDHANDLES
                startup.hStdInput = startup.hStdError = msvcrt.get_osfhandle(null.fileno())
                startup.hStdOutput = msvcrt.get_osfhandle(write)
                if stderr:
                    startup.hStdError = startup.hStdOutput
                os.set_handle_inheritable(msvcrt.get_osfhandle(null.fileno()), True)
                os.set_handle_inheritable(msvcrt.get_osfhandle(write), True)
                self.process, thread, self.pid, _ = create_process(
                    str(argv[0]), subprocess.list2cmdline(argv), None, None, True,
                    subprocess.CREATE_NO_WINDOW | 0x400, env, str(cwd), startup)
                thread.Close()
            except BaseException:
                self.stdout.close()
                raise

    def capture(self, timeout, output=None):
        # Comparable to subprocess.run(timeout=...), with no command text
        # in errors. The caller may stream a large archive directly to disk.
        import shutil
        expired = threading.Event()

        def cancel():
            expired.set()
            self.kill()

        deadline = threading.Timer(timeout, cancel)
        deadline.start()
        try:
            if output is None:
                data = self.stdout.read()
            else:
                shutil.copyfileobj(self.stdout, output)
                data = b""
            code = self.wait(timeout)
            if expired.is_set():
                raise subprocess.TimeoutExpired("provider", timeout)
            return subprocess.CompletedProcess([], code, data, b"")
        finally:
            deadline.cancel()
            deadline.join()
            self.kill()
            self.close()

    async def readline(self):
        line = await asyncio.to_thread(self.stdout.readline, 32769)
        if len(line) > 32768:
            raise ValueError("size_limit")
        return line

    def wait(self, timeout=None):
        import win32event
        import win32process
        if win32event.WaitForSingleObject(self.process, win32event.INFINITE if timeout is None else int(timeout*1000)) == 258:
            raise subprocess.TimeoutExpired("provider", timeout)
        return win32process.GetExitCodeProcess(self.process)

    def kill(self):
        import win32api
        try:
            self.wait(0)
        except subprocess.TimeoutExpired:
            win32api.TerminateProcess(self.process, 1)
            self.wait(5)

    def close(self):
        self.stdout.close()
        self.process.Close()

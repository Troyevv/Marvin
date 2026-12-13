"""A single approved plan across a Windows integrity boundary. No persistent listener."""

from contextlib import closing, contextmanager
import ctypes
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

from marvin.core.command_plan import CommandOutput, CommandPlan
from marvin.core.elevation import wait_for_launch
from marvin.core.operations import canonical

from . import command_windows

# A JSON-escaped pair of 32 KiB streams, including control characters.
MAX_FRAME = 512 * 1024


def _identity(token):
    import win32security as sec

    user = sec.GetTokenInformation(token, sec.TokenUser)[0]
    session = sec.GetTokenInformation(token, sec.TokenSessionId)
    return sec.ConvertSidToStringSid(user), session


def _token():
    import win32api
    import win32con
    import win32security as sec

    return sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)


def _admin():
    if os.name != "nt":
        return False
    import win32security as sec

    with closing(_token()) as token:
        return bool(sec.GetTokenInformation(token, sec.TokenElevation))


def require_admin():
    if not _admin() or not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("permission_denied")


def dispatch(plan, check):
    check()
    if _admin():
        # The UI may be elevated (#175). Never inherit that elevation for a command.
        return _exchange(plan, check, "ordinary")
    if plan.elevation:
        def while_valid():
            if time.time() >= plan.expires:
                raise ValueError("expired_plan")
            check()

        return _exchange(plan, while_valid, "admin")
    return command_windows.run(plan.steps[0], check)


def _runas(exe, args):
    import pythoncom
    import pywintypes
    from win32com.shell import shell, shellcon

    pythoncom.CoInitialize()
    try:
        proc = shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_NOCLOSEPROCESS | 0x100,  # SEE_MASK_NOASYNC
            lpVerb="runas", lpFile=str(exe), lpDirectory=str(exe.parent),
            lpParameters=subprocess.list2cmdline(args), nShow=1,
        )
        return proc["hProcess"]
    except (pywintypes.error, OSError) as exc:
        if getattr(exc, "winerror", None) == 1223:  # ERROR_CANCELLED
            raise ValueError("uac_cancelled") from exc
        raise OSError("launch_failed") from exc
    finally:
        pythoncom.CoUninitialize()


def _ordinary(exe, args):
    """Start only our fixed worker with the same user's linked limited token."""
    from ctypes import wintypes as w
    import pywintypes
    import win32security as sec

    class Startup(ctypes.Structure):
        _fields_ = [
            ("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
            ("geometry", w.DWORD * 7), ("flags", w.DWORD), ("show", w.WORD),
            ("length", w.WORD), ("data", w.LPVOID), ("stdio", w.HANDLE * 3),
        ]

    class Process(ctypes.Structure):
        _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]

    start = ctypes.WinDLL("advapi32", use_last_error=True).CreateProcessWithTokenW
    start.argtypes = [w.HANDLE, w.DWORD, w.LPCWSTR, w.LPWSTR, w.DWORD, w.LPVOID, w.LPCWSTR,
                      ctypes.POINTER(Startup), ctypes.POINTER(Process)]
    start.restype = w.BOOL
    try:
        with closing(_token()) as current, closing(sec.GetTokenInformation(current, sec.TokenLinkedToken)) as limited:
            if (_identity(current) != _identity(limited)
                    or sec.GetTokenInformation(limited, sec.TokenElevation)
                    or sec.GetTokenInformation(limited, sec.TokenElevationType) != 3):  # Limited
                raise PermissionError("permission_denied")
            si, pi = Startup(), Process()
            si.cb = ctypes.sizeof(si)
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(exe), *args]))
            if not start(int(limited), 0, str(exe), line, subprocess.CREATE_NO_WINDOW, None,
                         str(exe.parent), ctypes.byref(si), ctypes.byref(pi)):
                raise ctypes.WinError(ctypes.get_last_error())
            pywintypes.HANDLE(pi.thread).Close()
            return pywintypes.HANDLE(pi.process)
    except pywintypes.error as exc:
        raise PermissionError("permission_denied") from exc


@contextmanager
def _channel(name, peer_pid, *, server, check):
    """The lower-integrity peer owns the pipe. Verify both ends before sending bytes."""
    import _winapi as win
    from multiprocessing.connection import PipeConnection

    address = "\\\\.\\pipe\\marvin-command-" + name
    until = time.monotonic() + 12
    kernel = ctypes.windll.kernel32
    if server:
        handle = win.CreateNamedPipe(
            address, win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_OVERLAPPED | win.FILE_FLAG_FIRST_PIPE_INSTANCE,
            win.PIPE_TYPE_MESSAGE | win.PIPE_READMODE_MESSAGE | 8,  # PIPE_REJECT_REMOTE_CLIENTS
            1, MAX_FRAME, MAX_FRAME, 0, win.NULL,
        )
        get_peer = kernel.GetNamedPipeClientProcessId
    else:
        get_peer = kernel.GetNamedPipeServerProcessId
        while True:
            check()
            try:
                handle = win.CreateFile(
                    address, win.GENERIC_READ | win.GENERIC_WRITE, 0, win.NULL, win.OPEN_EXISTING,
                    win.FILE_FLAG_OVERLAPPED | 0x110000, win.NULL,  # SQOS_PRESENT | IDENTIFICATION
                )
                break
            except FileNotFoundError:
                if time.monotonic() >= until:
                    raise
                time.sleep(.03)
    with PipeConnection(handle) as pipe:
        if server:
            pending = win.ConnectNamedPipe(handle, overlapped=True)
            try:
                while win.WaitForSingleObject(pending.event, 100) == win.WAIT_TIMEOUT:
                    check()
                    if time.monotonic() >= until:
                        raise TimeoutError
                if pending.GetOverlappedResult(True)[1]:
                    raise OSError("connect")
            finally:
                pending.cancel()
        else:
            win.SetNamedPipeHandleState(handle, win.PIPE_READMODE_MESSAGE, None, None)
        peer = ctypes.c_ulong()
        if not get_peer(ctypes.c_void_p(handle), ctypes.byref(peer)) or peer.value != peer_pid:
            raise PermissionError("permission_denied")
        yield pipe


def _serve(pipe, wire, check, expires):
    if not pipe.poll(5) or pipe.recv_bytes(1) != b"R":
        return CommandOutput(status="permission_denied")
    check()  # Revalidate the exact approval and grants after UAC.
    try:
        pipe.send_bytes(wire)
        deadline = time.monotonic() + max(0, expires - time.time()) + 10
        while time.monotonic() < deadline:
            if not pipe.poll(.2):
                continue
            frame = pipe.recv_bytes(MAX_FRAME)
            if frame != b"?":
                result = CommandOutput.model_validate_json(frame)
                pipe.send_bytes(b"K")
                return result
            try:
                check()
                answer = b"Y"
            except ValueError as exc:
                answer = b"C" if str(exc) in ("expired_plan", "cancelled") else b"D"
            pipe.send_bytes(answer)
    except Exception:
        # Even a failed write may have delivered the plan. Do not infer failure.
        pass
    return CommandOutput(status="needs_review")


def _exchange(plan, check, mode):
    import win32process

    check()
    with closing(_token()) as token:
        sid, session = _identity(token)
    wire = canonical(plan.model_dump(mode="json")).encode()
    name = uuid4().hex
    exe = Path(sys.executable).with_name("pythonw.exe")
    args = ["-I", "-m", "marvin.system.command_uac", mode, name, str(os.getpid()),
            sid, str(session), sha256(wire).hexdigest()]
    received = False
    try:
        if mode == "admin":
            process = wait_for_launch(lambda: _runas(exe, args), check)
        else:
            process = _ordinary(exe, args)
        with closing(process):
            check()
            with _channel(name, win32process.GetProcessId(process), server=mode == "admin", check=check) as pipe:
                result = _serve(pipe, wire, check, plan.expires)
                received = True
                return result
    except Exception as exc:
        if received:
            return CommandOutput(status="needs_review")
        if isinstance(exc, ValueError):
            if str(exc) == "uac_cancelled":
                return CommandOutput(status="uac_cancelled")
            raise
        return CommandOutput(status="permission_denied" if isinstance(exc, PermissionError) else "launch_failed")


def _worker(pipe, mode, digest):
    pipe.send_bytes(b"R")
    if not pipe.poll(5):
        return
    wire = pipe.recv_bytes(MAX_FRAME)
    if sha256(wire).hexdigest() != digest:
        raise PermissionError
    plan = CommandPlan.model_validate_json(wire)
    if plan.expires > time.time() + 300 or (mode == "admin" and not plan.elevation):
        raise PermissionError

    def authorize():
        if time.time() >= plan.expires:
            raise ValueError("expired_plan")
        pipe.send_bytes(b"?")
        if not pipe.poll(3):
            raise TimeoutError
        answer = pipe.recv_bytes(1)
        if answer != b"Y":
            raise ValueError("cancelled" if answer == b"C" else "permission_denied")

    try:
        authorize()
        if mode == "ordinary" and plan.elevation:
            result = _exchange(plan, authorize, "admin")
        else:
            result = command_windows.run(plan.steps[0], authorize, elevated=plan.elevation)
    except (ValueError, PermissionError) as exc:
        status = "cancelled" if str(exc) in ("cancelled", "expired_plan") else "permission_denied"
        result = CommandOutput(status=status)
    except OSError:
        result = CommandOutput(status="launch_failed")
    pipe.send_bytes(result.model_dump_json().encode())
    # The ordinary relay is the pipe server. Do not discard an unread result
    # when its last server handle closes.
    if pipe.poll(3):
        pipe.recv_bytes(1)


def _main(mode, name, parent, sid, session, digest):
    if mode not in ("ordinary", "admin") or not re.fullmatch("[a-f0-9]{32}", name):
        raise ValueError
    with _channel(name, int(parent), server=mode == "ordinary", check=lambda: None) as pipe:
        try:
            with closing(_token()) as token:
                if _identity(token) != (sid, int(session)):
                    raise PermissionError
            if mode == "admin":
                require_admin()
            else:
                command_windows.require_ordinary_token()
        except PermissionError:
            pipe.send_bytes(b"D")
            return
        _worker(pipe, mode, digest)


if __name__ == "__main__":
    _main(*sys.argv[1:])

"""One elevated, fixed-purpose native process. No elevated Python or shell."""

import ctypes
import hashlib
import os
import struct
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from uuid import uuid4

# Matched by MarkerHelper.cpp. 2 denotes an absent value.
TICKET = struct.Struct("<4s16s32sQBBB")


_uac_prompt = threading.Lock()


def wait_for_launch(launch, authorize):
    # Windows owns the secure desktop prompt. A late consent must not keep a
    # stopped runtime alive, retain the pipe or authorize a later operation.
    if not _uac_prompt.acquire(blocking=False):
        raise ValueError("busy")
    result = Future()

    def run():
        try:
            result.set_result(launch())
        except Exception as exc:  # noqa: BLE001 - transfer the launch failure to the worker
            result.set_exception(exc)
        finally:
            _uac_prompt.release()

    threading.Thread(target=run, daemon=True, name="marvin-uac").start()
    claimed = False
    try:
        while True:
            authorize()
            try:
                handle = result.result(timeout=0.2)
            except TimeoutError:
                if result.done():
                    raise
                continue
            claimed = True
            return handle
    finally:
        if not claimed:

            def discard(future):
                if future.exception() is None:
                    future.result().Close()

            result.add_done_callback(discard)


def installed_helper():
    import win32security as security
    from win32com.shell import shell, shellcon

    root = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, None, 0))
    folder = root / "MarvinMarkerHelper"
    exe = folder / "MarvinMarkerHelper.exe"
    # Validate the default protected deployment, including the parent directory.
    # Reject delegated write access, writable owners, junctions and custom ACEs.
    trusted = {
        "S-1-5-18",
        "S-1-5-32-544",
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",
    }
    for path in (root, folder, exe):
        if path.lstat().st_file_attributes & 0x400:
            raise ValueError("helper_unavailable")
        sd = security.GetNamedSecurityInfo(
            str(path),
            security.SE_FILE_OBJECT,
            security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
        )
        acl = sd.GetSecurityDescriptorDacl()
        if (
            acl is None
            or security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
            not in trusted
        ):
            raise ValueError("helper_unavailable")
        for i in range(acl.GetAceCount()):
            (kind, flags), mask, *rest = acl.GetAce(i)
            if flags & 8 or kind == 1:  # Inherit-only or deny.
                continue
            if kind != 0 or (
                mask & 0x500D0156
                and security.ConvertSidToStringSid(rest[-1]) not in trusted
            ):
                raise ValueError("helper_unavailable")
    return exe


def apply_elevated(plan, step, digest, authorize):
    import pywintypes
    import win32api
    import win32process
    from PySide6.QtNetwork import QLocalServer
    from win32com.shell import shell, shellcon

    if not plan.elevation or plan.scope != "machine" or tuple(plan.steps) != (step,):
        raise ValueError("invalid_argument")
    try:
        exe = installed_helper()
    except OSError as exc:
        raise ValueError("helper_unavailable") from exc
    wire = TICKET.pack(
        b"MR13",
        bytes.fromhex(plan.operation_id),
        bytes.fromhex(digest),
        plan.expires,
        {"A": 0, "B": 1}[step.slot],
        2 if step.before is None else step.before,
        2 if step.after is None else step.after,
    )
    name = "marvin-helper-" + uuid4().hex
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(name):
        raise ValueError("helper_unavailable")
    handle = None
    try:
        authorize()

        def launch():
            import pythoncom

            pythoncom.CoInitialize()
            try:
                proc = shell.ShellExecuteEx(
                    fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
                    lpVerb="runas",
                    lpFile=str(exe),
                    lpDirectory=str(exe.parent),
                    lpParameters=f"{name} {os.getpid()} {hashlib.sha256(wire).hexdigest()}",
                    nShow=0,
                )
                return proc["hProcess"]
            except (OSError, pywintypes.error) as exc:
                reason = (
                    "permission_denied"
                    if exc.winerror == 1223
                    else "helper_unavailable"
                )
                raise ValueError(reason) from exc
            finally:
                pythoncom.CoUninitialize()

        handle = wait_for_launch(launch, authorize)
        until = time.monotonic() + 8
        while time.monotonic() < until:
            authorize()
            if not server.waitForNewConnection(200)[0]:
                continue
            sock = server.nextPendingConnection()
            pid = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetNamedPipeClientProcessId(
                ctypes.c_void_p(sock.socketDescriptor()), ctypes.byref(pid)
            )
            if not ok or pid.value != win32process.GetProcessId(handle):
                sock.abort()
                continue
            authorize()  # UAC may have been open during revocation or cancellation.
            if sock.write(wire) != len(wire):
                raise ValueError("needs_review")
            sock.flush()
            if not sock.bytesAvailable() and not sock.waitForReadyRead(5000):
                raise ValueError("needs_review")
            status = bytes(sock.read(1))
            if status != b"K":
                raise ValueError(
                    {
                        b"S": "stale_target",
                        b"E": "expired_plan",
                        b"D": "permission_denied",
                    }.get(status, "needs_review")
                )
            return
        raise ValueError("helper_unavailable")
    finally:
        server.close()
        if handle is not None:
            win32api.CloseHandle(handle)

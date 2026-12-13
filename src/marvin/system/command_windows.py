"""One approved Windows process, attached to its private kill-on-close job."""

import base64
from contextlib import ExitStack
import ctypes
import os
import subprocess
import time

from marvin.core.command_plan import CommandOutput
from .native_directory_scan import require_ordinary_token

LIMIT = 32 * 1024  # bytes per stream, independent of how much the process writes


def _invocation(step, system):
    if step.shell == "cmd":
        exe = os.path.join(system, "cmd.exe")
        # /S strips just the two outer quotes. Preserve the reviewed CMD syntax.
        return exe, f'"{exe}" /D /S /C "{step.command}"', f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    exe = os.path.join(system, "WindowsPowerShell", "v1.0", "powershell.exe")
    script = "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n" + step.command
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return exe, f'"{exe}" -NoLogo -NoProfile -NonInteractive -EncodedCommand {encoded}', "utf-8"


def _drain(pipe, buffer):
    """One bounded read per turn keeps stderr, cancellation and deadlines live."""
    import _winapi

    try:
        available, _ = _winapi.PeekNamedPipe(pipe, 0)
        if not available:
            return 0
        chunk, _ = _winapi.ReadFile(pipe, min(available, 65536))
    except OSError as exc:
        if exc.winerror == 109:  # ERROR_BROKEN_PIPE
            return 0
        raise
    buffer.extend(chunk[:LIMIT - len(buffer)])
    return len(chunk)


def _stop_tree(job, process, until):
    """Job accounting can reach zero before the process objects are signalled."""
    import pywintypes
    import win32api
    import win32con
    import win32event
    import win32job
    import win32process

    def accounting():
        return win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)

    with ExitStack() as children:
        handles = [process]
        verified = False
        try:
            total = accounting()["TotalProcesses"]
            shell = win32process.GetProcessId(process)
            pids = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList)
            for pid in pids:
                if pid == shell:
                    continue
                handle = win32api.OpenProcess(
                    win32con.SYNCHRONIZE | win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid
                )
                children.callback(handle.Close)
                if not win32job.IsProcessInJob(handle, job):
                    break  # PID reuse. Never act on a process outside this job.
                handles.append(handle)
            else:
                verified = True
        except (OSError, pywintypes.error):
            # Even a failed snapshot must not prevent termination of the job.
            pass
        win32job.TerminateJobObject(job, 1)
        for handle in handles:
            remaining = max(0, int((until - time.monotonic()) * 1000))
            if win32event.WaitForSingleObject(handle, remaining) != win32event.WAIT_OBJECT_0:
                return False
        # A child started between enumeration and termination was killed by the
        # job, but we have no handle to confirm its exit.
        final = accounting()
        return verified and final["TotalProcesses"] == total and not final["ActiveProcesses"]


def _monitor(job, process, pipes, timeout, encoding, check):
    import win32event
    import win32process

    buffers = [bytearray(), bytearray()]
    sizes = [0, 0]
    deadline = time.monotonic() + timeout
    next_check = 0
    status = "exited"
    code = None
    while True:
        now = time.monotonic()
        if now >= next_check:
            try:
                check()
            except ValueError as exc:
                if str(exc) not in ("permission_denied", "cancelled", "expired_plan"):
                    raise
                status = "permission_denied" if str(exc) == "permission_denied" else "cancelled"
                break
            next_check = now + 0.1
        busy = False
        for index, pipe in enumerate(pipes):
            count = _drain(pipe, buffers[index])
            sizes[index] += count
            busy |= count > 0
        if win32event.WaitForSingleObject(process, 0 if busy else 10) == 0:
            code = win32process.GetExitCodeProcess(process)
            break
        if time.monotonic() >= deadline:
            status = "timeout"
            break
    # A shell can exit before its children or leave inherited pipe writers open.
    until = time.monotonic() + 2
    if not _stop_tree(job, process, until):
        status = "termination_unverified"
    for index, pipe in enumerate(pipes):
        while time.monotonic() < until and (count := _drain(pipe, buffers[index])):
            sizes[index] += count
    return CommandOutput(
        status=status, exit_code=code, encoding=encoding,
        stdout=buffers[0].decode(encoding, "replace"), stderr=buffers[1].decode(encoding, "replace"),
        stdout_truncated=sizes[0] > LIMIT, stderr_truncated=sizes[1] > LIMIT,
    )


def run(step, check, *, elevated=False):
    import _winapi
    import pywintypes
    import win32job
    import win32process

    resumed = False
    try:
        with ExitStack() as handles, ExitStack() as child:
            job, process, thread, pipes, encoding = _suspended(step, check, handles, child, elevated)
            try:
                win32job.AssignProcessToJobObject(job, process)
                check()
                win32process.ResumeThread(thread)
                resumed = True
            except BaseException:
                _winapi.TerminateProcess(process, 1)
                raise
            try:
                child.close()
                return _monitor(job, process, pipes, step.timeout, encoding, check)
            except BaseException:
                # Stop the tree while the job is valid. Kill-on-close remains
                # the fallback even if explicit termination itself fails.
                win32job.TerminateJobObject(job, 1)
                raise
    except Exception as exc:
        # Includes errors from both exit stacks, even after a normal monitor
        # return. Once resumed, the command may already have had effects.
        if resumed:
            return CommandOutput(status="needs_review")
        if isinstance(exc, pywintypes.error):
            raise OSError("launch_failed") from exc
        raise


def _suspended(step, check, handles, child, elevated):
    import _winapi
    import msvcrt
    import win32api
    import win32job

    if elevated:
        from .command_uac import require_admin
        require_admin()
    else:
        require_ordinary_token()
    exe, line, encoding = _invocation(step, win32api.GetSystemDirectory())
    # pywin32 requires a string name. Use the Unicode API directly for
    # a private, unnamed, non-inheritable job and keep its sole handle.
    create_job = ctypes.WinDLL("kernel32", use_last_error=True).CreateJobObjectW
    create_job.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
    create_job.restype = ctypes.c_void_p
    job = create_job(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    handles.callback(_winapi.CloseHandle, job)
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    pipes = []
    stdin = child.enter_context(open(os.devnull, "rb"))
    inherited = [msvcrt.get_osfhandle(stdin.fileno())]
    for _ in range(2):
        reader, writer = os.pipe()
        handles.callback(os.close, reader)
        child.callback(os.close, writer)
        pipes.append(msvcrt.get_osfhandle(reader))
        inherited.append(msvcrt.get_osfhandle(writer))
    for handle in inherited:
        os.set_handle_inheritable(handle, True)
    startup = subprocess.STARTUPINFO(
        dwFlags=subprocess.STARTF_USESTDHANDLES,
        hStdInput=inherited[0], hStdOutput=inherited[1], hStdError=inherited[2],
        lpAttributeList={"handle_list": inherited},
    )
    check()
    process, thread, _, _ = _winapi.CreateProcess(
        exe, line, None, None, True, subprocess.CREATE_NO_WINDOW | 0x00000004,
        None, step.cwd, startup,  # CREATE_SUSPENDED
    )
    handles.callback(_winapi.CloseHandle, process)
    child.callback(_winapi.CloseHandle, thread)
    return job, process, thread, pipes, encoding

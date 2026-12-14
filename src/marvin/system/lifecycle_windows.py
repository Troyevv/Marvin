"""Standard-token Windows providers. All effect entry points accept a frozen step."""

from marvin.core.language import messages, tr

import asyncio
from contextlib import contextmanager, closing, ExitStack
import ctypes
from ctypes import wintypes
from hashlib import sha256
import os
from pathlib import Path
import sys
import subprocess

import psutil

from marvin.core.ordinary import create_process, ordinary_access
from . import lifecycle_msi as msi
from .collect import collect
from .file_scope import directories, directory_lock, filesystem_errors
from .sources import SOURCES
from .lifecycle_inventory import target

# These GUI utilities have a reviewed, empty argument vector. Discovery cannot
# introduce an interpreter, document handler, URI, alternate cwd or environment.


@messages
def INBOX():
    return {"charmap.exe": tr("system.lifecycle_windows", "Character Map"), "winver.exe": tr("system.lifecycle_windows", "About Windows")}


DESKTOP_APPS = {
    "Mozilla Firefox": ("Mozilla Firefox", "firefox.exe"),
    "Google Chrome": ("Google", "Chrome", "Application", "chrome.exe"),
    "LibreOffice Writer": ("LibreOffice", "program", "swriter.exe"),
}
QUERY = 0x1000
SYNCHRONIZE = 0x100000


def system_directory():
    import win32api

    return Path(win32api.GetSystemDirectory())


def launch_catalog():
    from win32com.shell import shell, shellcon

    paths = {
        system_directory() / name: (label, "Windows · System32")
        for name, label in INBOX.items()
    }
    for folder in (shellcon.CSIDL_PROGRAM_FILES, shellcon.CSIDL_PROGRAM_FILESX86):
        root = Path(shell.SHGetFolderPath(0, folder, None, 0))
        for label, parts in DESKTOP_APPS.items():
            paths[root.joinpath(*parts)] = (label, "Windows · Program Files")
    return paths


@contextmanager
def executable(path):
    import win32file
    import win32con

    catalog = launch_catalog()
    if path not in catalog:
        raise ValueError("unsupported")
    with filesystem_errors(), ExitStack() as stack:
        actual_parent = path.parent.resolve(strict=True)
        if actual_parent != path.parent:
            raise ValueError("permission_denied")
        for directory in directories(actual_parent):
            stack.enter_context(directory_lock(directory))
        handle = stack.enter_context(
            closing(
                win32file.CreateFile(
                    str(path),
                    win32con.GENERIC_READ,
                    win32con.FILE_SHARE_READ,
                    None,
                    win32con.OPEN_EXISTING,
                    0x00200000,
                    None,
                )
            )
        )
        final = win32file.GetFinalPathNameByHandle(handle, 0)
        if not final.startswith("\\\\?\\") or Path(final[4:]) != path:
            raise ValueError("permission_denied")
        info = win32file.GetFileInformationByHandle(handle)
        if info[0] & (0x400 | 0x10):
            raise ValueError("permission_denied")
        digest = sha256()
        while True:
            _, chunk = win32file.ReadFile(handle, 65536)
            if not chunk:
                break
            digest.update(chunk)
        identity = f"{info[4]}:{info[8]}:{info[9]}:{digest.hexdigest()}"
        yield target(
            name=catalog[path][0],
            executable=str(path),
            identity=identity,
            source=catalog[path][1],
            actions=["launch"],
        )


def process_image(handle):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ref = wintypes.HANDLE(int(handle))
    buf = ctypes.create_unicode_buffer(32768)
    length = wintypes.DWORD(len(buf))
    ticks = [ctypes.c_ulonglong() for _ in range(4)]
    if not kernel.QueryFullProcessImageNameW(ref, 0, buf, ctypes.byref(length)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.GetProcessTimes(ref, *(ctypes.byref(t) for t in ticks)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buf.value), str(ticks[0].value)


def windows():
    import win32gui
    import win32process

    result = {}

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and not win32gui.GetWindow(hwnd, 4):
            result.setdefault(win32process.GetWindowThreadProcessId(hwnd)[1], hwnd)
        return True

    win32gui.EnumWindows(visit, None)
    return result


def same_user(handle):
    import win32api
    import win32security

    def sid(process):
        with closing(win32security.OpenProcessToken(process, 8)) as token:
            return win32security.GetTokenInformation(token, win32security.TokenUser)[0]

    return sid(handle) == sid(win32api.GetCurrentProcess())


def protected_pids():
    current = psutil.Process()
    try:
        return (
            {current.pid, *(p.pid for p in current.parents())},
            {p.pid for p in current.children(recursive=True)},
        )
    except psutil.Error as exc:
        raise ValueError("source_unavailable") from exc


def controllable(handle, pid, path, roots, protected):
    import win32api
    import win32ts

    trusted_gui = path.name.lower() in INBOX and path.parent == system_directory()
    windows_root = Path(win32api.GetWindowsDirectory())
    ancestors, children = protected
    if (
        pid <= 4
        or pid in ancestors
        or (pid in children and path not in launch_catalog())
        or (path.is_relative_to(windows_root) and not trusted_gui)
        or any(path.is_relative_to(root) for root in roots)
        or path.name.casefold().startswith("marvin")
        or win32ts.ProcessIdToSessionId(pid)
        != win32ts.ProcessIdToSessionId(os.getpid())
        or not same_user(handle)
    ):
        return False
    critical = wintypes.BOOL()
    ok = ctypes.windll.kernel32.IsProcessCritical(
        wintypes.HANDLE(int(handle)), ctypes.byref(critical)
    )
    return bool(ok and not critical.value)


def process_row(handle, pid, hwnd, roots, protected, memory=None):
    path, ticks = process_image(handle)
    actions = []
    if controllable(handle, pid, path, roots, protected):
        if hwnd:
            actions.append("close")
        import win32api
        import pywintypes

        try:
            # Holding the query handle pins this process object while testing access.
            with closing(win32api.OpenProcess(1, False, pid)):
                actions.append("terminate")
        except pywintypes.error:
            pass
    return target(
        name=path.name,
        source="Windows · Win32",
        identity=f"{pid}/{ticks}",
        pid=pid,
        created_ticks=ticks,
        executable=str(path),
        memory_bytes=memory,
        actions=actions,
        limitation=None if actions else "protected_or_inaccessible",
    )


@ordinary_access()
def processes(roots):
    import win32api
    import pywintypes

    rows = []
    window_map, protected = windows(), protected_pids()
    for proc in psutil.process_iter(["name", "memory_info"]):
        mem = proc.info["memory_info"]
        memory = mem.rss if mem else None
        try:
            with closing(win32api.OpenProcess(QUERY, False, proc.pid)) as handle:
                row = process_row(
                    handle, proc.pid, window_map.get(proc.pid), roots, protected, memory
                )
        except (OSError, ValueError, pywintypes.error, psutil.Error):
            row = target(
                name=proc.info["name"] or f"PID {proc.pid}",
                source="Windows · Win32",
                identity=str(proc.pid),
                pid=proc.pid,
                memory_bytes=memory,
                actions=[],
                limitation="identity_unavailable",
            )
        rows.append(row)
    return sorted(
        rows, key=lambda row: (not row.actions, -(row.memory_bytes or 0), row.pid)
    )


@ordinary_access()
def installed(batches):
    rows, limits = [], []
    for path in launch_catalog():
        try:
            with executable(path) as app:
                rows.append(app)
        except (ValueError, OSError):
            continue
    products = {}
    try:
        for code in msi.current_products():
            try:
                row = msi.registration(code)
            except (OSError, ValueError):
                continue
            if row:
                products[code] = row
                rows.append(row)
    except ValueError as exc:
        limits.append("MSI: " + str(exc))
    for report, batch in batches:
        limits.extend(f"{report.source}: {issue}" for issue in report.issues)
        for app in batch:
            code = app.registry_key or ""
            registered = (
                products.get(code.upper()) if report.source.startswith("HKCU") else None
            )
            if registered and registered.name.casefold() == app.name.casefold():
                continue
            rows.append(
                target(
                    name=app.name,
                    source=report.source,
                    version=app.version,
                    identity=code or app.name,
                    publisher=app.publisher,
                    limitation="manual_management",
                    actions=[],
                )
            )
    rows = list({row.target_id: row for row in rows}.values())
    return sorted(
        rows, key=lambda r: (not r.actions, r.name.casefold(), r.source)
    ), limits


async def inventory(kind, roots):
    if sys.platform != "win32":
        return [], ["unsupported"]
    if kind == "processes":
        return await asyncio.to_thread(processes, roots), []
    slots = asyncio.Semaphore(2)
    async def read(source):
        async with slots:
            return await collect(source, {"control_targets": True})
    batches = await asyncio.gather(*(read(s) for s in SOURCES["applications"]))
    return await asyncio.to_thread(installed, batches)


@contextmanager
def process_target(step, roots, terminate=False):
    import win32api
    import pywintypes

    try:
        handle = win32api.OpenProcess(
            QUERY | SYNCHRONIZE | int(terminate), False, step.pid
        )
    except pywintypes.error as exc:
        raise ValueError(
            "stale_target" if exc.winerror == 87 else "permission_denied"
        ) from exc
    with closing(handle), filesystem_errors():
        hwnd = windows().get(step.pid)
        row = process_row(handle, step.pid, hwnd, roots, protected_pids())
        if row.target_id != step.target_id:
            raise ValueError("stale_target")
        if row.step(step.method) != step:
            raise ValueError("stale_target")
        yield handle


@ordinary_access()
def verify(step, roots):
    if sys.platform != "win32":
        raise ValueError("unsupported")
    if step.method in ("close", "terminate"):
        with process_target(step, roots):
            return
    if step.method == "launch":
        with executable(Path(step.executable)) as row:
            if row.step("launch") != step:
                raise ValueError("stale_target")
        return
    row = msi.registration(step.identity)
    if row is None or row.step("uninstall") != step:
        raise ValueError("stale_target")


def apply(step, roots, authorize):
    if sys.platform != "win32":
        raise ValueError("unsupported")
    import win32api
    import win32event
    import win32process

    if step.method == "uninstall":
        return msi.uninstall(step, authorize)
    if step.method == "launch":
        with executable(Path(step.executable)) as row, filesystem_errors():
            if row.step("launch") != step:
                raise ValueError("stale_target")
            authorize()
            proc, thread, _, _ = create_process(
                row.executable,
                subprocess.list2cmdline([row.executable]),
                None,
                None,
                False,
                0,
                None,
                str(system_directory()),
                win32process.STARTUPINFO(),
            )
            with closing(proc), closing(thread):
                if (
                    process_image(proc)[0] != Path(row.executable)
                    or win32event.WaitForSingleObject(proc, 150) != 258
                ):
                    raise ValueError("needs_review")
        return "applied"

    with ordinary_access(), process_target(step, roots, terminate=step.method == "terminate") as proc:
        authorize()
        if win32event.WaitForSingleObject(proc, 0) != 258:
            raise ValueError("stale_target")
        if step.method == "terminate":
            win32api.TerminateProcess(proc, 1)
        else:
            from .restart_manager import close_application

            close_application(step, authorize)
        if win32event.WaitForSingleObject(proc, 3500) != 0:
            raise ValueError(
                "local_action_required"
                if step.method == "close"
                else "verification_timeout"
            )
    return "applied"


def observe(step):
    if sys.platform != "win32":
        return "unknown"
    if step.method == "uninstall":
        state = msi.property_value(step.identity, msi.USER_UNMANAGED, "State")
        if state is None and not msi.arp_present(step.identity):
            return "after"
        return "before" if state == "5" else "unknown"
    if step.pid:
        import win32api
        import pywintypes

        try:
            with closing(win32api.OpenProcess(QUERY, False, step.pid)) as proc:
                return (
                    "before"
                    if process_image(proc)[1] == step.created_ticks
                    else "after"
                )
        except pywintypes.error as exc:
            return "after" if exc.winerror == 87 else "unknown"
    return "unknown"

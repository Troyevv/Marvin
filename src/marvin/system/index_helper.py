"""Local one-shot MFI1 client. The normal user never receives a volume handle."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import PureWindowsPath
import re
import struct
import time
from uuid import uuid4


MAX_FRAME = 256 * 1024
FILE = struct.Struct("<QQqH")
DONE = struct.Struct("<QQQB")


def request(target, denied):
    drive, device, root_id = target
    if not re.fullmatch("[A-Z]", drive) or not (0 < device < 2**64 and 0 < root_id < 2**64):
        raise ValueError("unsupported_volume")
    encoded = []
    for path in sorted(set(map(str, denied))):
        p = PureWindowsPath(path)
        if p.drive.upper() != drive + ":":
            continue
        if not p.is_absolute() or ".." in p.parts or "\x00" in path:
            raise ValueError("invalid_argument")
        raw = path.encode("utf-16le")
        if not raw or len(raw) > 65534:
            raise ValueError("invalid_argument")
        encoded.append(struct.pack("<H", len(raw) // 2) + raw)
    if len(encoded) > 96:
        raise ValueError("size_limit")
    body = struct.pack("<4sBQQH", b"MFI1", ord(drive), device, root_id, len(encoded)) + b"".join(encoded)
    if len(body) > MAX_FRAME:
        raise ValueError("size_limit")
    return struct.pack("<I", len(body)) + body


def relative_name(name):
    relative = bytes(name).decode("utf-16le", errors="strict").replace("\\", "/")
    p = PureWindowsPath(relative)
    if p.anchor or any(x in ("", ".", "..") or x.endswith((" ", ".")) or
                       any(ord(c) < 32 or c in ':*?"<>|' for c in x) or PureWindowsPath(x).is_reserved()
                       for x in relative.split("/")):
        raise ValueError("invalid_helper_response")
    return relative


def decode_record(body):
    if len(body) < FILE.size:
        raise ValueError("invalid_helper_response")
    fid, size, allocated, units = FILE.unpack_from(body)
    name = body[FILE.size:]
    if len(name) != units * 2 or not units or not fid or allocated < -1 or size > 2**63 - 1:
        raise ValueError("invalid_helper_response")
    relative = relative_name(name)
    return relative, str(fid), size, None if allocated == -1 else allocated


CHILD = struct.Struct("<BQQQqq")


def decode_listing(body):
    if not FILE.size + 18 <= len(body) < 65536:
        raise ValueError("invalid_helper_response")
    units = FILE.unpack_from(body)[-1]
    offset = FILE.size + 2 * units
    if offset + 18 > len(body):
        raise ValueError("invalid_helper_response")
    directory = decode_record(body[:offset])
    journal, cut, count = struct.unpack_from("<QqH", body, offset)
    if directory[2:] != (0, None) or not 1 <= count <= 64 or cut < 0 or (not journal and cut):
        raise ValueError("invalid_helper_response")
    offset += 18
    children = []
    seen = set()
    for _ in range(count):
        if offset + 2 > len(body):
            raise ValueError("invalid_helper_response")
        units, = struct.unpack_from("<H", body, offset)
        offset += 2
        end = offset + 2 * units
        if not 1 <= units <= 255 or end + CHILD.size > len(body):
            raise ValueError("invalid_helper_response")
        name = relative_name(body[offset:end])
        attrs, fid, size, allocated, modified, created = CHILD.unpack_from(body, end)
        if "/" in name or name.casefold() in seen or attrs or not fid or max(size, allocated) > 2**63 - 1:
            raise ValueError("invalid_helper_response")
        seen.add(name.casefold())
        children.append((name, str(fid), size, allocated, modified, created))
        offset = end + CHILD.size
    if offset != len(body):
        raise ValueError("invalid_helper_response")
    return (*directory, True, False, tuple(children), (str(journal), cut) if journal else (None, None))


def peer_id(pipe):
    from ctypes import byref
    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    fn = kernel.GetNamedPipeServerProcessId
    fn.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
    pid = wintypes.ULONG()
    if not fn(int(pipe), byref(pid)):
        raise ctypes.WinError(ctypes.get_last_error())
    return pid.value


@contextmanager
def connect_pipe(name, process, authorize):
    import pywintypes
    import win32file
    import win32process
    import win32event

    if not re.fullmatch("[a-f0-9]{32}", name):
        raise ValueError("invalid_argument")
    process_id = win32process.GetProcessId(process)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        authorize()
        if win32event.WaitForSingleObject(process, 0) == 0:
            raise ValueError("helper_unavailable")
        try:
            pipe = win32file.CreateFile(
                r"\\.\pipe\Marvin.FileIndex.v1." + name, 0x80000002, 0, None, 3,  # generic read + write data
                0x100000 | 0x20000 | 0x80000, None,  # SQOS present, impersonation, effective-only
            )
        except pywintypes.error as exc:
            if exc.winerror not in (2, 231):
                raise
            time.sleep(0.05)
            continue
        try:
            if peer_id(pipe) != process_id:
                raise ValueError("invalid_helper_peer")
            yield pipe
            return
        finally:
            pipe.Close()
    raise ValueError("helper_unavailable")


def exchange(pipe, expected_server_pid, target, deny, authorize, receive, started=lambda: None):
    import pywintypes
    import win32file
    import win32pipe

    authorize()
    if peer_id(pipe) != expected_server_pid:
        raise ValueError("invalid_helper_peer")
    packet = request(target, deny)
    if win32file.WriteFile(pipe, packet)[1] != len(packet):
        raise ValueError("invalid_helper_response")
    # The helper batches frames on a byte-mode pipe. Drain large contiguous reads
    # while bounding the decoder and checking cancellation even on an empty pipe.
    buffer = bytearray()
    header = False
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        authorize()
        _, available, _ = win32pipe.PeekNamedPipe(pipe, 0)
        if not available:
            time.sleep(0.025)
            continue
        try:
            _, raw = win32file.ReadFile(pipe, min(available, 65536))
        except pywintypes.error as exc:
            raise OSError(exc.winerror, "helper_read_failed") from None
        if not raw:
            raise ValueError("incomplete_helper_response")
        buffer.extend(raw)
        offset = 0
        while len(buffer) - offset >= 4:
            length, = struct.unpack_from("<I", buffer, offset)
            if not 1 <= length <= MAX_FRAME:
                raise ValueError("invalid_helper_response")
            if len(buffer) - offset < 4 + length:
                break
            body = buffer[offset + 4:offset + 4 + length]
            offset += 4 + length
            kind, data = body[:1], body[1:]
            if kind == b"E" and len(data) == 4:
                raise OSError(struct.unpack("<I", data)[0], "helper_reported_error")
            if not header:
                if kind != b"H" or data != struct.pack("<I", 1):
                    raise ValueError("invalid_helper_response")
                authorize()
                header = True
                started()
            elif kind in (b"F", b"G", b"Z"):
                authorize()
                if kind == b"Z":
                    if len(data) < FILE.size + 16:
                        raise ValueError("invalid_helper_response")
                    journal, cut = struct.unpack("<Qq", data[-16:])
                    record = decode_record(data[:-16])
                    if cut < 0 or (not journal and cut) or record[2:] != (0, None):
                        raise ValueError("invalid_helper_response")
                    receive(*record, True, True, None, (str(journal), cut) if journal else (None, None))
                else:
                    receive(*decode_record(data), kind == b"G")
            elif kind == b"S":
                authorize()
                receive(*decode_listing(data))
            elif kind == b"D" and len(data) == DONE.size and offset == len(buffer):
                select, verify, size, exhausted = DONE.unpack(data)
                if exhausted not in (0, 1):
                    raise ValueError("invalid_helper_response")
                authorize()
                return dict(enumerate_seconds=select / 1000, verify_seconds=verify / 1000,
                            size_seconds=size / 1000, exhausted=bool(exhausted))
            else:
                raise ValueError("invalid_helper_response")
        del buffer[:offset]
    raise ValueError("helper_timeout")


def read_preview(target, deny, authorize, receive, started):
    import pythoncom
    import pywintypes
    import win32process
    from win32com.shell import shell, shellcon
    from marvin.core.elevation import wait_for_launch
    from .index_helper_target import verified_helper

    name = uuid4().hex

    def launch():
        pythoncom.CoInitialize()
        try:
            # A late UAC response cannot outlive the protected path locks held
            # by the launch thread. No executable or dependency comes from the PR.
            with verified_helper() as exe:
                authorize()
                proc = shell.ShellExecuteEx(
                    fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas", lpFile=str(exe),
                    lpDirectory=str(exe.parent), lpParameters=f"{name} {os.getpid()}", nShow=0,
                )
                return proc["hProcess"]
        except (OSError, pywintypes.error) as exc:
            if getattr(exc, "winerror", None) == 1223:
                raise ValueError("uac_declined") from None
            raise
        finally:
            pythoncom.CoUninitialize()

    process = wait_for_launch(launch, authorize)
    try:
        with connect_pipe(name, process, authorize) as pipe:
            return exchange(pipe, win32process.GetProcessId(process), target, deny, authorize, receive, started)
    finally:
        process.Close()

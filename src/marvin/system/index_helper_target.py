"""Resolve and pin the independently installed, machine-protected NTFS helper."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import struct
from threading import Lock
import time
from uuid import UUID

from marvin.core.component import check_protection
from .file_scope import filesystem_errors, require_normalized_handle


PRODUCT = "MarvinFileIndex"
PROTOCOL = 1
MAX_IMAGE = 16 * 1024**2
_last_check = (0.0, False)
_status_lock = Lock()


@cache
def _program_files():
    # FOLDERID_ProgramFilesX64. Never take an elevated image location from an
    # environment variable, an argument, a user setting or the PR checkout.
    identifier = (ctypes.c_ubyte * 16).from_buffer_copy(
        UUID("6D809377-6AF0-444B-8957-A3773F02200E").bytes_le
    )
    folder = ctypes.WinDLL("shell32", winmode=0x800).SHGetKnownFolderPath
    folder.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    folder.restype = ctypes.c_long
    free = ctypes.WinDLL("ole32", winmode=0x800).CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    address = ctypes.c_void_p()
    if folder(ctypes.byref(identifier), 0, None, ctypes.byref(address)) or not address:
        raise ValueError("helper_unavailable")
    try:
        return Path(ctypes.wstring_at(address))
    finally:
        free(address)


def _read_locked(handle, limit):
    import win32file

    info = win32file.GetFileInformationByHandle(handle)
    size = (info[5] << 32) + info[6]
    if info[7] != 1 or not 0 < size <= limit:
        raise ValueError("helper_integrity")
    _, data = win32file.ReadFile(handle, size)
    if len(data) != size:
        raise ValueError("helper_integrity")
    return data


def _match_identity(data, image):
    try:
        info = json.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise ValueError("helper_integrity") from None
    if not isinstance(info, dict) or not (
        info.get("product") == PRODUCT and type(info.get("protocol")) is int and info["protocol"] == PROTOCOL
        and re.fullmatch(r"1\.[0-9]{1,3}\.[0-9]{1,5}", str(info.get("version")))
        and re.fullmatch(r"[0-9a-f]{40}", str(info.get("revision")))
        and info.get("size") == len(image) and info.get("sha256") == hashlib.sha256(image).hexdigest()
    ):
        raise ValueError("helper_integrity")


@contextmanager
def verified_helper():
    """Hold every name and the exact verified image through the UAC launch."""
    if os.name != "nt" or struct.calcsize("P") != 8:
        raise ValueError("helper_unavailable")
    import win32con
    import win32file

    home = _program_files() / PRODUCT
    if (not home.is_absolute() or not re.fullmatch(r"[A-Za-z]:", home.drive)
            or win32file.GetDriveType(home.anchor) != win32con.DRIVE_FIXED):
        raise ValueError("helper_integrity")
    exe = home / (PRODUCT + ".exe")
    identity = home / (PRODUCT + ".identity.json")
    with ExitStack() as locks:
        def pin(path, directory):
            flags = 0x00200000  # FILE_FLAG_OPEN_REPARSE_POINT is missing in pywin32 312.
            if directory:
                flags |= win32con.FILE_FLAG_BACKUP_SEMANTICS
            handle = win32file.CreateFile(str(path), 0x80 if directory else win32con.GENERIC_READ,
                                          win32con.FILE_SHARE_READ, None, win32con.OPEN_EXISTING, flags, None)
            locks.callback(handle.Close)
            attributes = win32file.GetFileInformationByHandle(handle)[0]
            if bool(attributes & 0x10) != directory or attributes & 0x400:
                raise ValueError("helper_integrity")
            require_normalized_handle(handle, path)
            if path != Path(home.anchor):
                check_protection(path, directory=directory)
            return handle

        with filesystem_errors():
            for parent in (*reversed(home.parents), home):
                pin(parent, True)
            manifest = _read_locked(pin(identity, False), 4096)
            image = _read_locked(pin(exe, False), MAX_IMAGE)
            _match_identity(manifest, image)
        yield exe


def helper_available():
    """A cached UI hint only. Every actual launch reacquires verified_helper."""
    global _last_check
    with _status_lock:
        now = time.monotonic()
        if now >= _last_check[0]:
            try:
                with verified_helper():
                    result = True
            except (OSError, ValueError):
                result = False
            _last_check = now + 10, result
        return _last_check[1]
